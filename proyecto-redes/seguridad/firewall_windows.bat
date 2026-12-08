@echo off
rem ============================================================================
rem  Reglas de cortafuegos de Windows para el servidor del chat (ejecutar como
rem  ADMINISTRADOR en la PC servidor).
rem
rem  Uso:  firewall_windows.bat abrir        permite los puertos del proyecto
rem        firewall_windows.bat bloquear     bloquea el puerto TCP 5000 (prueba)
rem        firewall_windows.bat desbloquear  quita el bloqueo de la prueba
rem        firewall_windows.bat estado       muestra las reglas del proyecto
rem        firewall_windows.bat quitar       elimina todas las reglas del proyecto
rem
rem  Nota: en el cortafuegos de Windows una regla de BLOQUEO tiene prioridad
rem  sobre una de PERMISO, por eso "bloquear" funciona aunque "abrir" siga activa.
rem ============================================================================
setlocal
set ACCION=%1
if "%ACCION%"=="" goto uso

if /I "%ACCION%"=="abrir" goto abrir
if /I "%ACCION%"=="bloquear" goto bloquear
if /I "%ACCION%"=="desbloquear" goto desbloquear
if /I "%ACCION%"=="estado" goto estado
if /I "%ACCION%"=="quitar" goto quitar
goto uso

:abrir
call :borrar
netsh advfirewall firewall add rule name="Chat-TCP-5000" dir=in action=allow protocol=TCP localport=5000 profile=any
netsh advfirewall firewall add rule name="Chat-UDP-5001" dir=in action=allow protocol=UDP localport=5001 profile=any
netsh advfirewall firewall add rule name="Chat-FTP-2121" dir=in action=allow protocol=TCP localport=2121 profile=any
netsh advfirewall firewall add rule name="Chat-FTP-Pasivo" dir=in action=allow protocol=TCP localport=60000-60010 profile=any
netsh advfirewall firewall add rule name="Chat-Panel-8080" dir=in action=allow protocol=TCP localport=8080 profile=any
echo.
echo Reglas de PERMISO creadas. Verifique con:  firewall_windows.bat estado
goto fin

:bloquear
netsh advfirewall firewall delete rule name="Chat-BLOQUEO-TCP-5000" >nul 2>&1
netsh advfirewall firewall add rule name="Chat-BLOQUEO-TCP-5000" dir=in action=block protocol=TCP localport=5000 profile=any
echo.
echo Puerto TCP 5000 BLOQUEADO. Pruebe desde un cliente:  python probar_puerto.py tcp IP_SERVIDOR 5000
goto fin

:desbloquear
netsh advfirewall firewall delete rule name="Chat-BLOQUEO-TCP-5000"
echo.
echo Bloqueo retirado. Vuelva a probar el puerto 5000 desde el cliente.
goto fin

:estado
netsh advfirewall firewall show rule name=all dir=in | findstr /C:"Chat-" /C:"Action" /C:"LocalPort" /C:"Protocol"
goto fin

:quitar
call :borrar
netsh advfirewall firewall delete rule name="Chat-BLOQUEO-TCP-5000" >nul 2>&1
echo Reglas del proyecto eliminadas.
goto fin

:borrar
for %%R in (Chat-TCP-5000 Chat-UDP-5001 Chat-FTP-2121 Chat-FTP-Pasivo Chat-Panel-8080) do netsh advfirewall firewall delete rule name="%%R" >nul 2>&1
exit /b 0

:uso
echo Uso: %~nx0 abrir ^| bloquear ^| desbloquear ^| estado ^| quitar
:fin
endlocal
