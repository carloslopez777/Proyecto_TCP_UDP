"""Prueba de estrés del canal TCP/TLS: muchas sesiones cortas y concurrentes.

Seis hilos abren 40 sesiones cada uno (registro, unirse a una sala, mensaje y listado de
salas) contra servidores recién levantados y cuentan cuántas fallan. Sirvió para detectar el
uso simultáneo de lectura y escritura sobre un mismo socket TLS (ver reporte, sección 4.5).

Ejecución:  python prueba_estres.py        Resultado esperado: sesiones=240 fallos=0
"""
import os
import subprocess
import sys
import tempfile
import threading
import time

TMP = tempfile.mkdtemp(prefix="chat_estres_")
os.environ.update({
    "CHAT_HOST": "127.0.0.1", "CHAT_HOST_UDP": "127.0.0.1", "CHAT_PUERTO_TCP": "15300", "CHAT_PUERTO_UDP": "15301",
    "CHAT_DATOS": os.path.join(TMP, "datos"), "CHAT_RESPALDO": os.path.join(TMP, "respaldo"),
    "CHAT_DESCARGAS": os.path.join(TMP, "descargas"),
})
AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from cliente import ClienteChat  # noqa: E402

fallos, total, cerrojo = [], [0], threading.Lock()


def trabajo(n):
    for i in range(40):
        usuario = f"u{n}_{i}"
        c = ClienteChat(salida=lambda t: None)
        try:
            c.conectar()
            pasos = (("registro", lambda: c.autenticar(usuario, "abcd1234", registrar=True)),
                     ("unirse", lambda: c.unirse("general")), ("mensaje", lambda: c.mensaje("hola")),
                     ("salas", lambda: c.salas()))
            for nombre, paso in pasos:
                r = paso()
                if not r["ok"]:
                    raise RuntimeError(f"{nombre}: {r['msg']} (error={c.ultimo_error})")
        except Exception as e:  # noqa: BLE001 - se cuenta cualquier fallo de la sesión
            with cerrojo:
                fallos.append(f"{usuario}: {type(e).__name__}: {e}")
        finally:
            c.cerrar()
            with cerrojo:
                total[0] += 1


def main():
    procesos = [subprocess.Popen([sys.executable, os.path.join(AQUI, s)], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL) for s in ("servidor_udp.py", "servidor_tcp.py")]
    try:
        time.sleep(2)
        hilos = [threading.Thread(target=trabajo, args=(n,)) for n in range(6)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
    finally:
        for p in procesos:
            p.terminate()
    print(f"sesiones={total[0]} fallos={len(fallos)}")
    for f in fallos[:5]:
        print("  ", f)
    sys.exit(0 if not fallos else 1)


if __name__ == "__main__":
    main()
