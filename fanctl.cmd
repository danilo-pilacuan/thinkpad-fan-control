@echo off
rem fanctl.cmd: CLI de Fan Control ThinkPad (mismo nucleo que la GUI).
rem Uso: fanctl status | temp | fan auto|max|0-7 | tcc show|set N|save N | monitor [seg]
setlocal
set "pydir="
if defined PY ( if exist "%PY%\python.exe" set "pydir=%PY%" )
if not defined pydir for /f "delims=" %%d in ('dir /b /ad /o-n "%LOCALAPPDATA%\hermes\tools\python-*" 2^>nul') do (
  if not defined pydir if exist "%LOCALAPPDATA%\hermes\tools\%%d\python.exe" set "pydir=%LOCALAPPDATA%\hermes\tools\%%d"
)
if not defined pydir (
  set "pydir="
  for /f "delims=" %%p in ('where python 2^>nul') do ( set "pydir=%%~dpp" & goto run )
)
:run
if defined pydir (
  "%pydir%\python.exe" "%~dp0fanctl_cli.py" %*
) else (
  python "%~dp0fanctl_cli.py" %*
)
exit /b %errorlevel%
