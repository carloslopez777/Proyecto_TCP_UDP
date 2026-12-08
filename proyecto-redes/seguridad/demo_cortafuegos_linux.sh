#!/usr/bin/env bash
# Demostración "antes y después" del cortafuegos con iptables (Linux, como root).
# Con los servidores TCP, UDP y FTP ya en ejecución en esta máquina:
#   sudo bash seguridad/demo_cortafuegos_linux.sh [IP]
# Muestra que un puerto puede estar en escucha (LISTEN) y aun así ser inalcanzable
# cuando el cortafuegos descarta los paquetes.
HOST="${1:-127.0.0.1}"
AQUI="$(cd "$(dirname "$0")/.." && pwd)"
PROBAR="python3 $AQUI/codigo/probar_puerto.py"

escuchando() {
  echo "\$ lsof -nP -iTCP:5000 -iTCP:2121 -iUDP:5001   (puertos en escucha)"
  lsof -nP -iTCP:5000 -iTCP:2121 -iUDP:5001 2>/dev/null | awk 'NR==1 || /LISTEN|UDP/'
}
prueba() { echo "\$ probar_puerto $*"; $PROBAR "$@"; }

echo "=================== ANTES: sin reglas de bloqueo ==================="
escuchando
prueba tcp "$HOST" 5000
prueba udp "$HOST" 5001
prueba tcp "$HOST" 2121

echo
echo "=============== APLICAR REGLAS DE BLOQUEO (iptables) ==============="
set -x
iptables -I INPUT -p tcp --dport 5000 -j DROP
iptables -I INPUT -p udp --dport 5001 -j DROP
iptables -I INPUT -p tcp --dport 2121 -j DROP
set +x
iptables -L INPUT -n --line-numbers | head -6

echo
echo "================ DESPUÉS: con los puertos bloqueados ================"
escuchando
prueba tcp "$HOST" 5000
prueba udp "$HOST" 5001
prueba tcp "$HOST" 2121

echo
echo "================== QUITAR BLOQUEO Y VOLVER A PROBAR =================="
set -x
iptables -D INPUT -p tcp --dport 5000 -j DROP
iptables -D INPUT -p udp --dport 5001 -j DROP
iptables -D INPUT -p tcp --dport 2121 -j DROP
set +x
prueba tcp "$HOST" 5000
prueba udp "$HOST" 5001
prueba tcp "$HOST" 2121
