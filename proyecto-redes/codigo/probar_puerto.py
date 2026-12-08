"""Herramienta de diagnóstico: ¿se puede llegar a un puerto del servidor?

Sirve para las pruebas "antes y después" del cortafuegos.

  python probar_puerto.py tcp 192.168.10.10 5000
  python probar_puerto.py udp 192.168.10.10 5001

Interpretación (TCP):
  ABIERTO    se completó el saludo de tres vías: hay servicio y nada lo bloquea
  CERRADO    llegó un RST: la máquina responde pero no hay servicio en ese puerto
  FILTRADO   no hay respuesta (timeout): un cortafuegos descarta los paquetes
Para UDP se envía un latido de presencia y se espera la respuesta del servidor
(UDP no tiene saludo, así que la prueba es a nivel de aplicación).
Código de salida: 0 si el puerto es alcanzable, 1 si no.
"""
import json
import socket
import sys
import time
import uuid


def probar_tcp(host, puerto):
    inicio = time.time()
    try:
        socket.create_connection((host, puerto), timeout=3).close()
        print(f"TCP {host}:{puerto} -> ABIERTO ({(time.time() - inicio) * 1000:.0f} ms)")
        return True
    except ConnectionRefusedError:
        print(f"TCP {host}:{puerto} -> CERRADO (conexión rechazada: no hay servicio escuchando)")
    except (socket.timeout, TimeoutError):
        print(f"TCP {host}:{puerto} -> FILTRADO (sin respuesta tras 3 s: un cortafuegos descarta los paquetes)")
    except OSError as e:
        print(f"TCP {host}:{puerto} -> ERROR ({e})")
    return False


def probar_udp(host, puerto):
    sesion = uuid.uuid4().hex[:12]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(2)
    latido = {"tipo": "PRESENCIA", "usuario": "diagnostico", "sala": "diagnostico", "sesion": sesion, "seq": 1}
    try:
        sock.sendto(json.dumps(latido).encode(), (host, puerto))
        datos, _ = sock.recvfrom(2048)
        if json.loads(datos.decode()).get("tipo") == "PRESENTES":
            print(f"UDP {host}:{puerto} -> RESPONDE (el servidor contestó el latido de prueba)")
            return True
        print(f"UDP {host}:{puerto} -> respuesta inesperada")
    except (socket.timeout, TimeoutError):
        print(f"UDP {host}:{puerto} -> SIN RESPUESTA en 2 s (puerto bloqueado o servicio detenido)")
    except (OSError, ValueError) as e:
        print(f"UDP {host}:{puerto} -> ERROR ({e})")
    finally:
        try:
            sock.sendto(json.dumps({"tipo": "SALIDA", "usuario": "diagnostico"}).encode(), (host, puerto))
        except OSError:
            pass
        sock.close()
    return False


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in ("tcp", "udp"):
        print(__doc__)
        sys.exit(2)
    protocolo, host, puerto = sys.argv[1], sys.argv[2], int(sys.argv[3])
    ok = probar_tcp(host, puerto) if protocolo == "tcp" else probar_udp(host, puerto)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
