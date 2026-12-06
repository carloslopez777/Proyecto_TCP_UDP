import socket
import threading
import chatHTTP
import servidorUDP

HOST = '0.0.0.0'
PUERTO_TCP = 6006
ARCHIVO_HISTORIAL = "historial_alertas.json"
lock_archivo = threading.Lock()

def manejar_cliente(conn, addr):
    print(f"[CONEXIÓN TCP] Cliente conectado desde {addr}")
    conn.settimeout(15.0)  # Manejo de inactividad
    try:
        chatHTTP.atender_conexion(conn, addr)
    finally:
        conn.close()
        print(f"[CONEXIÓN CERRADA] {addr}")


def iniciar_servidor_tcp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((HOST, PUERTO_TCP))
    sock.listen(50)
    print(f"[SERVIDOR TCP/HTTP] Escuchando en http://{HOST}:{PUERTO_TCP} ...")

    try:
        while True:
            conn, addr = sock.accept()
            hilo = threading.Thread(target=manejar_cliente, args=(conn, addr), daemon=True)
            hilo.start()
    except KeyboardInterrupt:
        print("\n[SERVIDOR TCP] Apagando servidor...")
    finally:
        sock.close()


if __name__ == "__main__":
    threading.Thread(target=servidorUDP.iniciar_servidor_udp, daemon=True).start()
    iniciar_servidor_tcp()