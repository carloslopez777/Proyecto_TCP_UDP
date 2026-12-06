import socket
import json
import os
import re
import sys
import threading
import time
from urllib.parse import quote

from clienteUDP import ClienteUDP

SERVIDOR_IP = '192.168.1.67' 
PUERTO_TCP = 6006
CARPETA_DESCARGAS = "descargas"

def peticion_http(metodo, ruta, cuerpo=b"", tipo=None):
    """Envía una petición HTTP/1.1 y devuelve (codigo, headers, cuerpo_bytes)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(10.0)  # Tiempo máximo de espera para conectar o recibir respuesta
    try:
        sock.connect((SERVIDOR_IP, PUERTO_TCP))
        cab = [f"{metodo} {ruta} HTTP/1.1",
               f"Host: {SERVIDOR_IP}:{PUERTO_TCP}",
               "Connection: close",
               f"Content-Length: {len(cuerpo)}"]
        if tipo:
            cab.append(f"Content-Type: {tipo}")
        sock.sendall(("\r\n".join(cab) + "\r\n\r\n").encode("latin-1") + cuerpo)

        buffer = b""
        while b"\r\n\r\n" not in buffer:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("El servidor cerró antes de responder.")
            buffer += chunk
        cab_bytes, _, datos = buffer.partition(b"\r\n\r\n")
        lineas = cab_bytes.decode("latin-1").split("\r\n")
        codigo = int(lineas[0].split(" ")[1])
        headers = {k.strip().lower(): v.strip() for k, v in (l.split(":", 1) for l in lineas[1:])}

        # 2) leer cuerpo según Content-Length (no con un único recv)
        largo = int(headers.get("content-length", "0"))
        datos = bytearray(datos)
        while len(datos) < largo:
            chunk = sock.recv(65536)
            if not chunk:
                break
            datos.extend(chunk)
        return codigo, headers, bytes(datos)
    finally:
        sock.close()

def api(metodo, ruta, objeto=None, cuerpo=None, tipo=None):
    """Llama a la API y devuelve (codigo, dict). Maneja errores de red."""
    try:
        if objeto is not None:
            cuerpo, tipo = json.dumps(objeto).encode("utf-8"), "application/json"
        codigo, headers, datos = peticion_http(metodo, ruta, cuerpo or b"", tipo)
        if "content-disposition" not in headers and "json" in headers.get("content-type", ""):
            return codigo, json.loads(datos.decode("utf-8"))
        return codigo, {"status": "OK", "bruto": datos}
    except ConnectionRefusedError:
        return 0, {"status": "ERROR", "mensaje": "Conexión rechazada. Verifica si el servidor está activo o bloqueado por firewall."}
    except socket.timeout:
        return 0, {"status": "ERROR", "mensaje": "Tiempo de espera agotado (Timeout)."}
    except Exception as e:
        return 0, {"status": "ERROR", "mensaje": f"Fallo de red: {e}"}

def mostrar(m):
    if m.get("tipo") == "archivo":
        print(f"\r[{m['timestamp']}] {m['usuario']} compartió '{m['nombre']}' ({m['tamano']} bytes)  -> /bajar {m['nombre']}")
    else:
        print(f"\r[{m['timestamp']}] {m['usuario']}: {m['texto']}")


class Chat:
    def __init__(self, usuario, sala):
        self.usuario, self.sala = usuario, sala
        self.ultimo_id = 0
        self.activo = True

    def unirse(self, sala):
        cod, r = api("POST", "/salas", objeto={"sala": sala})
        if cod not in (200, 201):
            print("No se pudo entrar a la sala:", r.get("mensaje"))
            return False
        self.sala = sala
        cod, r = api("GET", f"/salas/{quote(sala)}/mensajes?desde=0")
        if cod == 200:
            for m in r["mensajes"][-10:]:   # solo los últimos 10 del historial
                mostrar(m)
            self.ultimo_id = r["ultimo_id"]
        print(f"--- Estás en la sala '{sala}' ---")
        return True

    def sondear(self):
        """Hilo: pide mensajes nuevos cada segundo (polling HTTP)."""
        while self.activo:
            cod, r = api("GET", f"/salas/{quote(self.sala)}/mensajes?desde={self.ultimo_id}")
            if cod == 200:
                for m in r["mensajes"]:
                    mostrar(m)
                    self.ultimo_id = m["id"]
            time.sleep(1)


def main():
    usuario = input("Usuario (letras/números/_/-): ").strip()
    sala = input("Sala [general]: ").strip() or "general"
    if not re.match(r'^[A-Za-z0-9_-]{1,32}$', usuario):
        sys.exit("Usuario inválido.")

    chat = Chat(usuario, sala)
    if not chat.unirse(sala):
        sys.exit(1)

    udp = ClienteUDP(usuario, sala)   # presencia por UDP
    udp.iniciar()
    threading.Thread(target=chat.sondear, daemon=True).start()

    print("Comandos: /salas  /unirse <sala>  /usuarios  /archivo <ruta>  /archivos  /bajar <nombre>  /salir")
    try:
        while True:
            linea = input().strip()
            if not linea:
                continue
            if not linea.startswith("/"):
                cod, r = api("POST", f"/salas/{quote(chat.sala)}/mensajes",
                             objeto={"usuario": usuario, "texto": linea})
                if cod != 201:
                    print("Error:", r.get("mensaje"))
                continue

            cmd, _, arg = linea.partition(" ")
            arg = arg.strip()
            if cmd == "/salir":
                break
            elif cmd == "/salas":
                _, r = api("GET", "/salas")
                for s in r.get("salas", []):
                    print(f"  {s['sala']}  ({s['mensajes']} msgs, {s['en_linea']} en línea)")
            elif cmd == "/unirse" and arg:
                if chat.unirse(arg):
                    udp.cambiar_sala(arg)
            elif cmd == "/usuarios":
                _, r = api("GET", f"/salas/{quote(chat.sala)}/presencia")
                print("  En línea:", ", ".join(r.get("en_linea", [])) or "(nadie)")
            elif cmd == "/archivos":
                _, r = api("GET", f"/salas/{quote(chat.sala)}/archivos")
                for a in r.get("archivos", []):
                    print(f"  {a['nombre']}  ({a['tamano']} bytes)")
            elif cmd == "/archivo" and arg:
                if not os.path.isfile(arg):
                    print("No existe el archivo:", arg)
                    continue
                with open(arg, "rb") as f:
                    datos = f.read()
                cod, r = api("POST",
                             f"/salas/{quote(chat.sala)}/archivos?usuario={quote(usuario)}&nombre={quote(os.path.basename(arg))}",
                             cuerpo=datos, tipo="application/octet-stream")
                print("Archivo enviado." if cod == 201 else f"Error: {r.get('mensaje')}")
            elif cmd == "/bajar" and arg:
                cod, r = api("GET", f"/archivos/{quote(chat.sala)}/{quote(arg)}")
                if cod == 200:
                    os.makedirs(CARPETA_DESCARGAS, exist_ok=True)
                    destino = os.path.join(CARPETA_DESCARGAS, os.path.basename(arg))
                    with open(destino, "wb") as f:
                        f.write(r["bruto"])
                    print("Guardado en", destino)
                else:
                    print("Error:", r.get("mensaje"))
            else:
                print("Comando no reconocido.")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        chat.activo = False
        udp.detener()
        print("\nSesión cerrada.")


if __name__ == "__main__":
    main()