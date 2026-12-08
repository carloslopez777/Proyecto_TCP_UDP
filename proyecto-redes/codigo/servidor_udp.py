"""Servidor UDP: presencia en las salas y registro central de eventos.

UDP se usa aquí porque los latidos de presencia se repiten cada pocos segundos:
si uno se pierde, el siguiente lo reemplaza, y no vale la pena el costo de
conexión, retransmisión y espera de TCP. Para que la pérdida y el desorden sean
visibles, cada latido lleva un número de secuencia.

Ejecución:  python servidor_udp.py
"""
import json
import os
import re
import socket
import threading
import time

import config as C
from protocolo import marca_tiempo

NOMBRE_VALIDO = re.compile(C.PATRON_NOMBRE)
MAX_FALTANTES = 100


class Bitacora:
    """Registro central de eventos: una línea 'fecha | origen | evento | detalle'."""

    def __init__(self, ruta):
        self.ruta = ruta
        self.cerrojo = threading.Lock()
        os.makedirs(os.path.dirname(ruta), exist_ok=True)

    @staticmethod
    def _limpio(texto):
        return re.sub(r"[\r\n|]", " ", str(texto))

    def escribir(self, origen, evento, detalle=""):
        linea = f"{marca_tiempo()} | {self._limpio(origen)} | {self._limpio(evento)} | {self._limpio(detalle)}\n"
        with self.cerrojo, open(self.ruta, "a", encoding="utf-8") as f:
            f.write(linea)
        print(linea, end="", flush=True)


class Presencia:
    def __init__(self, bitacora):
        self.bitacora = bitacora
        self.cerrojo = threading.Lock()
        self.usuarios = {}
        self.sucio = True

    def latido(self, usuario, sala, sesion, seq, direccion):
        """Procesa un latido. Devuelve la lista de usuarios en línea en la sala."""
        ahora = time.time()
        with self.cerrojo:
            p = self.usuarios.get(usuario)
            if p is None or p["sesion"] != sesion:
                # Usuario nuevo, o el cliente se reinició (nueva sesión): se reinicia la secuencia
                p = {
                    "sala": sala, "sesion": sesion, "ultimo": seq - 1, "faltantes": set(),
                    "recibidos": 0, "perdidos": 0, "desordenados": 0, "duplicados": 0,
                    "visto": ahora, "en_linea": False, "direccion": direccion[0],
                }
                self.usuarios[usuario] = p
            if not p["en_linea"]:
                p["en_linea"] = True
                self.bitacora.escribir("UDP", "PRESENTE", f"usuario={usuario} sala={sala} ip={direccion[0]}")
            if seq > p["ultimo"]:
                # Llegó uno nuevo; los números saltados se consideran perdidos (por ahora)
                saltados = range(p["ultimo"] + 1, seq)
                p["perdidos"] += len(saltados)
                p["faltantes"].update(saltados)
                while len(p["faltantes"]) > MAX_FALTANTES:
                    p["faltantes"].discard(min(p["faltantes"]))
                p["ultimo"] = seq
                if sala != p["sala"]:
                    self.bitacora.escribir("UDP", "CAMBIO_SALA", f"usuario={usuario} {p['sala']}->{sala}")
                    p["sala"] = sala
            elif seq in p["faltantes"]:
                # Llegó tarde (desordenado): ya no cuenta como perdido
                p["faltantes"].discard(seq)
                p["perdidos"] -= 1
                p["desordenados"] += 1
            else:
                p["duplicados"] += 1
            p["recibidos"] += 1
            p["visto"] = ahora
            self.sucio = True
            return sorted(u for u, q in self.usuarios.items() if q["en_linea"] and q["sala"] == p["sala"])

    def salida(self, usuario):
        with self.cerrojo:
            p = self.usuarios.get(usuario)
            if p and p["en_linea"]:
                p["en_linea"] = False
                self.sucio = True
                self.bitacora.escribir("UDP", "AUSENTE", f"usuario={usuario} (aviso de salida)")

    def revisar_tiempos(self):
        ahora = time.time()
        with self.cerrojo:
            for usuario, p in self.usuarios.items():
                if p["en_linea"] and ahora - p["visto"] > C.TIMEOUT_PRESENCIA:
                    p["en_linea"] = False
                    self.sucio = True
                    self.bitacora.escribir("UDP", "AUSENTE", f"usuario={usuario} (sin latidos {C.TIMEOUT_PRESENCIA:g} s)")

    def volcar(self):
        """Escribe presencia.json (lo lee el panel web). Escritura atómica."""
        with self.cerrojo:
            datos = {
                "actualizado": marca_tiempo(),
                "usuarios": [
                    {
                        "usuario": u, "sala": p["sala"], "en_linea": p["en_linea"], "ip": p["direccion"],
                        "recibidos": p["recibidos"], "perdidos": p["perdidos"],
                        "desordenados": p["desordenados"], "duplicados": p["duplicados"],
                        "visto": marca_tiempo(p["visto"]),
                    }
                    for u, p in sorted(self.usuarios.items())
                ],
            }
            self.sucio = False
        temporal = C.ARCHIVO_PRESENCIA + ".tmp"
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
        os.replace(temporal, C.ARCHIVO_PRESENCIA)


def hilo_mantenimiento(presencia):
    while True:
        time.sleep(1)
        presencia.revisar_tiempos()
        if presencia.sucio:
            presencia.volcar()


def main():
    bitacora = Bitacora(C.ARCHIVO_EVENTOS)
    presencia = Presencia(bitacora)
    presencia.volcar()
    threading.Thread(target=hilo_mantenimiento, args=(presencia,), daemon=True).start()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((C.HOST_ESCUCHA, C.PUERTO_UDP))
    sock.settimeout(1.0)
    print(f"[UDP] Escuchando en {C.HOST_ESCUCHA}:{C.PUERTO_UDP}. Ctrl+C para detener.", flush=True)
    try:
        while True:
            try:
                datos, direccion = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except ConnectionResetError:
                continue  # Windows avisa así cuando un cliente ya cerró; se ignora
            try:
                msg = json.loads(datos.decode("utf-8"))
                tipo = msg["tipo"]
                if tipo == "EVENTO":
                    bitacora.escribir(msg.get("origen", "?"), msg.get("evento", "?"), msg.get("detalle", ""))
                elif tipo in ("PRESENCIA", "SALIDA"):
                    usuario, sala = msg["usuario"], msg.get("sala")
                    if not isinstance(usuario, str) or not NOMBRE_VALIDO.match(usuario):
                        continue
                    if tipo == "SALIDA":
                        presencia.salida(usuario)
                        continue
                    seq, sesion = msg["seq"], str(msg["sesion"])[:32]
                    if not isinstance(sala, str) or not NOMBRE_VALIDO.match(sala) or type(seq) is not int:
                        continue
                    presentes = presencia.latido(usuario, sala, sesion, seq, direccion)
                    respuesta = {"tipo": "PRESENTES", "sala": sala, "usuarios": presentes, "ack": seq}
                    try:
                        sock.sendto(json.dumps(respuesta).encode("utf-8"), direccion)
                    except OSError:
                        pass
            except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                continue  # datagrama mal formado: UDP no tiene conexión que cerrar, se descarta
    except KeyboardInterrupt:
        print("\n[UDP] Servidor detenido.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
