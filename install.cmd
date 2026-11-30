@echo off
rem Ejecutar como ADMINISTRADOR. Registra dos tareas programadas:
rem   TPCC-FanGUI  : abre la GUI elevada al iniciar sesion (sin prompt de UAC)
rem   TPCC-FixTCC  : baja el offset TCC al arrancar (fix_tcc.ps1)
rem y crea el acceso directo en el Escritorio.
net session >nul 2>&1
if errorlevel 1 (
  echo Este script requiere privilegios de administrador.
  pause & exit /b 1
)
schtasks /create /tn "TPCC-FanGUI" /tr "cmd.exe /c \"%~dp0launch_fangui.cmd\" --minimized" /sc onlogon /rl highest /f
if errorlevel 1 (echo FALLO al crear la tarea de la GUI) else (echo Tarea TPCC-FanGUI creada.)
schtasks /create /tn "TPCC-FixTCC" /tr "powershell.exe -ExecutionPolicy Bypass -WindowStyle Hidden -File \"%~dp0fix_tcc.ps1\"" /sc onlogon /rl highest /f
if errorlevel 1 (echo FALLO al crear la tarea TCC) else (echo Tarea TPCC-FixTCC creada.)
powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\Control Ventilador.lnk'); $lnk.TargetPath = 'C:\Windows\System32\schtasks.exe'; $lnk.Arguments = '/run /tn TPCC-FanGUI'; $lnk.Description = 'Fan Control ThinkPad'; $lnk.Save(); 'Acceso directo creado.'"
pause
