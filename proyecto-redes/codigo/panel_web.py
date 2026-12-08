"""Panel web de monitoreo (puntos extra): usuarios presentes, estadísticas de
paquetes UDP, archivos respaldados por sala y últimos eventos de la bitácora.

Lee los archivos que escribe servidor_udp.py y la carpeta de respaldo; no
modifica nada. Es un servicio HTTP de solo lectura.

Ejecución:  python panel_web.py   y abrir  http://IP_DEL_SERVIDOR:8080
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config as C

PAGINA = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Panel de monitoreo - Chat por salas</title>
<style>
 body{font-family:Arial,Helvetica,sans-serif;margin:0;background:#f4f6f8;color:#1b2733}
 header{background:#1f3a5f;color:#fff;padding:14px 22px}
 header h1{margin:0;font-size:20px} header small{opacity:.8}
 main{padding:18px 22px;display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(420px,1fr))}
 section{background:#fff;border-radius:8px;padding:14px 16px;box-shadow:0 1px 3px rgba(0,0,0,.12)}
 h2{margin:0 0 10px;font-size:16px;color:#1f3a5f}
 table{width:100%;border-collapse:collapse;font-size:13px}
 th,td{text-align:left;padding:5px 6px;border-bottom:1px solid #e3e8ee}
 th{background:#eef2f6}
 .on{color:#13795b;font-weight:bold}.off{color:#8a94a0}
 pre{margin:0;font-size:12px;max-height:340px;overflow:auto;background:#101820;color:#d7e3ee;padding:10px;border-radius:6px;white-space:pre-wrap}
</style></head><body>
<header><h1>Chat por salas y respaldo de archivos</h1><small id="act">Cargando...</small></header>
<main>
 <section><h2>Presencia (UDP)</h2><table id="presencia"></table></section>
 <section><h2>Repositorio de archivos (FTP)</h2><table id="archivos"></table></section>
 <section style="grid-column:1/-1"><h2>Últimos eventos</h2><pre id="eventos"></pre></section>
</main>
<script>
function celdas(fila, tag){const tr=document.createElement('tr');fila.forEach(v=>{const c=document.createElement(tag||'td');
 if(v&&typeof v==='object'){c.textContent=v.t;c.className=v.c}else c.textContent=v;tr.appendChild(c)});return tr}
function tabla(id, encabezado, filas){const t=document.getElementById(id);t.replaceChildren(celdas(encabezado,'th'));
 if(!filas.length){t.appendChild(celdas(['(sin datos)']))}filas.forEach(f=>t.appendChild(celdas(f)))}
async function cargar(){
 try{const r=await fetch('/api/estado');const e=await r.json();
  document.getElementById('act').textContent='Actualizado: '+e.presencia.actualizado;
  tabla('presencia',['Usuario','Sala','Estado','IP','Recib.','Perdidos','Desord.','Dupl.'],
   e.presencia.usuarios.map(u=>[u.usuario,u.sala,{t:u.en_linea?'En línea':'Ausente',c:u.en_linea?'on':'off'},u.ip,u.recibidos,u.perdidos,u.desordenados,u.duplicados]));
  const filas=[];for(const [sala,lista] of Object.entries(e.archivos)){if(!lista.length)filas.push([sala,'(vacía)','']);
   lista.forEach(a=>filas.push([sala,a.nombre,a.bytes+' B']))}
  tabla('archivos',['Sala','Archivo','Tamaño'],filas);
  document.getElementById('eventos').textContent=e.eventos.join('\\n');
 }catch(x){document.getElementById('act').textContent='Sin conexión con el panel'}}
cargar();setInterval(cargar,2000);
</script></body></html>"""


def leer_presencia():
    try:
        with open(C.ARCHIVO_PRESENCIA, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"actualizado": "-", "usuarios": []}


def leer_eventos(n=40):
    try:
        with open(C.ARCHIVO_EVENTOS, encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f.readlines()[-n:]][::-1]
    except OSError:
        return []


def leer_archivos():
    resultado = {}
    try:
        for sala in sorted(os.listdir(C.DIR_RESPALDO)):
            carpeta = os.path.join(C.DIR_RESPALDO, sala)
            if os.path.isdir(carpeta):
                resultado[sala] = [
                    {"nombre": n, "bytes": os.path.getsize(os.path.join(carpeta, n))}
                    for n in sorted(os.listdir(carpeta)) if os.path.isfile(os.path.join(carpeta, n))
                ]
    except OSError:
        pass
    return resultado


class Manejador(BaseHTTPRequestHandler):
    def _responder(self, codigo, tipo, cuerpo):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        ruta = self.path.split("?", 1)[0]
        if ruta in ("/", "/index.html"):
            self._responder(200, "text/html; charset=utf-8", PAGINA.encode("utf-8"))
        elif ruta == "/api/estado":
            datos = {"presencia": leer_presencia(), "archivos": leer_archivos(), "eventos": leer_eventos()}
            self._responder(200, "application/json; charset=utf-8", json.dumps(datos, ensure_ascii=False).encode("utf-8"))
        else:
            self._responder(404, "text/plain; charset=utf-8", b"No encontrado")

    def log_message(self, formato, *args):
        pass  # silencia el log por petición


def main():
    servidor = ThreadingHTTPServer((C.HOST_ESCUCHA, C.PUERTO_HTTP), Manejador)
    print(f"[HTTP] Panel en http://{C.HOST_SERVIDOR}:{C.PUERTO_HTTP}  (Ctrl+C para detener)", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\n[HTTP] Panel detenido.")
    finally:
        servidor.server_close()


if __name__ == "__main__":
    main()
