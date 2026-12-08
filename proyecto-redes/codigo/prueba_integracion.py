"""Prueba de integración automática de todo el sistema (en una sola máquina).

Levanta los servidores TCP, UDP, FTP y el panel en puertos de prueba, conecta
clientes reales y verifica cada requisito. Imprime [OK]/[FALLO] por prueba.

Ejecución:  python prueba_integracion.py
"""
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

# --- Entorno de prueba aislado (antes de importar config) ----------------
TMP = tempfile.mkdtemp(prefix="chat_prueba_")
os.environ.update({
    "CHAT_HOST": "127.0.0.1", "CHAT_HOST_UDP": "127.0.0.1",
    "CHAT_PUERTO_TCP": "15000", "CHAT_PUERTO_UDP": "15001", "CHAT_PUERTO_FTP": "12121",
    "CHAT_PUERTO_HTTP": "18080", "CHAT_FTP_PASIVO_INI": "62000", "CHAT_FTP_PASIVO_FIN": "62010",
    "CHAT_DATOS": os.path.join(TMP, "datos"), "CHAT_RESPALDO": os.path.join(TMP, "respaldo"),
    "CHAT_DESCARGAS": os.path.join(TMP, "descargas"), "CHAT_LATIDO": "0.5", "CHAT_TIMEOUT": "3",
})
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                      # noqa: E402
from cliente import ClienteChat         # noqa: E402

resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append(bool(condicion))
    print(f"[{'OK' if condicion else 'FALLO'}] {nombre}" + (f"  ->  {detalle}" if detalle else ""), flush=True)


def esperar(condicion, limite=8.0):
    fin = time.time() + limite
    while time.time() < fin:
        if condicion():
            return True
        time.sleep(0.1)
    return False


def puerto_abierto(puerto):
    try:
        socket.create_connection(("127.0.0.1", puerto), timeout=0.5).close()
        return True
    except OSError:
        return False


def leer_presencia():
    with open(C.ARCHIVO_PRESENCIA, encoding="utf-8") as f:
        return {u["usuario"]: u for u in json.load(f)["usuarios"]}


def main():
    aqui = os.path.dirname(os.path.abspath(__file__))
    procesos = []
    recibido = []
    try:
        print(f"Directorio temporal de la prueba: {TMP}\n")
        # UDP primero: recibe los eventos de los demás
        for script in ("servidor_udp.py", "servidor_ftp.py", "servidor_tcp.py", "panel_web.py"):
            procesos.append(subprocess.Popen([sys.executable, os.path.join(aqui, script)],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE))
        comprobar("Servidores levantados (TCP, FTP y panel HTTP)",
                  esperar(lambda: all(puerto_abierto(p) for p in (C.PUERTO_TCP, C.PUERTO_FTP, C.PUERTO_HTTP))))

        # ---------------- Autenticación (TCP + TLS) ----------------
        ana = ClienteChat(salida=lambda t: recibido.append(("ana", t)))
        bob = ClienteChat(salida=lambda t: recibido.append(("bob", t)))
        ana.conectar()
        bob.conectar()
        comprobar("Conexión TCP con TLS", ana._activo and bob._activo, f"cifrado={ana.canal.sock.version()}")
        comprobar("Login sin cuenta es rechazado", not ana.autenticar("ana", "secreta1")["ok"])
        comprobar("Registro de 'ana'", ana.autenticar("ana", "secreta1", registrar=True)["ok"])
        comprobar("Registro de 'bob'", bob.autenticar("bob", "clave123", registrar=True)["ok"])
        malo = ClienteChat()
        malo.conectar()
        comprobar("Contraseña incorrecta es rechazada", not malo.autenticar("ana", "otra-clave")["ok"])
        comprobar("Sesión duplicada es rechazada", not malo.autenticar("ana", "secreta1")["ok"])
        malo.cerrar()
        with open(C.ARCHIVO_USUARIOS, encoding="utf-8") as f:
            guardado = f.read()
        comprobar("Contraseñas guardadas con hash+sal (no en texto plano)", "secreta1" not in guardado and '"sal"' in guardado)

        # ---------------- Salas y mensajes (TCP) ----------------
        comprobar("Crear sala 'equipo1'", ana.crear_sala("equipo1")["ok"])
        comprobar("Crear sala duplicada falla", not ana.crear_sala("equipo1")["ok"])
        comprobar("Nombre de sala con '../' es rechazado", not ana.crear_sala("../x")["ok"])
        comprobar("Ana se une a 'equipo1'", ana.unirse("equipo1")["ok"])
        comprobar("Bob se une a 'equipo1'", bob.unirse("equipo1")["ok"])
        comprobar("Ana ve a Bob en la sala", set(ana.usuarios()["miembros"]) == {"ana", "bob"})
        ana.mensaje("Hola equipo")
        comprobar("Bob recibe el mensaje de Ana", esperar(lambda: ("bob", "[equipo1] ana: Hola equipo") in recibido))
        comprobar("Mensaje vacío es rechazado", not ana.mensaje("   ")["ok"])
        comprobar("Mensaje de 501 caracteres es rechazado", not ana.mensaje("x" * 501)["ok"])
        carlos = ClienteChat()
        carlos.conectar()
        carlos.autenticar("carlos", "abcd1234", registrar=True)
        comprobar("Comando sin estar en sala es rechazado", not carlos.mensaje("hola")["ok"])
        carlos.cerrar()

        # ---------------- Presencia (UDP) ----------------
        comprobar("UDP: Ana y Bob presentes (lista recibida por UDP)",
                  esperar(lambda: set(ana.presentes) == {"ana", "bob"} and set(bob.presentes) == {"ana", "bob"}),
                  f"ana ve {ana.presentes}")

        # ---------------- Pérdida y desorden en UDP ----------------
        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        secuencia = [1, 2, 5, 4, 4, 6]  # 3 se pierde, 4 llega tarde, 4 se duplica
        for seq in secuencia:
            raw.sendto(json.dumps({"tipo": "PRESENCIA", "usuario": "sensor", "sala": "equipo1",
                                   "sesion": "prueba", "seq": seq}).encode(), ("127.0.0.1", C.PUERTO_UDP))
            time.sleep(0.05)
        esperar(lambda: "sensor" in leer_presencia() and leer_presencia()["sensor"]["recibidos"] == 6)
        s = leer_presencia().get("sensor", {})
        comprobar("UDP: secuencia 1,2,5,4,4,6 -> 1 perdido, 1 desordenado, 1 duplicado",
                  (s.get("perdidos"), s.get("desordenados"), s.get("duplicados")) == (1, 1, 1),
                  f"perdidos={s.get('perdidos')} desordenados={s.get('desordenados')} duplicados={s.get('duplicados')}")
        raw.sendto(b"esto no es json", ("127.0.0.1", C.PUERTO_UDP))
        raw.sendto(json.dumps({"tipo": "PRESENCIA", "usuario": "../../x", "sala": "a", "sesion": "s", "seq": 1}).encode(),
                   ("127.0.0.1", C.PUERTO_UDP))
        time.sleep(0.3)
        comprobar("UDP: datagramas basura y usuario inválido se descartan sin caer el servidor",
                  "../../x" not in leer_presencia())
        raw.close()
        comprobar("UDP: sin latidos durante el tiempo límite, el usuario pasa a ausente",
                  esperar(lambda: leer_presencia()["sensor"]["en_linea"] is False, limite=8))

        # Pérdida simulada en un cliente real (40 %)
        lossy = ClienteChat(simular_perdida=0.4)
        lossy.conectar()
        lossy.autenticar("lossy", "clave123", registrar=True)
        lossy.unirse("equipo1")
        time.sleep(6)
        l = leer_presencia().get("lossy", {})
        comprobar("UDP: con 40 % de pérdida simulada el usuario sigue presente y se cuentan los latidos perdidos",
                  l.get("en_linea") and l.get("perdidos", 0) >= 1,
                  f"recibidos={l.get('recibidos')} perdidos={l.get('perdidos')}")
        lossy.cerrar()

        # ---------------- FTP + notificación ----------------
        origen = os.path.join(TMP, "informe final.txt")
        with open(origen, "wb") as f:
            f.write(os.urandom(300_000))  # 300 KB binarios
        recibido.clear()
        res = ana.subir(origen)
        comprobar("FTP: Ana sube un archivo de 300 KB a su sala", res["ok"], res["msg"])
        comprobar("Notificación TCP: Bob se entera del respaldo",
                  esperar(lambda: any(q == "bob" and "informe final.txt" in t and "respaldó" in t for q, t in recibido)))
        comprobar("FTP: el archivo quedó en la carpeta de la sala",
                  os.path.isfile(os.path.join(C.DIR_RESPALDO, "equipo1", "informe final.txt")))
        comprobar("FTP: Bob lista el archivo", "informe final.txt" in bob.archivos().get("archivos", []))
        res = bob.bajar("informe final.txt")
        sha = lambda ruta: hashlib.sha256(open(ruta, "rb").read()).hexdigest()
        comprobar("FTP: Bob descarga y el contenido es idéntico (SHA-256)", res["ok"] and sha(res["ruta"]) == sha(origen))
        comprobar("FTP: nombre con '../' es rechazado al descargar", not bob.bajar("../datos/usuarios.json")["ok"])
        comprobar("FTP: archivo inexistente es rechazado", not bob.bajar("nada.txt")["ok"])
        # Aislamiento: Carlos en otra sala no ve el archivo
        dora = ClienteChat()
        dora.conectar()
        dora.autenticar("dora", "clave123", registrar=True)
        dora.crear_sala("otra")
        dora.unirse("otra")
        r_dora = dora.archivos()
        comprobar("Aislamiento: otra sala no ve los archivos de 'equipo1'", r_dora.get("archivos") == [], str(r_dora))
        dora.cerrar()
        # FTP directo con credenciales malas
        from ftplib import FTP, error_perm
        ftp = FTP()
        ftp.connect("127.0.0.1", C.PUERTO_FTP, timeout=5)
        try:
            ftp.login("intruso", "x")
            malo_ftp = False
        except error_perm:
            malo_ftp = True
        comprobar("FTP: credenciales incorrectas son rechazadas", malo_ftp)
        ftp.close()

        # ---------------- Salida y timeouts de presencia ----------------
        bob.salir_sala()
        comprobar("UDP: aviso de salida marca ausente a Bob",
                  esperar(lambda: leer_presencia().get("bob", {}).get("en_linea") is False))
        ana.cerrar()  # corta los latidos sin aviso de salida previo en la sala; el SALIDA lo envía cerrar()
        bob.cerrar()

        # ---------------- Panel y bitácora ----------------
        with urllib.request.urlopen(f"http://127.0.0.1:{C.PUERTO_HTTP}/api/estado", timeout=5) as r:
            estado = json.loads(r.read().decode())
        comprobar("Panel HTTP responde con presencia, archivos y eventos",
                  "equipo1" in estado["archivos"] and len(estado["presencia"]["usuarios"]) >= 2 and estado["eventos"])
        with urllib.request.urlopen(f"http://127.0.0.1:{C.PUERTO_HTTP}/", timeout=5) as r:
            comprobar("Panel HTTP sirve la página principal", r.status == 200 and b"Panel de monitoreo" in r.read())
        time.sleep(0.5)
        with open(C.ARCHIVO_EVENTOS, encoding="utf-8") as f:
            bitacora = f.read()
        for evento in ("LOGIN_FALLIDO", "SALA_CREADA", "ARCHIVO_RESPALDADO", "SUBIDA", "DESCARGA", "PRESENTE", "AUSENTE"):
            comprobar(f"Bitácora central registró {evento}", f"| {evento} |" in bitacora)

        # ---------------- Monitoreo de puertos ----------------
        print("\n--- Puertos en escucha durante la prueba (monitoreo) ---")
        # Windows: netstat -ano. Linux: ss, netstat o lsof según lo que exista.
        candidatos = [["netstat", "-ano"]] if os.name == "nt" else [
            ["ss", "-tulnp"], ["netstat", "-tulnp"], ["lsof", "-nP", "-iTCP", "-iUDP"]]
        claves = (f":{C.PUERTO_TCP}", f":{C.PUERTO_UDP}", f":{C.PUERTO_FTP}", f":{C.PUERTO_HTTP}")
        for orden in candidatos:
            try:
                salida = subprocess.run(orden, capture_output=True, text=True, timeout=10).stdout
            except (OSError, subprocess.SubprocessError):
                continue
            print("$ " + " ".join(orden))
            for linea in salida.splitlines():
                if linea.startswith(("Netid", "Proto", "COMMAND")) or any(c in linea for c in claves):
                    print(linea)
            break
        else:
            print("(no hay herramienta de monitoreo disponible)")

        print("\n--- Bitácora central (últimas líneas) ---")
        print("\n".join(bitacora.strip().splitlines()[-12:]))
    finally:
        for p in procesos:
            p.terminate()
        for p in procesos:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
            errores = p.stderr.read().decode(errors="replace").strip() if p.stderr else ""
            if "Traceback" in errores and "KeyboardInterrupt" not in errores:
                print("[stderr de un servidor]", errores[-400:])

    total, bien = len(resultados), sum(resultados)
    print(f"\nRESULTADO: {bien}/{total} pruebas correctas")
    sys.exit(0 if bien == total else 1)


if __name__ == "__main__":
    main()
