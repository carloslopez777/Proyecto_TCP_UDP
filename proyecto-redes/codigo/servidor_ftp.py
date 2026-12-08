"""Servidor FTP: repositorio central de archivos, una carpeta por sala.

Se apoya en la biblioteca pyftpdlib (código de terceros, ver reporte) y le añade
código propio: permisos sin borrado, puertos pasivos acotados (para el
cortafuegos) y reporte de cada subida/descarga al registro central por UDP.

Ejecución:  python servidor_ftp.py
"""
import os

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

import config as C
from protocolo import enviar_evento


class ManejadorChat(FTPHandler):
    banner = "Respaldo de archivos del chat por salas - listo."

    def on_login(self, username):
        enviar_evento("FTP", "LOGIN", f"usuario={username} ip={self.remote_ip}")

    def on_login_failed(self, username, password):
        enviar_evento("FTP", "LOGIN_FALLIDO", f"usuario={username} ip={self.remote_ip}")

    def on_file_received(self, file):
        relativa = os.path.relpath(file, C.DIR_RESPALDO)
        enviar_evento("FTP", "SUBIDA", f"archivo={relativa} bytes={os.path.getsize(file)} ip={self.remote_ip}")

    def on_incomplete_file_received(self, file):
        os.remove(file)  # no se conservan subidas a medias
        enviar_evento("FTP", "SUBIDA_INCOMPLETA", f"archivo={os.path.basename(file)} ip={self.remote_ip}")

    def on_file_sent(self, file):
        relativa = os.path.relpath(file, C.DIR_RESPALDO)
        enviar_evento("FTP", "DESCARGA", f"archivo={relativa} ip={self.remote_ip}")


def main():
    os.makedirs(C.DIR_RESPALDO, exist_ok=True)
    autorizador = DummyAuthorizer()
    # e=entrar a carpetas, l=listar, r=descargar, m=crear carpeta, w=subir. Sin borrar ni renombrar.
    autorizador.add_user(C.FTP_USUARIO, C.FTP_CLAVE, C.DIR_RESPALDO, perm="elrmw")

    ManejadorChat.authorizer = autorizador
    ManejadorChat.passive_ports = range(C.PUERTOS_PASIVOS_FTP[0], C.PUERTOS_PASIVOS_FTP[1] + 1)
    ManejadorChat.max_login_attempts = 3
    ManejadorChat.timeout = 120

    servidor = FTPServer((C.HOST_ESCUCHA, C.PUERTO_FTP), ManejadorChat)
    servidor.max_cons = 50
    servidor.max_cons_per_ip = 10
    print(f"[FTP] Escuchando en {C.HOST_ESCUCHA}:{C.PUERTO_FTP}, datos pasivos "
          f"{C.PUERTOS_PASIVOS_FTP[0]}-{C.PUERTOS_PASIVOS_FTP[1]}. Raíz: {C.DIR_RESPALDO}", flush=True)
    enviar_evento("FTP", "SERVIDOR_INICIO", f"puerto={C.PUERTO_FTP}")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\n[FTP] Servidor detenido.")
    finally:
        servidor.close_all()


if __name__ == "__main__":
    main()
