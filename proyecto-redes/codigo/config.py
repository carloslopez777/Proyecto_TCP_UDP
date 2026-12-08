"""Configuración central del proyecto.

Todos los valores pueden sobrescribirse con variables de entorno (CHAT_*),
lo que permite ejecutar el sistema en otra IP o en otros puertos sin editar código.
"""
import os

CODIGO = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(CODIGO)


def _entero(nombre, defecto):
    return int(os.environ.get(nombre, defecto))


# --- Direcciones ---------------------------------------------------------
# IP del servidor tal como la ven los clientes (en la red de laboratorio: 192.168.10.10)
HOST_SERVIDOR = os.environ.get("CHAT_HOST", "127.0.0.1")
# Interfaz en la que escuchan los servidores ("0.0.0.0" = todas)
HOST_ESCUCHA = os.environ.get("CHAT_ESCUCHA", "0.0.0.0")
# El servidor TCP y el servidor FTP reportan eventos al registro central (UDP)
HOST_UDP = os.environ.get("CHAT_HOST_UDP", "127.0.0.1")

# --- Puertos -------------------------------------------------------------
PUERTO_TCP = _entero("CHAT_PUERTO_TCP", 5000)    # chat (TLS)
PUERTO_UDP = _entero("CHAT_PUERTO_UDP", 5001)    # presencia y eventos
PUERTO_FTP = _entero("CHAT_PUERTO_FTP", 2121)    # control FTP
PUERTOS_PASIVOS_FTP = (
    _entero("CHAT_FTP_PASIVO_INI", 60000),
    _entero("CHAT_FTP_PASIVO_FIN", 60010),
)                                                # datos FTP (modo pasivo)
PUERTO_HTTP = _entero("CHAT_PUERTO_HTTP", 8080)  # panel de monitoreo

# --- Seguridad -----------------------------------------------------------
USAR_TLS = os.environ.get("CHAT_TLS", "1") == "1"
CERT = os.path.join(RAIZ, "certs", "servidor.crt")
LLAVE = os.path.join(RAIZ, "certs", "servidor.key")
FTP_USUARIO = os.environ.get("CHAT_FTP_USUARIO", "respaldo")
FTP_CLAVE = os.environ.get("CHAT_FTP_CLAVE", "Redes2026!")

# --- Datos en disco ------------------------------------------------------
DIR_DATOS = os.environ.get("CHAT_DATOS", os.path.join(RAIZ, "datos"))
DIR_RESPALDO = os.environ.get("CHAT_RESPALDO", os.path.join(RAIZ, "respaldo"))
DIR_DESCARGAS = os.environ.get("CHAT_DESCARGAS", os.path.join(RAIZ, "descargas"))
ARCHIVO_USUARIOS = os.path.join(DIR_DATOS, "usuarios.json")
ARCHIVO_EVENTOS = os.path.join(DIR_DATOS, "eventos.log")
ARCHIVO_PRESENCIA = os.path.join(DIR_DATOS, "presencia.json")

# --- Parámetros de presencia (UDP) ---------------------------------------
INTERVALO_LATIDO = float(os.environ.get("CHAT_LATIDO", 3))    # segundos entre latidos
TIMEOUT_PRESENCIA = float(os.environ.get("CHAT_TIMEOUT", 10))  # sin latidos = ausente

# --- Validaciones compartidas --------------------------------------------
PATRON_NOMBRE = r"^[A-Za-z0-9_-]{1,20}$"                 # usuarios y salas
PATRON_ARCHIVO = r"^(?!\.)[A-Za-z0-9._ -]{1,100}$"       # archivos (ASCII, sin ocultos)
MAX_MENSAJE = 500
