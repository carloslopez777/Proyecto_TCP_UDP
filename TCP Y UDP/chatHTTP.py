import json
import mimetypes
import os
import re
import socket
import threading
import time
from http import HTTPStatus
from urllib.parse import urlsplit, parse_qs, unquote

CARPETA_ARCHIVOS = "archivos_chat"
ARCHIVO_HISTORIAL = "historial_chat.json"
MAX_CABECERAS = 16 * 1024            
MAX_CUERPO = 50 * 1024 * 1024        
MAX_TEXTO = 2000                    
TTL_PRESENCIA = 10                   

RE_NOMBRE = re.compile(r'^[A-Za-z0-9_-]{1,32}$')  

lock_estado = threading.RLock()
ESTADO = {"salas": {}}

from collections import deque

INICIO_SERVIDOR = time.time()
METRICAS = {
    "conexiones_activas": 0,
    "conexiones_total": 0,
    "peticiones": 0,
    "errores": 0,
    "bytes_recibidos": 0,
    "bytes_enviados": 0,
    "udp_recibidos": 0,
    "udp_perdidos": 0,
    "udp_desordenados": 0,
    "udp_invalidos": 0,
}
BITACORA = deque(maxlen=150)

def registrar_evento(tipo, detalle):
    with lock_estado:
        BITACORA.append({
            "hora": time.strftime("%H:%M:%S"),
            "tipo": tipo,
            "detalle": detalle
        })

class ErrorHTTP(Exception):
    def __init__(self, codigo, mensaje):
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje

class RespuestaArchivo:
    def __init__(self, ruta, nombre):
        self.ruta = ruta
        self.nombre = nombre

def _guardar_historial():
    datos = {s: d["mensajes"] for s, d in ESTADO["salas"].items()}
    tmp = ARCHIVO_HISTORIAL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, indent=2, ensure_ascii=False)
    os.replace(tmp, ARCHIVO_HISTORIAL)

def cargar_historial():
    os.makedirs(CARPETA_ARCHIVOS, exist_ok=True)
    with lock_estado:
        if os.path.exists(ARCHIVO_HISTORIAL):
            try:
                with open(ARCHIVO_HISTORIAL, "r", encoding="utf-8") as f:
                    for sala, msgs in json.load(f).items():
                        ESTADO["salas"][sala] = {"mensajes": msgs, "presencia": {}}
            except (json.JSONDecodeError, OSError):
                print("[HTTP] Historial ilegible, se inicia vacío.")

def _validar_nombre(valor, campo):
    if not isinstance(valor, str) or not RE_NOMBRE.match(valor):
        raise ErrorHTTP(400, f"'{campo}' inválido (solo letras, números, _ y -, máx. 32).")
    return valor

def _sanear_archivo(nombre):
    """Evita path traversal e inyección de caracteres raros en el nombre."""
    nombre = os.path.basename(nombre.replace("\\", "/"))
    nombre = re.sub(r'[^\w.\- ()]', '_', nombre).strip(" .")
    return nombre[:100]

def _obtener_sala(sala, crear=False):
    _validar_nombre(sala, "sala")
    with lock_estado:
        if sala not in ESTADO["salas"]:
            if not crear:
                raise ErrorHTTP(404, f"La sala '{sala}' no existe.")
            ESTADO["salas"][sala] = {"mensajes": [], "presencia": {}}
            os.makedirs(os.path.join(CARPETA_ARCHIVOS, sala), exist_ok=True)
            _guardar_historial()
        return ESTADO["salas"][sala]

def _agregar_mensaje(sala, mensaje):
    with lock_estado:
        s = _obtener_sala(sala)
        mensaje["id"] = len(s["mensajes"]) + 1
        mensaje["timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
        s["mensajes"].append(mensaje)
        _guardar_historial()
        return mensaje

def _en_linea(sala):
    ahora = time.time()
    with lock_estado:
        s = ESTADO["salas"].get(sala)
        if not s:
            return []
        return sorted(u for u, t in s["presencia"].items() if ahora - t <= TTL_PRESENCIA)

def registrar_evento_udp(sala, usuario, tipo, perdidos=0, desordenado=False, invalido=False):
    if invalido:
        with lock_estado:
            METRICAS["udp_invalidos"] += 1
        registrar_evento("ERROR", "Datagrama UDP malformado o incompleto")
        return False
    if not (RE_NOMBRE.match(str(sala)) and RE_NOMBRE.match(str(usuario))):
        with lock_estado:
            METRICAS["udp_invalidos"] += 1
        return False
    with lock_estado:
        METRICAS["udp_recibidos"] += 1
        if perdidos > 0:
            METRICAS["udp_perdidos"] += perdidos
        if desordenado:
            METRICAS["udp_desordenados"] += 1
        s = ESTADO["salas"].get(sala)
        if s is None:
            return False
        if tipo == "HEARTBEAT":
            s["presencia"][usuario] = time.time()
            registrar_evento("PRESENCIA", f"{usuario} activo en '{sala}'")
        elif tipo == "SALIR":
            s["presencia"].pop(usuario, None)
            registrar_evento("PRESENCIA", f"{usuario} salió de '{sala}'")
        return True

def _json_cuerpo(cuerpo):
    try:
        datos = json.loads(cuerpo.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ErrorHTTP(400, "El cuerpo no es JSON válido.")
    if not isinstance(datos, dict):
        raise ErrorHTTP(400, "Se esperaba un objeto JSON.")
    return datos

def _listar_archivos(sala):
    carpeta = os.path.join(CARPETA_ARCHIVOS, sala)
    if not os.path.isdir(carpeta):
        return []
    return [{"nombre": n, "tamano": os.path.getsize(os.path.join(carpeta, n))}
            for n in sorted(os.listdir(carpeta))
            if os.path.isfile(os.path.join(carpeta, n))]

def _guardar_archivo(sala, nombre, datos):
    carpeta = os.path.join(CARPETA_ARCHIVOS, sala)
    base, ext = os.path.splitext(nombre)
    with lock_estado:                 # evita colisiones de nombre entre hilos
        os.makedirs(carpeta, exist_ok=True)
        final, n = nombre, 1
        while os.path.exists(os.path.join(carpeta, final)):
            final = f"{base} ({n}){ext}"
            n += 1
        with open(os.path.join(carpeta, final), "wb") as f:
            f.write(datos)
    return final

def enrutar(metodo, destino, headers, cuerpo):
    url = urlsplit(destino)
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    partes = [unquote(p) for p in url.path.strip("/").split("/")] if url.path.strip("/") else []

    if metodo == "OPTIONS":
        return 204, None

    if partes == []:
        if metodo != "GET":
            raise ErrorHTTP(405, "Método no permitido.")
        return 200, {"servicio": "Chat HTTP sobre TCP", "version": 1,
                     "rutas": ["GET /salas", "POST /salas", "GET|POST /salas/{sala}/mensajes",
                               "GET /salas/{sala}/presencia", "GET|POST /salas/{sala}/archivos",
                               "GET /archivos/{sala}/{nombre}"]}
        
    if partes == ["panel"] and metodo == "GET":
        ruta_panel = os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel.html")
        if not os.path.isfile(ruta_panel):
            raise ErrorHTTP(404, "No se encontró panel.html en el servidor.")
        return 200, RespuestaArchivo(ruta_panel, "panel.html")

    if partes == ["estadisticas"] and metodo == "GET":
        with lock_estado:
            salas_info = [
                {
                    "sala": s,
                    "mensajes": len(d["mensajes"]),
                    "archivos": len(_listar_archivos(s)),
                    "en_linea": _en_linea(s),
                }
                for s, d in sorted(ESTADO["salas"].items())
            ]
            return 200, {
                "uptime": int(time.time() - INICIO_SERVIDOR),
                "metricas": dict(METRICAS),
                "salas": salas_info,
                "bitacora": list(BITACORA),
            }

    if partes == ["salas"]:
        if metodo == "GET":
            with lock_estado:
                lista = [{"sala": s, "mensajes": len(d["mensajes"]), "en_linea": len(_en_linea(s))}
                         for s, d in sorted(ESTADO["salas"].items())]
            return 200, {"status": "OK", "salas": lista}
        if metodo == "POST":
            nombre = _validar_nombre(_json_cuerpo(cuerpo).get("sala"), "sala")
            existia = nombre in ESTADO["salas"]
            _obtener_sala(nombre, crear=True)
            return (200 if existia else 201), {"status": "OK", "sala": nombre, "creada": not existia}
        raise ErrorHTTP(405, "Método no permitido.")

    if len(partes) == 3 and partes[0] == "salas":
        sala, recurso = partes[1], partes[2]

        if recurso == "mensajes":
            if metodo == "GET":
                s = _obtener_sala(sala)
                try:
                    desde = int(query.get("desde", 0))
                except ValueError:
                    raise ErrorHTTP(400, "'desde' debe ser entero.")
                with lock_estado:
                    msgs = [m for m in s["mensajes"] if m["id"] > desde][:500]
                    ultimo = len(s["mensajes"])
                return 200, {"status": "OK", "sala": sala, "ultimo_id": ultimo, "mensajes": msgs}
            if metodo == "POST":
                datos = _json_cuerpo(cuerpo)
                usuario = _validar_nombre(datos.get("usuario"), "usuario")
                texto = datos.get("texto")
                if not isinstance(texto, str) or not texto.strip():
                    raise ErrorHTTP(400, "'texto' vacío.")
                if len(texto) > MAX_TEXTO:
                    raise ErrorHTTP(413, f"Mensaje demasiado largo (máx. {MAX_TEXTO}).")
                m = _agregar_mensaje(sala, {"tipo": "texto", "usuario": usuario, "texto": texto.strip()})
                return 201, {"status": "OK", "id": m["id"]}
            raise ErrorHTTP(405, "Método no permitido.")

        if recurso == "presencia" and metodo == "GET":
            _obtener_sala(sala)
            return 200, {"status": "OK", "sala": sala, "en_linea": _en_linea(sala)}

        if recurso == "archivos":
            if metodo == "GET":
                _obtener_sala(sala)
                return 200, {"status": "OK", "sala": sala, "archivos": _listar_archivos(sala)}
            if metodo == "POST":
                _obtener_sala(sala)
                usuario = _validar_nombre(query.get("usuario"), "usuario")
                nombre = _sanear_archivo(query.get("nombre", ""))
                if not nombre:
                    raise ErrorHTTP(400, "Falta el parámetro 'nombre'.")
                if not cuerpo:
                    raise ErrorHTTP(400, "El archivo está vacío.")
                final = _guardar_archivo(sala, nombre, cuerpo)
                _agregar_mensaje(sala, {"tipo": "archivo", "usuario": usuario,
                                        "nombre": final, "tamano": len(cuerpo)})
                return 201, {"status": "OK", "nombre": final, "tamano": len(cuerpo)}
            raise ErrorHTTP(405, "Método no permitido.")

    if len(partes) == 3 and partes[0] == "archivos":
        if metodo != "GET":
            raise ErrorHTTP(405, "Método no permitido.")
        sala, nombre = partes[1], partes[2]
        _obtener_sala(sala)
        if nombre != _sanear_archivo(nombre) or not nombre:
            raise ErrorHTTP(404, "Archivo no encontrado.")
        ruta = os.path.join(CARPETA_ARCHIVOS, sala, nombre)
        if not os.path.isfile(ruta):
            raise ErrorHTTP(404, "Archivo no encontrado.")
        return 200, RespuestaArchivo(ruta, nombre)

    raise ErrorHTTP(404, "Ruta no encontrada.")

def leer_peticion(conn, buffer):
    """Lee UNA petición HTTP completa (cabeceras + cuerpo por Content-Length).
    Devuelve None si el cliente cerró. 'buffer' contiene bytes sobrantes (keep-alive)."""
    while b"\r\n\r\n" not in buffer:
        if len(buffer) > MAX_CABECERAS:
            raise ErrorHTTP(431, "Cabeceras demasiado grandes.")
        chunk = conn.recv(4096)
        if not chunk:
            return None
        buffer += chunk

    cab_bytes, _, resto = buffer.partition(b"\r\n\r\n")
    lineas = cab_bytes.decode("latin-1").split("\r\n")
    partes = lineas[0].split(" ")
    if len(partes) != 3 or not partes[2].startswith("HTTP/"):
        raise ErrorHTTP(400, "Línea de petición inválida.")
    metodo, destino, version = partes

    headers = {}
    for linea in lineas[1:]:
        if ":" not in linea:
            raise ErrorHTTP(400, "Cabecera mal formada.")
        k, v = linea.split(":", 1)
        headers[k.strip().lower()] = v.strip()

    if "transfer-encoding" in headers:
        raise ErrorHTTP(501, "Transfer-Encoding no soportado; usa Content-Length.")
    try:
        largo = int(headers.get("content-length", "0"))
    except ValueError:
        raise ErrorHTTP(400, "Content-Length inválido.")
    if largo < 0:
        raise ErrorHTTP(400, "Content-Length inválido.")
    if largo > MAX_CUERPO:
        raise ErrorHTTP(413, f"Cuerpo demasiado grande (máx. {MAX_CUERPO // (1024*1024)} MB).")

    if headers.get("expect", "").lower() == "100-continue" and len(resto) < largo:
        conn.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")

    datos = bytearray(resto)
    while len(datos) < largo:
        chunk = conn.recv(min(65536, largo - len(datos)))
        if not chunk:
            raise ConnectionError("El cliente cerró durante el envío del cuerpo.")
        datos.extend(chunk)

    cuerpo = bytes(datos[:largo])
    sobrante = bytes(datos[largo:])
    return metodo, destino, version, headers, cuerpo, sobrante

def _cabeceras(codigo, tipo, largo, cerrar, extra=None):
    lineas = [f"HTTP/1.1 {codigo} {HTTPStatus(codigo).phrase}",
              f"Content-Type: {tipo}",
              f"Content-Length: {largo}",
              f"Connection: {'close' if cerrar else 'keep-alive'}",
              "Access-Control-Allow-Origin: *",
              "Access-Control-Allow-Methods: GET, POST, OPTIONS",
              "Access-Control-Allow-Headers: Content-Type"]
    lineas += extra or []
    return ("\r\n".join(lineas) + "\r\n\r\n").encode("latin-1")

def enviar_json(conn, codigo, obj, cerrar=False):
    cuerpo = b"" if obj is None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
    conn.sendall(_cabeceras(codigo, "application/json; charset=utf-8", len(cuerpo), cerrar) + cuerpo)

def enviar_archivo(conn, resp, cerrar=False):
    tipo = mimetypes.guess_type(resp.nombre)[0] or "application/octet-stream"
    if resp.nombre.endswith(".html"):
        tipo = "text/html; charset=utf-8"
        extra = []
    else:
        extra = [f'Content-Disposition: attachment; filename="{resp.nombre}"']
    tam = os.path.getsize(resp.ruta)
    cab = _cabeceras(200, tipo, tam, cerrar, extra)
    conn.sendall(cab)
    with lock_estado:
        METRICAS["bytes_enviados"] += len(cab) + tam
    with open(resp.ruta, "rb") as f:
        while True:
            bloque = f.read(65536)
            if not bloque:
                break
            conn.sendall(bloque)

def atender_conexion(conn, addr):
    buffer = b""
    with lock_estado:
        METRICAS["conexiones_activas"] += 1
        METRICAS["conexiones_total"] += 1
    registrar_evento("TCP", f"Conexión abierta desde {addr[0]}:{addr[1]}")
    try:
        while True:
            try:
                req = leer_peticion(conn, buffer)
            except ErrorHTTP as e:
                with lock_estado:
                    METRICAS["errores"] += 1
                enviar_json(conn, e.codigo, {"status": "ERROR", "mensaje": e.mensaje}, cerrar=True)
                return
            if req is None:
                return
            metodo, destino, version, headers, cuerpo, buffer = req
            cerrar = headers.get("connection", "").lower() == "close" or version == "HTTP/1.0"
            with lock_estado:
                METRICAS["peticiones"] += 1
                METRICAS["bytes_recibidos"] += len(cuerpo) + 256
            if destino != "/estadisticas" and not destino.endswith("/mensajes?desde=0"):
                registrar_evento("HTTP", f"{addr[0]} {metodo} {destino}")

            try:
                codigo, resultado = enrutar(metodo, destino, headers, cuerpo)
            except ErrorHTTP as e:
                with lock_estado:
                    METRICAS["errores"] += 1
                codigo, resultado = e.codigo, {"status": "ERROR", "mensaje": e.mensaje}
            except Exception as e:
                with lock_estado:
                    METRICAS["errores"] += 1
                print(f"[HTTP ERROR] {e!r}")
                codigo, resultado = 500, {"status": "ERROR", "mensaje": "Error interno."}

            if isinstance(resultado, RespuestaArchivo):
                enviar_archivo(conn, resultado, cerrar)
            else:
                enviar_json(conn, codigo, resultado, cerrar)
            if cerrar:
                return
    except socket.timeout:
        pass
    except (ConnectionError, BrokenPipeError):
        pass
    finally:
        with lock_estado:
            METRICAS["conexiones_activas"] = max(0, METRICAS["conexiones_activas"] - 1)

cargar_historial()