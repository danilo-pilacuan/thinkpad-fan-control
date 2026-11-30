@echo off
rem Ejecutar como ADMINISTRADOR. Registra la tarea programada que abre la GUI
rem elevada (sin prompt de UAC) y crea el acceso directo en el Escritorio.
net session >nul 2>&1
if errorlevel 1 (
  echo Este script requiere privilegios de administrador.
  pause & exit /b 1
)
schtasks /create /tn "TPCC-FanGUI" /tr "cmd.exe /c \"%~dp0launch_fangui.cmd\"" /sc onlogon /rl highest /f
if errorlevel 1 (echo FALLO al crear la tarea) else (echo Tarea TPCC-FanGUI creada.)
powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\Control Ventilador.lnk'); $lnk.TargetPath = 'C:\Windows\System32\schtasks.exe'; $lnk.Arguments = '/run /tn TPCC-FanGUI'; $lnk.Description = 'Fan Control ThinkPad'; $lnk.Save(); 'Acceso directo creado.'"
pause
