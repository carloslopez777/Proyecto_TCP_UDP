@echo off
rem ============================================================================
rem  Monitoreo de conexiones y puertos del proyecto en Windows.
rem  Ejecutar en la PC servidor mientras los servidores estan en marcha.
rem  Para la evidencia: tome captura de la salida completa.
rem ============================================================================
echo.
echo === Fecha y hora ===
echo %DATE% %TIME%
echo.
echo === Puertos en escucha del proyecto (5000 TCP, 5001 UDP, 2121 FTP, 8080 panel) ===
netstat -ano | findstr /C:"Proto" /C:":5000 " /C:":5001 " /C:":2121 " /C:":8080 "
echo.
echo === Conexiones TCP establecidas con el chat (clientes conectados) ===
netstat -ano -p TCP | findstr "ESTABLISHED" | findstr /C:":5000 " /C:":2121 " /C:":8080 "
echo.
echo === Procesos Python (PID que aparece en la ultima columna de netstat) ===
tasklist /FI "IMAGENAME eq python.exe"
echo.
echo === Resumen de estado del cortafuegos ===
netsh advfirewall show allprofiles state
