# Chat por salas y respaldo de archivos

Proyecto Final Integrador · Redes · Instituto Tecnológico de Sonora · Ingeniería en Software · Diciembre 2026

**Equipo:** Akzel Pérez · Carlos López · Aaron López

Sistema cliente-servidor en consola (Python) para conversar en salas de trabajo, saber quién está presente y respaldar documentos en una carpeta por sala. Cada función usa un protocolo distinto para que un archivo pesado no frene el chat.

## Protocolos y puertos

| Protocolo | Puerto | Función |
|-----------|--------|---------|
| TCP + TLS | 5000 | Registro, login, salas, mensajes y notificaciones. Un JSON por línea. Contraseñas con PBKDF2-SHA256 y sal por usuario. |
| UDP | 5001 | Presencia (latidos cada 3 s con número de secuencia). Mide perdidos, desordenados y duplicados. Sin latidos por 10 s, el usuario pasa a ausente. |
| FTP | 2121 | Subida y descarga de archivos en `respaldo/<sala>/`. Puertos pasivos 60000-60010. Sin permiso de borrar ni renombrar. |
| HTTP (panel) | 8080 | Panel web de monitoreo: presencia, paquetes perdidos, archivos y últimos eventos. |

Los servidores TCP y FTP reportan cada evento por UDP a la bitácora central.

## Requisitos

- Python 3.10 o superior
- Dependencias: ver `requirements.txt` (si usan `pyftpdlib`: `pip install pyftpdlib`)

## Cómo ejecutarlo

1. En la PC servidor, revisar `config.py` (IP, puertos, carpeta de respaldo).
2. En la PC servidor, abrir cuatro ventanas de PowerShell dentro de la carpeta del proyecto y ejecutar, una en cada ventana:

   ```
   python codigo/servidor_udp.py
   python codigo/servidor_tcp.py
   python codigo/servidor_ftp.py
   python codigo/panel_web.py
   ```

3. En cada cliente, indicar la IP del servidor (por ejemplo `$env:CHAT_HOST="192.168.1.25"`) y ejecutar:

   ```
   python codigo/cliente.py
   ```

4. Abrir el panel de monitoreo en el navegador del servidor (puerto indicado en `config.py`).

## Comandos del cliente

| Comando | Qué hace |
|---------|----------|
| `/salas` | Lista las salas y cuántos hay en cada una |
| `/crear <sala>` | Crea una sala |
| `/unirse <sala>` | Entra a una sala |
| `/usuarios` | Miembros de la sala (TCP) |
| `/presentes` | Quién está presente ahora (UDP) |
| `/archivos` | Archivos respaldados en la sala (FTP) |
| `/subir <ruta>` | Sube un archivo a la sala y avisa a todos |
| `/bajar <nombre>` | Descarga un archivo de la sala |
| `/salirsala` | Sale de la sala actual |
| `/salir` | Cierra el programa |

Cualquier otro texto se envía como mensaje a la sala.

## Red

- Dos subredes /24: servicios `192.168.10.0/24` (servidor `.10`) y clientes `192.168.20.0/24`.
- Topología en estrella con UTP Cat6, un switch por subred y un router con ACL que solo deja pasar los puertos del proyecto.
- Diagrama lógico y físico: archivo `.pkt` de Packet Tracer en `simulacion/`.

## Monitoreo

```
netstat -ano | findstr "5000 5001 2121"
```

## Estructura del repositorio

```
proyecto-redes/
  README.md
  codigo/       servidores, clientes, módulos, config y panel
  docs/         reporte PDF, presentación, diagramas y capturas
  simulacion/   archivo .pkt de Packet Tracer
```

## Mejoras futuras

FTPS con el mismo certificado, HMAC en los latidos UDP, DHCP y VLAN.
