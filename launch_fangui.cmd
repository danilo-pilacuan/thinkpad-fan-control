@echo off
rem Lanzador de Fan Control ThinkPad: busca el pythonw mas reciente de Hermes
rem y abre la GUI elevada (la tarea programada TPCC-FanGUI ya corre elevada).
setlocal
set "pydir="
if defined PY ( if exist "%PY%\pythonw.exe" set "pydir=%PY%" )
if not defined pydir for /f "delims=" %%d in ('dir /b /ad /o-n "%LOCALAPPDATA%\hermes\tools\python-*" 2^>nul') do (
  if not defined pydir if exist "%LOCALAPPDATA%\hermes\tools\%%d\pythonw.exe" set "pydir=%LOCALAPPDATA%\hermes\tools\%%d"
)
if not defined pydir for /f "delims=" %%d in ('dir /b /ad /o-n "C:\Python*" 2^>nul') do (
  if not defined pydir if exist "C:\%%d\pythonw.exe" set "pydir=C:\%%d"
)
if not defined pydir (
  echo No se encontro pythonw.exe. Define la variable PY apuntando a tu Python.
  exit /b 1
)
start "" "%pydir%\pythonw.exe" "%~dp0FanGUI.pyw" %*
exit /b 0
