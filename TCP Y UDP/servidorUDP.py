import socket
import json
import chatHTTP

HOST = '0.0.0.0'  
PUERTO_UDP = 5005
TIPOS_VALIDOS = ("HEARTBEAT", "SALIR")

def iniciar_servidor_udp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((HOST, PUERTO_UDP))
    print(f"[SERVIDOR UDP] Escuchando presencia en {HOST}:{PUERTO_UDP}...")

    ultimas_secuencias = {}

    while True:
        try:
            datos_bytes, direccion = sock.recvfrom(1024)
            datos = json.loads(datos_bytes.decode('utf-8'))
            
            tipo = datos.get("tipo")
            usuario = datos.get("usuario")
            sala = datos.get("sala")
            sesion = datos.get("sesion")
            seq = datos.get("secuencia")

            if tipo not in TIPOS_VALIDOS or not usuario or not sala or seq is None:
                print(f"[ADVERTENCIA] Paquete UDP incompleto desde {direccion}")
                continue

            clave = (usuario, sala, sesion)
            ultimo_seq = ultimas_secuencias.get(clave, 0)

            if tipo == "SALIR":
                ultimas_secuencias.pop(clave, None)
                chatHTTP.registrar_evento_udp(sala, usuario, "SALIR")
                print(f"[UDP SALIR] {usuario} salió de '{sala}'")
                continue
            
            if seq > ultimo_seq:
                estado = "OK" if seq == ultimo_seq + 1 else f"PÉRDIDA ({seq - ultimo_seq - 1} paq.)"
                ultimas_secuencias[clave] = seq
                if chatHTTP.registrar_evento_udp(sala, usuario, "HEARTBEAT"):
                    print(f"[UDP HEARTBEAT] {usuario}@{sala} (Seq #{seq}) -> {estado}")
            else:
                print(f"[UDP DESORDENADO] {usuario}@{sala} Seq #{seq} (se esperaba > {ultimo_seq})")

        except json.JSONDecodeError:
            print(f"[ERROR] Datos corruptos (no es JSON válido) desde {direccion}")
        except Exception as e:
            print(f"[ERROR INESPERADO] {e}")

if __name__ == "__main__":
    iniciar_servidor_udp()