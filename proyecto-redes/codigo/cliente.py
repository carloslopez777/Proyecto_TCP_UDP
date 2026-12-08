"""Cliente de consola del chat por salas.

Usa tres canales hacia el servidor:
  * TCP (TLS)  -> login, comandos y mensajes
  * UDP        -> latidos de presencia (y recibe la lista de presentes)
  * FTP        -> subir y bajar archivos de la sala

Ejecución:  python cliente.py --host 192.168.10.10
"""
import argparse
import getpass
import hashlib
import json
import os
import queue
import random
import re
import socket
import ssl
import sys
import threading
import time
import uuid
from ftplib import FTP, error_perm, all_errors

import config as C
from protocolo import Canal

ARCHIVO_VALIDO = re.compile(C.PATRON_ARCHIVO)


class ClienteChat:
    def __init__(self, host=None, salida=print, simular_perdida=0.0):
        self.host = host or C.HOST_SERVIDOR
        self.salida = salida
        self.simular_perdida = simular_perdida  # probabilidad de "perder" un latido (pruebas)
        self.canal = None
        self.usuario = None
        self.sala = None
        self.presentes = []
        self._respuestas = queue.Queue()
        self._activo = False
        self._cerrando = False
        self.ultimo_error = None
        self._hilo_tcp = None
        self._hilo_udp = None
        self._sock_udp = None
        self._seq = 0
        self._sesion_udp = uuid.uuid4().hex[:12]

    # ------------------------------------------------------------------ TCP
    def conectar(self):
        crudo = socket.create_connection((self.host, C.PUERTO_TCP), timeout=10)
        if C.USAR_TLS:
            contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            contexto.minimum_version = ssl.TLSVersion.TLSv1_2
            # Se confía únicamente en el certificado del servidor (certs/servidor.crt).
            contexto.load_verify_locations(C.CERT)
            contexto.check_hostname = False  # el certificado se fija por archivo, no por nombre
            contexto.verify_mode = ssl.CERT_REQUIRED
            crudo = contexto.wrap_socket(crudo)
        crudo.settimeout(None)
        self.canal = Canal(crudo)
        self._activo = True
        self._hilo_tcp = threading.Thread(target=self._escuchar, daemon=True)
        self._hilo_tcp.start()

    def _escuchar(self):
        """Hilo que recibe todo lo que llega por TCP: respuestas y mensajes del chat."""
        try:
            while self._activo:
                msg = self.canal.recibir()
                if msg is None:
                    break
                tipo = msg.get("tipo")
                if tipo == "RESP":
                    self._respuestas.put(msg)
                elif tipo == "MSG":
                    self.salida(f"[{msg['sala']}] {msg['de']}: {msg['texto']}")
                elif tipo == "SISTEMA":
                    self.salida(f"* {msg['texto']}")
        except (OSError, ValueError) as e:
            self.ultimo_error = f"{type(e).__name__}: {e}"
        finally:
            if self._activo and not self._cerrando:
                self.salida(f"* Se perdió la conexión con el servidor ({self.ultimo_error or 'cerrada por el servidor'})")
            self._activo = False
            self._respuestas.put({"tipo": "RESP", "ok": False, "msg": "Conexión cerrada"})

    def pedir(self, cmd, **datos):
        """Envía un comando y espera su respuesta."""
        if not self._activo:
            return {"ok": False, "msg": "Sin conexión"}
        self.canal.enviar({"cmd": cmd, **datos})
        try:
            return self._respuestas.get(timeout=10)
        except queue.Empty:
            return {"ok": False, "msg": "El servidor no respondió a tiempo"}

    def autenticar(self, usuario, clave, registrar=False):
        resp = self.pedir("REGISTRO" if registrar else "LOGIN", usuario=usuario, clave=clave)
        if resp["ok"]:
            self.usuario = usuario
        return resp

    def salas(self):
        return self.pedir("SALAS")

    def crear_sala(self, nombre):
        return self.pedir("CREAR", sala=nombre)

    def unirse(self, nombre):
        resp = self.pedir("UNIRSE", sala=nombre)
        if resp["ok"]:
            self.sala = nombre
            self.presentes = []
            self._iniciar_presencia()
        return resp

    def salir_sala(self):
        resp = self.pedir("SALIR_SALA")
        if resp["ok"]:
            self.sala = None
            self._enviar_udp({"tipo": "SALIDA", "usuario": self.usuario})
        return resp

    def usuarios(self):
        return self.pedir("USUARIOS")

    def mensaje(self, texto):
        return self.pedir("MSG", texto=texto)

    def cerrar(self):
        self._cerrando = True
        if self._activo:
            try:
                self.pedir("SALIR")
            except OSError:
                pass
        self._activo = False
        # El socket UDP se cierra solo cuando su hilo ya terminó; el canal TCP se cierra con
        # su propio cerrojo (ver protocolo.Canal), así ningún hilo toca un descriptor reutilizado.
        if self._sock_udp:
            self._enviar_udp({"tipo": "SALIDA", "usuario": self.usuario})
            sock, self._sock_udp = self._sock_udp, None  # el ciclo UDP termina al verlo
            self._hilo_udp.join(2)
            sock.close()
        if self.canal:
            self.canal.cerrar()          # el hilo lector lo nota en menos de 0.25 s
            if self._hilo_tcp:
                self._hilo_tcp.join(3)

    # ------------------------------------------------------------------ UDP
    def _iniciar_presencia(self):
        if self._sock_udp is not None:
            return  # el hilo ya existe; cambia sola la sala que reporta
        self._sock_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock_udp.settimeout(0.5)
        self._hilo_udp = threading.Thread(target=self._ciclo_presencia, daemon=True)
        self._hilo_udp.start()

    def _enviar_udp(self, objeto):
        if self._sock_udp is None:
            return
        try:
            self._sock_udp.sendto(json.dumps(objeto).encode("utf-8"), (self.host, C.PUERTO_UDP))
        except OSError:
            pass

    def _ciclo_presencia(self):
        proximo = 0.0
        sock = self._sock_udp
        while self._activo and self._sock_udp is sock:
            ahora = time.time()
            if ahora >= proximo and self.sala:
                self._seq += 1
                if random.random() >= self.simular_perdida:
                    self._enviar_udp({"tipo": "PRESENCIA", "usuario": self.usuario, "sala": self.sala,
                                      "sesion": self._sesion_udp, "seq": self._seq})
                proximo = ahora + C.INTERVALO_LATIDO
            try:
                datos, _ = sock.recvfrom(2048)
                msg = json.loads(datos.decode("utf-8"))
                if msg.get("tipo") == "PRESENTES" and msg.get("sala") == self.sala:
                    self.presentes = msg["usuarios"]
            except socket.timeout:
                continue
            except (OSError, ValueError, KeyError):
                if self._sock_udp is not sock:
                    break
                continue

    # ------------------------------------------------------------------ FTP
    def _ftp(self):
        ftp = FTP()
        ftp.connect(self.host, C.PUERTO_FTP, timeout=15)
        ftp.login(C.FTP_USUARIO, C.FTP_CLAVE)
        return ftp

    @staticmethod
    def _entrar_sala(ftp, sala):
        try:
            ftp.cwd(sala)
        except error_perm:
            ftp.mkd(sala)
            ftp.cwd(sala)

    def archivos(self):
        if not self.sala:
            return {"ok": False, "msg": "Únete a una sala primero"}
        try:
            with self._ftp() as ftp:
                self._entrar_sala(ftp, self.sala)
                nombres = sorted(n for n in ftp.nlst() if ARCHIVO_VALIDO.match(n))
            return {"ok": True, "msg": "Archivos de la sala", "archivos": nombres}
        except all_errors as e:
            return {"ok": False, "msg": f"Error FTP: {e}"}

    def subir(self, ruta):
        """Sube un archivo por FTP a la carpeta de la sala y avisa por TCP a los miembros."""
        if not self.sala:
            return {"ok": False, "msg": "Únete a una sala primero"}
        if not os.path.isfile(ruta):
            return {"ok": False, "msg": "El archivo no existe"}
        nombre = os.path.basename(ruta)
        if not ARCHIVO_VALIDO.match(nombre):
            return {"ok": False, "msg": "Nombre no permitido: use solo letras sin acentos, números, espacios, . _ -"}
        try:
            with self._ftp() as ftp:
                self._entrar_sala(ftp, self.sala)
                with open(ruta, "rb") as f:
                    ftp.storbinary(f"STOR {nombre}", f)
        except all_errors as e:
            return {"ok": False, "msg": f"Error FTP: {e}"}
        aviso = self.pedir("ARCHIVO_SUBIDO", nombre=nombre)
        if not aviso["ok"]:
            return {"ok": False, "msg": f"Se subió, pero falló el aviso: {aviso['msg']}"}
        return {"ok": True, "msg": f"'{nombre}' respaldado en la sala '{self.sala}'"}

    def bajar(self, nombre):
        if not self.sala:
            return {"ok": False, "msg": "Únete a una sala primero"}
        if not ARCHIVO_VALIDO.match(nombre):
            return {"ok": False, "msg": "Nombre de archivo inválido"}
        destino_dir = os.path.join(C.DIR_DESCARGAS, self.sala)
        os.makedirs(destino_dir, exist_ok=True)
        destino = os.path.join(destino_dir, nombre)
        try:
            with self._ftp() as ftp:
                self._entrar_sala(ftp, self.sala)
                if nombre not in ftp.nlst():
                    return {"ok": False, "msg": "Ese archivo no está en la sala"}
                with open(destino, "wb") as f:
                    ftp.retrbinary(f"RETR {nombre}", f.write)
        except all_errors as e:
            return {"ok": False, "msg": f"Error FTP: {e}"}
        sha = hashlib.sha256(open(destino, "rb").read()).hexdigest()[:16]
        return {"ok": True, "msg": f"Descargado en {destino} (sha256 {sha}…)", "ruta": destino}


# ---------------------------------------------------------------------- consola
AYUDA = """Comandos:
  /salas               lista las salas y cuántos hay en cada una
  /crear <sala>        crea una sala
  /unirse <sala>       entra a una sala
  /usuarios            miembros de la sala (TCP)
  /presentes           quién está presente ahora (UDP)
  /archivos            archivos respaldados en la sala (FTP)
  /subir <ruta>        sube un archivo a la sala (FTP) y avisa a todos
  /bajar <nombre>      descarga un archivo de la sala
  /salirsala           sale de la sala actual
  /salir               cierra el programa
Cualquier otro texto se envía como mensaje a la sala."""


def mostrar(resp):
    print(("OK: " if resp["ok"] else "ERROR: ") + resp["msg"])


def principal():
    parser = argparse.ArgumentParser(description="Cliente del chat por salas")
    parser.add_argument("--host", default=C.HOST_SERVIDOR, help="IP del servidor")
    parser.add_argument("--usuario")
    args = parser.parse_args()

    cliente = ClienteChat(args.host)
    try:
        cliente.conectar()
    except (OSError, ssl.SSLError) as e:
        print(f"No se pudo conectar a {args.host}:{C.PUERTO_TCP} -> {e}")
        sys.exit(1)

    print("=== Chat por salas y respaldo de archivos ===")
    while True:
        usuario = args.usuario or input("Usuario: ").strip()
        args.usuario = None
        clave = getpass.getpass("Contraseña: ")
        nuevo = input("¿Crear cuenta nueva? (s/N): ").strip().lower() == "s"
        resp = cliente.autenticar(usuario, clave, registrar=nuevo)
        mostrar(resp)
        if resp["ok"]:
            break
        if not cliente._activo:
            sys.exit(1)

    print(AYUDA)
    try:
        while cliente._activo:
            try:
                linea = input().strip()
            except EOFError:
                break
            if not linea:
                continue
            if not linea.startswith("/"):
                resp = cliente.mensaje(linea)
                if not resp["ok"]:
                    mostrar(resp)
                continue
            partes = linea.split(maxsplit=1)
            comando, arg = partes[0].lower(), (partes[1] if len(partes) > 1 else "")
            if comando == "/salir":
                break
            elif comando == "/ayuda":
                print(AYUDA)
            elif comando == "/salas":
                resp = cliente.salas()
                if resp["ok"]:
                    for sala, n in resp["salas"].items():
                        print(f"  {sala}  ({n} conectados)")
                else:
                    mostrar(resp)
            elif comando == "/crear":
                mostrar(cliente.crear_sala(arg))
            elif comando == "/unirse":
                resp = cliente.unirse(arg)
                mostrar(resp)
                if resp["ok"]:
                    print("  Miembros: " + ", ".join(resp["miembros"]))
            elif comando == "/usuarios":
                resp = cliente.usuarios()
                print(("Miembros: " + ", ".join(resp["miembros"])) if resp["ok"] else "ERROR: " + resp["msg"])
            elif comando == "/presentes":
                print("Presentes (UDP): " + (", ".join(cliente.presentes) or "sin datos aún"))
            elif comando == "/archivos":
                resp = cliente.archivos()
                if resp["ok"]:
                    print("Archivos: " + (", ".join(resp["archivos"]) or "(vacía)"))
                else:
                    mostrar(resp)
            elif comando == "/subir":
                mostrar(cliente.subir(arg.strip('"')))
            elif comando == "/bajar":
                mostrar(cliente.bajar(arg.strip('"')))
            elif comando == "/salirsala":
                mostrar(cliente.salir_sala())
            else:
                print("Comando desconocido. Escribe /ayuda")
    except KeyboardInterrupt:
        pass
    finally:
        cliente.cerrar()
        print("Sesión cerrada.")


if __name__ == "__main__":
    principal()
