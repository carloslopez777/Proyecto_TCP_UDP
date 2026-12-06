import socket
import json
import time
import socket
import json
import time
import uuid
import threading

SERVIDOR_IP = '127.0.0.1' 
PUERTO_UDP = 5005
INTERVALO = 3           
SIMULAR_FALLOS = False 

class ClienteUDP:
    def __init__(self, usuario, sala, ip=SERVIDOR_IP, puerto=PUERTO_UDP):
        self.usuario, self.sala = usuario, sala
        self.destino = (ip, puerto)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sesion = uuid.uuid4().hex[:8]   # distingue reinicios del cliente
        self.secuencia = 1
        self.detenido = threading.Event()
        self.lock = threading.Lock()

    def _enviar(self, tipo, secuencia=None):
        with self.lock:
            if secuencia is None:
                secuencia = self.secuencia
                self.secuencia += 1
            payload = {"tipo": tipo, "usuario": self.usuario, "sala": self.sala,
                       "sesion": self.sesion, "secuencia": secuencia,
                       "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.sock.sendto(json.dumps(payload).encode('utf-8'), self.destino)
        return secuencia

    def _bucle(self):
        while not self.detenido.is_set():
            if SIMULAR_FALLOS and self.secuencia == 4:
                print(f"[SIMULACIÓN RED] Paquete #{self.secuencia} perdido en tránsito.")
                with self.lock:
                    self.secuencia += 1
            else:
                seq = self._enviar("HEARTBEAT")
                if SIMULAR_FALLOS and seq == 6:
                    time.sleep(0.5)
                    self._enviar("HEARTBEAT", secuencia=2)
                    print("[SIMULACIÓN RED] Reenviando paquete viejo #2 fuera de orden.")
            self.detenido.wait(INTERVALO)

    def iniciar(self):
        threading.Thread(target=self._bucle, daemon=True).start()

    def cambiar_sala(self, nueva_sala):
        self._enviar("SALIR")
        self.sala = nueva_sala
        self.sesion = uuid.uuid4().hex[:8]
        with self.lock:
            self.secuencia = 1

    def detener(self):
        self.detenido.set()
        try:
            self._enviar("SALIR")
        finally:
            self.sock.close()


if __name__ == "__main__":
    # Prueba independiente: python cliente_udp.py usuario sala
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "ana"
    s = sys.argv[2] if len(sys.argv) > 2 else "general"
    c = ClienteUDP(u, s)
    print(f"[CLIENTE UDP] Heartbeat de {u} en sala {s} hacia {SERVIDOR_IP}:{PUERTO_UDP} (Ctrl+C para salir)")
    c.iniciar()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[CLIENTE UDP] Deteniendo...")
        c.detener()