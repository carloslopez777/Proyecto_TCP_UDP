"""Formato de mensajes compartido por clientes y servidores.

TCP: un objeto JSON por línea (delimitado por "\\n"). TCP es un flujo de bytes sin
fronteras de mensaje, por lo que se necesita un delimitador para separar mensajes.

UDP: un objeto JSON por datagrama (UDP ya conserva las fronteras).
"""
import json
import select
import socket
import ssl
import threading
import time

import config as C

MAX_LINEA = 65536


class Canal:
    """Envuelve un socket TCP/TLS para enviar y recibir objetos JSON por línea.

    Un objeto SSL de OpenSSL NO es seguro si un hilo lee mientras otro escribe sobre el
    mismo socket (en las pruebas de estrés provocaba errores BAD_RECORD_MAC y respuestas
    que nunca llegaban). Por eso:
      * el socket es no bloqueante y TODA llamada al socket se hace bajo un único cerrojo
        (`_cerrojo_es`); la espera de datos se hace con select() fuera del cerrojo;
      * un segundo cerrojo (`_cerrojo_msg`) hace que cada mensaje se escriba completo antes
        de que otro hilo escriba el suyo;
      * el cierre toma el mismo cerrojo, así ningún hilo usa un socket ya cerrado cuyo
        descriptor el sistema operativo pudo reasignar a otra conexión.
    """

    def __init__(self, sock, inactividad=None, limite_envio=30.0):
        self.sock = sock
        sock.setblocking(False)
        self.inactividad = inactividad      # segundos sin datos antes de abortar la lectura
        self.limite_envio = limite_envio    # segundos máximos para enviar un mensaje
        self._buf = b""
        self._cerrojo_es = threading.Lock()
        self._cerrojo_msg = threading.Lock()
        self._cerrado = False

    # --- utilidades internas ------------------------------------------------
    def _esperar(self, leer, escribir, segundos):
        try:
            select.select([self.sock] if leer else [], [self.sock] if escribir else [], [], segundos)
        except (ValueError, OSError):
            if self._cerrado:
                return
            raise OSError("error al esperar el socket")

    # --- envío ----------------------------------------------------------------
    def enviar(self, objeto):
        datos = (json.dumps(objeto, ensure_ascii=False) + "\n").encode("utf-8")
        pendiente = memoryview(datos)
        limite = time.time() + self.limite_envio
        with self._cerrojo_msg:
            while len(pendiente):
                espera_leer = espera_escribir = False
                with self._cerrojo_es:
                    if self._cerrado:
                        raise OSError("canal cerrado")
                    try:
                        enviados = self.sock.send(pendiente)
                        pendiente = pendiente[enviados:]
                        continue
                    except ssl.SSLWantReadError:
                        espera_leer = True
                    except (ssl.SSLWantWriteError, BlockingIOError):
                        espera_escribir = True
                if time.time() > limite:
                    raise OSError("tiempo de envío agotado")
                self._esperar(espera_leer, espera_escribir, 0.25)

    # --- recepción ------------------------------------------------------------
    def _leer(self):
        """Devuelve bytes recibidos, o b'' si el otro extremo cerró o este canal se cerró."""
        inicio = time.time()
        while True:
            espera_escribir = False
            with self._cerrojo_es:
                if self._cerrado:
                    return b""
                try:
                    return self.sock.recv(4096)
                except (ssl.SSLWantReadError, BlockingIOError):
                    pass
                except ssl.SSLWantWriteError:
                    espera_escribir = True
            if self.inactividad and time.time() - inicio > self.inactividad:
                raise TimeoutError("conexión inactiva")
            self._esperar(not espera_escribir, espera_escribir, 0.25)

    def recibir(self):
        """Devuelve un dict, o None si el otro extremo cerró la conexión.

        Lanza ValueError si el JSON es inválido o la línea excede MAX_LINEA.
        """
        while b"\n" not in self._buf:
            if len(self._buf) > MAX_LINEA:
                raise ValueError("línea demasiado larga")
            trozo = self._leer()
            if not trozo:
                return None
            self._buf += trozo
        linea, self._buf = self._buf.split(b"\n", 1)
        objeto = json.loads(linea.decode("utf-8"))
        if not isinstance(objeto, dict):
            raise ValueError("se esperaba un objeto JSON")
        return objeto

    def cerrar(self):
        with self._cerrojo_es:
            if self._cerrado:
                return
            self._cerrado = True
            try:
                self.sock.close()
            except OSError:
                pass


_sock_eventos = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def enviar_evento(origen, evento, detalle=""):
    """Envía un evento al registro central (servidor UDP). Es 'dispara y olvida':
    si el datagrama se pierde, el chat no se afecta (por eso se usa UDP)."""
    mensaje = {
        "tipo": "EVENTO",
        "origen": str(origen)[:10],
        "evento": str(evento)[:30],
        "detalle": str(detalle)[:200],
    }
    try:
        _sock_eventos.sendto(json.dumps(mensaje).encode("utf-8"), (C.HOST_UDP, C.PUERTO_UDP))
    except OSError:
        pass


def marca_tiempo(ts=None):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
