"""Servidor TCP del chat por salas.

TCP se usa aquí porque autenticación, comandos y mensajes necesitan entrega
fiable y en orden. El canal va cifrado con TLS.

Ejecución:  python servidor_tcp.py
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import ssl
import threading

import config as C
from protocolo import Canal, enviar_evento

NOMBRE_VALIDO = re.compile(C.PATRON_NOMBRE)
ARCHIVO_VALIDO = re.compile(C.PATRON_ARCHIVO)
MAX_INTENTOS_AUTH = 5
ITERACIONES_PBKDF2 = 200_000


class Sesion:
    def __init__(self, canal, usuario, direccion):
        self.canal = canal
        self.usuario = usuario
        self.direccion = direccion
        self.sala = None


class Estado:
    """Estado compartido entre los hilos (un hilo por cliente)."""

    def __init__(self):
        self.cerrojo = threading.RLock()
        self.sesiones = {}   # usuario -> Sesion
        self.salas = {}      # sala -> conjunto de usuarios conectados
        os.makedirs(C.DIR_DATOS, exist_ok=True)
        os.makedirs(C.DIR_RESPALDO, exist_ok=True)
        self.usuarios = self._cargar_usuarios()
        # Las carpetas existentes en el repositorio central son salas; "general" siempre existe
        os.makedirs(os.path.join(C.DIR_RESPALDO, "general"), exist_ok=True)
        for nombre in os.listdir(C.DIR_RESPALDO):
            if NOMBRE_VALIDO.match(nombre) and os.path.isdir(os.path.join(C.DIR_RESPALDO, nombre)):
                self.salas[nombre] = set()

    # --- usuarios ---------------------------------------------------------
    def _cargar_usuarios(self):
        try:
            with open(C.ARCHIVO_USUARIOS, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _guardar_usuarios(self):
        temporal = C.ARCHIVO_USUARIOS + ".tmp"
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump(self.usuarios, f, indent=2)
        os.replace(temporal, C.ARCHIVO_USUARIOS)

    @staticmethod
    def _derivar(clave, sal):
        return hashlib.pbkdf2_hmac("sha256", clave.encode("utf-8"), sal, ITERACIONES_PBKDF2)

    def registrar(self, usuario, clave):
        with self.cerrojo:
            if usuario in self.usuarios:
                return False
            sal = secrets.token_bytes(16)
            self.usuarios[usuario] = {"sal": sal.hex(), "hash": self._derivar(clave, sal).hex()}
            self._guardar_usuarios()
            return True

    def verificar(self, usuario, clave):
        with self.cerrojo:
            registro = self.usuarios.get(usuario)
        if registro is None:
            self._derivar(clave, b"0" * 16)  # tiempo similar exista o no el usuario
            return False
        esperado = bytes.fromhex(registro["hash"])
        obtenido = self._derivar(clave, bytes.fromhex(registro["sal"]))
        return hmac.compare_digest(esperado, obtenido)

    # --- salas ------------------------------------------------------------
    def difundir(self, sala, objeto, excepto=None):
        with self.cerrojo:
            destinos = [self.sesiones[u] for u in self.salas.get(sala, ()) if u in self.sesiones and u != excepto]
        for destino in destinos:
            try:
                destino.canal.enviar(objeto)
            except OSError:
                pass  # su propio hilo detectará la caída

    def salir_de_sala(self, sesion):
        with self.cerrojo:
            sala = sesion.sala
            if sala and sesion.usuario in self.salas.get(sala, ()):
                self.salas[sala].discard(sesion.usuario)
            sesion.sala = None
        if sala:
            self.difundir(sala, {"tipo": "SISTEMA", "texto": f"{sesion.usuario} salió de la sala"})
            enviar_evento("TCP", "SALIDA_SALA", f"usuario={sesion.usuario} sala={sala}")


def respuesta(ok, mensaje, **extra):
    return {"tipo": "RESP", "ok": ok, "msg": mensaje, **extra}


def autenticar(estado, canal, direccion):
    """Ciclo de REGISTRO / LOGIN. Devuelve la Sesion o None."""
    for _ in range(MAX_INTENTOS_AUTH):
        pedido = canal.recibir()
        if pedido is None:
            return None
        comando = pedido.get("cmd")
        usuario = pedido.get("usuario")
        clave = pedido.get("clave")
        if comando not in ("LOGIN", "REGISTRO") or not isinstance(usuario, str) or not isinstance(clave, str):
            canal.enviar(respuesta(False, "Primero debes iniciar sesión (LOGIN) o registrarte (REGISTRO)"))
            continue
        if not NOMBRE_VALIDO.match(usuario):
            canal.enviar(respuesta(False, "Usuario inválido: use 1 a 20 letras, números, _ o -"))
            continue
        if len(clave) < 4 or len(clave) > 100:
            canal.enviar(respuesta(False, "La contraseña debe tener entre 4 y 100 caracteres"))
            continue
        if comando == "REGISTRO":
            if not estado.registrar(usuario, clave):
                canal.enviar(respuesta(False, "Ese usuario ya existe"))
                continue
            enviar_evento("TCP", "REGISTRO", f"usuario={usuario} ip={direccion[0]}")
        elif not estado.verificar(usuario, clave):
            enviar_evento("TCP", "LOGIN_FALLIDO", f"usuario={usuario} ip={direccion[0]}")
            canal.enviar(respuesta(False, "Usuario o contraseña incorrectos"))
            continue
        with estado.cerrojo:
            if usuario in estado.sesiones:
                canal.enviar(respuesta(False, "Ese usuario ya tiene una sesión activa"))
                continue
            sesion = Sesion(canal, usuario, direccion)
            estado.sesiones[usuario] = sesion
        enviar_evento("TCP", "LOGIN", f"usuario={usuario} ip={direccion[0]}")
        canal.enviar(respuesta(True, f"Bienvenido, {usuario}", usuario=usuario))
        return sesion
    canal.enviar(respuesta(False, "Demasiados intentos"))
    return None


def procesar(estado, sesion, pedido):
    """Atiende un comando de un usuario autenticado. Devuelve False para terminar."""
    cmd = pedido.get("cmd")
    canal = sesion.canal

    if cmd == "SALAS":
        with estado.cerrojo:
            lista = {s: len(u) for s, u in sorted(estado.salas.items())}
        canal.enviar(respuesta(True, "Salas disponibles", salas=lista))

    elif cmd == "CREAR":
        nombre = pedido.get("sala")
        if not isinstance(nombre, str) or not NOMBRE_VALIDO.match(nombre):
            canal.enviar(respuesta(False, "Nombre de sala inválido: use 1 a 20 letras, números, _ o -"))
            return True
        with estado.cerrojo:
            if nombre in estado.salas:
                canal.enviar(respuesta(False, "La sala ya existe"))
                return True
            estado.salas[nombre] = set()
            os.makedirs(os.path.join(C.DIR_RESPALDO, nombre), exist_ok=True)
        enviar_evento("TCP", "SALA_CREADA", f"sala={nombre} por={sesion.usuario}")
        canal.enviar(respuesta(True, f"Sala '{nombre}' creada"))

    elif cmd == "UNIRSE":
        nombre = pedido.get("sala")
        with estado.cerrojo:
            existe = isinstance(nombre, str) and nombre in estado.salas
        if not existe:
            canal.enviar(respuesta(False, "La sala no existe (use /salas o /crear)"))
            return True
        if sesion.sala:
            estado.salir_de_sala(sesion)
        with estado.cerrojo:
            estado.salas[nombre].add(sesion.usuario)
            sesion.sala = nombre
            miembros = sorted(estado.salas[nombre])
        enviar_evento("TCP", "UNIRSE", f"usuario={sesion.usuario} sala={nombre}")
        canal.enviar(respuesta(True, f"Estás en la sala '{nombre}'", sala=nombre, miembros=miembros))
        estado.difundir(nombre, {"tipo": "SISTEMA", "texto": f"{sesion.usuario} se unió a la sala"}, excepto=sesion.usuario)

    elif cmd == "SALIR_SALA":
        if not sesion.sala:
            canal.enviar(respuesta(False, "No estás en ninguna sala"))
        else:
            estado.salir_de_sala(sesion)
            canal.enviar(respuesta(True, "Saliste de la sala", sala=None))

    elif cmd == "USUARIOS":
        if not sesion.sala:
            canal.enviar(respuesta(False, "No estás en ninguna sala"))
        else:
            with estado.cerrojo:
                miembros = sorted(estado.salas[sesion.sala])
            canal.enviar(respuesta(True, "Usuarios conectados en la sala", miembros=miembros))

    elif cmd == "MSG":
        texto = pedido.get("texto")
        if not sesion.sala:
            canal.enviar(respuesta(False, "Únete a una sala para escribir"))
        elif not isinstance(texto, str) or not texto.strip() or len(texto) > C.MAX_MENSAJE:
            canal.enviar(respuesta(False, f"Mensaje vacío o de más de {C.MAX_MENSAJE} caracteres"))
        else:
            estado.difundir(sesion.sala, {"tipo": "MSG", "de": sesion.usuario, "sala": sesion.sala, "texto": texto.strip()})
            canal.enviar(respuesta(True, "Enviado"))

    elif cmd == "ARCHIVO_SUBIDO":
        # El cliente avisa que terminó de subir por FTP; el servidor lo verifica en disco
        nombre = pedido.get("nombre")
        if not sesion.sala:
            canal.enviar(respuesta(False, "No estás en ninguna sala"))
        elif not isinstance(nombre, str) or not ARCHIVO_VALIDO.match(nombre):
            canal.enviar(respuesta(False, "Nombre de archivo inválido"))
        else:
            ruta = os.path.join(C.DIR_RESPALDO, sesion.sala, nombre)
            if not os.path.isfile(ruta):
                canal.enviar(respuesta(False, "El archivo no aparece en el repositorio de la sala"))
            else:
                tamano = os.path.getsize(ruta)
                enviar_evento("TCP", "ARCHIVO_RESPALDADO", f"sala={sesion.sala} archivo={nombre} bytes={tamano} por={sesion.usuario}")
                estado.difundir(sesion.sala, {"tipo": "SISTEMA", "texto": f"{sesion.usuario} respaldó '{nombre}' ({tamano} bytes)"})
                canal.enviar(respuesta(True, "Notificación enviada a la sala"))

    elif cmd == "SALIR":
        canal.enviar(respuesta(True, "Hasta luego"))
        return False

    else:
        canal.enviar(respuesta(False, "Comando desconocido"))
    return True


def atender_cliente(estado, conexion, direccion, contexto_tls):
    sesion = None
    canal = None
    try:
        conexion.settimeout(10)  # tiempo máximo para el apretón de manos TLS
        if contexto_tls is not None:
            conexion = contexto_tls.wrap_socket(conexion, server_side=True)
        canal = Canal(conexion, inactividad=1800)  # 30 min sin datos = se cierra
        sesion = autenticar(estado, canal, direccion)
        while sesion:
            pedido = canal.recibir()
            if pedido is None or not procesar(estado, sesion, pedido):
                break
    except (ssl.SSLError, OSError, ValueError) as e:
        # cliente caído, protocolo inválido o TLS fallido: se cierra solo esta conexión
        enviar_evento("TCP", "CONEXION_ERROR", f"ip={direccion[0]} {type(e).__name__}: {e}")
    finally:
        if sesion:
            estado.salir_de_sala(sesion)
            with estado.cerrojo:
                estado.sesiones.pop(sesion.usuario, None)
            enviar_evento("TCP", "LOGOUT", f"usuario={sesion.usuario}")
        if canal:
            canal.cerrar()
        else:
            try:
                conexion.close()
            except OSError:
                pass


def main():
    estado = Estado()
    contexto = None
    if C.USAR_TLS:
        contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        contexto.minimum_version = ssl.TLSVersion.TLSv1_2
        contexto.num_tickets = 0  # sin tickets de sesión: menos mensajes posteriores al saludo
        contexto.load_cert_chain(C.CERT, C.LLAVE)

    servidor = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    servidor.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    servidor.bind((C.HOST_ESCUCHA, C.PUERTO_TCP))
    servidor.listen(50)
    servidor.settimeout(1.0)
    modo = "TLS" if contexto else "SIN CIFRAR"
    print(f"[TCP] Escuchando en {C.HOST_ESCUCHA}:{C.PUERTO_TCP} ({modo}). Ctrl+C para detener.", flush=True)
    enviar_evento("TCP", "SERVIDOR_INICIO", f"puerto={C.PUERTO_TCP} {modo}")
    try:
        while True:
            try:
                conexion, direccion = servidor.accept()
            except socket.timeout:
                continue
            threading.Thread(target=atender_cliente, args=(estado, conexion, direccion, contexto), daemon=True).start()
    except KeyboardInterrupt:
        print("\n[TCP] Servidor detenido.")
    finally:
        servidor.close()


if __name__ == "__main__":
    main()
