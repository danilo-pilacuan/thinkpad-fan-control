# Plan de portabilidad multiplataforma (Windows + Linux)

> Estado: PLAN — el backend Linux no esta implementado. Actualizado: 2026-11-29
> (tras el refactor núcleo/GUI/CLI, tray, autostart y watchdog del offset TCC).
> Objetivo: cuando se instale Linux en esta ThinkPad E590 (o en otra máquina),
> portar la herramienta reutilizando la GUI y la lógica, cambiando solo la capa
> de acceso al hardware. Windows queda funcionando exactamente igual.

## 0. Estado actual del repo (punto de partida del port)

Ya existe y funciona en Windows:

- `fanctl_core.py`: TODO el acceso al hardware + persistencia + gestion de tareas
  en un solo modulo. Es el unico archivo que habra que sustituir/ramificar por OS.
- `FanGUI.pyw` (tkinter): grafica, failsafe 90 C, restore AUTO al cerrar,
  watchdog del offset TCC (repone el valor aplicado si algo lo cambia por fuera),
  minimizar al tray (pystray), casilla "Iniciar con Windows".
- `fanctl_cli.py` + `fanctl.cmd`: consola con status/temp/fan/tcc/monitor.
- Tareas programadas: `TPCC-FanGUI` (GUI minimizada al logon) y `TPCC-FixTCC`
  (baja el offset TCC al logon, leyendo `fix_tcc_target.txt`).
- Hallazgo de produccion: el offset TCC puede volver a 35 SIN reiniciar ni
  suspender (causa no identificada, firmware o software de Lenovo). En Windows lo
  cubre el watchdog de la GUI; en Linux el equivalente sera un systemd timer
  (seccion 5).

Lo que hay que desarrollar para Linux (resumen):

1. `backend_linux.py` implementando la misma interfaz que `fanctl_core` expone
   (seccion 3) y un selector por `sys.platform` en el core.
2. Tray: pystray funciona en Linux pero requiere `gir1.2-appindicator3` (o
   Ayatana); degradar a sin-tray si no esta (ya lo hace).
3. Autostart: unidad systemd de usuario o `.desktop` en `~/.config/autostart`
   equivalente a la tarea `TPCC-FanGUI --minimized`.
4. Watchdog/persistencia TCC: systemd oneshot + timer (seccion 5), que ademas
   cubre el "reseteo sin boot" observado en Windows.
5. GUI/CLI: sin cambios logicos (tkinter y argparse son multiplataforma).

## 1. Conocimiento del hardware ya validado (reutilizable)

- EC (Embedded Controller): protocolo ACPI en puertos 0x66 (cmd) / 0x62 (data),
  comandos RD_EC 0x80 / WR_EC 0x81. Registros:
  - `0x2F` = modo del ventilador (0x80 AUTO, 0x00-0x07 niveles manuales)
  - `0x84/0x85` = RPM (lo/hi), rpm = (hi<<8)|lo
- CPU (i7-8565U, Whiskey Lake):
  - `MSR 0x19C` IA32_THERM_STATUS: DTS en bits 22:16, validez bit 31,
    throttling actual bit 0 (bit 1 es solo log histórico)
  - `MSR 0x1B1` IA32_PACKAGE_THERM_STATUS: temp del package (siempre válida)
  - `MSR 0x1A2` MSR_TEMPERATURE_TARGET: TjMax bits 23:16, offset TCC bits 29:24,
    lock bit 31. La BIOS impone offset 35 en cada boot (techo 65 C) -> fix a 15
  - IMPORTANTE: escribir el offset requiere afinidad de hilo por núcleo (el MSR
    es de alcance core); el valor es idempotente entre hermanos HT
- Failsafes sagrados: modo manual -> AUTO si temp >= 90 C; restaurar AUTO (0x80)
  al cerrar; nunca dos procesos escribiendo el EC a la vez.

## 2. Arquitectura objetivo

Estado actual (Windows) y la rama Linux a agregar:

```
fanctl_core.py       HOY: interfaz completa hardcodeada a Windows
  -> dividir en:
     fanctl/core.py        interfaz unica: get_rpm, set_fan, get_fan_mode,
                           get_package_temp, get_core_temps, get_tcc,
                           set_tcc_offset, get_target, persist_tcc,
                           get_autostart, set_autostart (selecciona backend
                           con sys.platform; firma identica)
     fanctl/backend_win.py codigo actual (driver WinRing0, EC por puertos,
                           MSRs con SetThreadAffinityMask, schtasks)
     fanctl/backend_linux.py NUEVO (ver tabla 3)
FanGUI.pyw           tkinter: los failsafes, grafica, watchdog, mutex y
                     modos AUTO/MAXIMO/nivel no cambian; solo import de core
fanctl_cli.py        argparse: sin cambios logicos, mismo core
```

La división mínima viable NO exige paquete instalable: alcanza con que
`fanctl_core.py` elija backend al importar y que GUI/CLI sigan importándolo
igual (zero cambios en los frontends).

## 3. Backend Linux (el desarrollo nuevo principal)

Todo son lecturas/escrituras de archivos del kernel; no hace falta ningun driver
de terceros ni ring0, y Secure Boot no estorba:

| Funcion | Implementacion Linux |
|---|---|
| Temps package / por nucleo | `/sys/class/hwmon/hwmon*/temp*_input` (modulo `coretemp`); milligrados -> C; sin bit de validez (siempre fresco) |
| Carga / RAM / bateria | psutil (multiplataforma, sin cambios) |
| RPM | `/sys/class/hwmon/hwmon*/fan1_input` de thinkpad_acpi |
| Modo del fan (0-7/auto) | `echo level N > /proc/acpi/ibm/fan`; `level auto` = AUTO; `level disengaged` = maximo |
| Leer TCC (0x1A2) | `os.pread` en `/dev/cpu/0/msr` (modulo `msr`) |
| Escribir TCC | abrir `/dev/cpu/N/msr` de cada CPU logico y `os.pwrite` el nuevo valor (equivalente a la afinidad de hilo) |
| Fallback fan (si thinkpad_acpi no soporta el E590) | EC via `/sys/kernel/debug/ec/ec0/io` con `modprobe ec_sys write_support=1`: mismos registros 0x2F/0x84/0x85 del protocolo ya dominado |

Nota E-series: en algunos ThinkPad E, thinkpad_acpi reporta el fan como
"unsupported". Probar primero `thinkpad_acpi` (`cat /proc/acpi/ibm/fan`) y, si
falla, usar el fallback ec_sys. nbfc-linux tiene configuraciones para ThinkPads
y sirve como referencia/plan B.

## 4. Privilegios por plataforma

- Windows (actual): admin via tarea programada + acceso ring0 al driver.
- Linux:
  - Opcion A (recomendada): regla udev narrowing, p. ej.
    `/etc/udev/rules.d/60-fanctl.rules` dando permiso de grupo a
    `/dev/cpu/*/msr` y (si hace falta) el nodo del EC; usuario en ese grupo.
  - Opcion B: GUI lanzada con `pkexec` / sudo.
  - `/proc/acpi/ibm/fan` requiere `thinkpad_acpi fan_control=1`
    (`/etc/modprobe.d/fanctl.conf`: `options thinkpad_acpi fan_control=1`).

## 5. Persistencia del offset TCC ("Guardar en inicio")

- Windows: `fix_tcc_target.txt` + tarea `TPCC-FixTCC` (ya implementado).
- Linux: mismo archivo de config en `~/.config/fanctl/fix_tcc_target.txt` y una
  unidad systemd oneshot en cada boot:

```ini
# /etc/systemd/system/fix-tcc.service
[Unit]
Description=Lower TCC activation offset (BIOS restores 35 at every boot)
[Service]
Type=oneshot
ExecStart=/usr/local/bin/fanctl-fixtcc   # o python -m fanctl.fixtcc
[Install]
WantedBy=multi-user.target
```

El script equivalente de fix_tcc.ps1 son ~20 lineas de Python (abrir
`/dev/cpu/N/msr`, leer 0x1A2, si offset>target y lock=0, escribir).

**Watchdog (lección de Windows):** se observo que el offset puede volver a 35
sin reinicio ni suspension (causa desconocida). Por eso, ademas del oneshot en
boot, agregar un timer que re-verifique periodicamente:

```ini
# /etc/systemd/system/fix-tcc.timer
[Unit]
Description=Re-check TCC offset periodically
[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
[Install]
WantedBy=timers.target
```

(El script es idempotente: si el offset ya es <= target y no bloqueado, no
escribe nada; el costo es una lectura de MSR cada 5 min.)

## 6. Detalles menores de portabilidad

- Fuentes GUI: usar fallback generico (no hardcodear "Segoe UI")
- Rutas de config: `%APPDATA%\fanctl` vs `~/.config/fanctl`
- Mutex de instancia unica: CreateMutexW solo en Windows; en Linux,
  flock sobre un archivo en /run o XDG_RUNTIME_DIR
- Log: misma interfaz, ruta por OS

## 7. Fuera de alcance

- macOS: no es viable (Apple Silicon no expone MSR/EC; en Intel habria que
  firmar un kext). La herramienta sera Windows + Linux.

## 8. Plan de implementacion por fases

1. **Fase 0 (HECHA, 2026-11-29):** separacion núcleo/frontends: `fanctl_core.py`
   contiene todo el acceso al hardware y GUI+CLI solo lo consumen. Queda el
   refinamiento opcional de dividirlo en `core.py`+`backend_win.py` dentro de un
   paquete; no es bloqueante para empezar la Fase 1.
2. **Fase 1:** `backend_linux.py` implementando la interfaz de `fanctl_core`
   (seccion 3) + pruebas desde un **USB vivo** con Linux (no instalar nada
   todavia): verificar coretemp, thinkpad_acpi (`fan_control=1`), lectura del
   MSR 0x1A2 y del estado del fan del E590. Documentar que se encontro.
3. **Fase 2:** persistencia systemd (oneshot + timer), autostart (`.desktop` o
   unidad de usuario), regla udev/pkexec y empaquetado (pip entry point o deb/rpm).
4. **Fase 3:** failsafe de arranque: si el backend no consigue permisos, la GUI
   abre en modo solo-lectura (temps/RPM) en vez de fallar.

## 9. Criterio de aceptacion (cuando se implemente)

- [ ] En Windows: nada cambia (bench de regresion: RPM/temp/TCC/fan idénticos)
- [ ] En Linux (USB vivo primero): leer temps package y por nucleo que coincidan
      con `sensors`; leer RPM que coincida con `cat /proc/acpi/ibm/fan`
- [ ] level 0-7/auto via la GUI coinciden con `echo level N`
- [ ] offset TCC: lectura coincide con `rdmsr 0x1A2`; escritura aplicada a los
      8 CPUs y re-verificada; servicio systemd restaura el target en cada boot
- [ ] Failsafe 90 C -> AUTO y restore al cerrar funcionan en ambos OS
- [ ] Sin dos writers del EC/fan a la vez (detectar thinkfan/nbfc corriendo)
- [ ] Tray visible con Mostrar/Salir (AppIndicator); degradacion sin librerias
- [ ] Autostart minimizado al tray equivale a TPCC-FanGUI --minimized
- [ ] Watchdog TCC: timer re-impone el target si algo lo cambia (equivalente
      al watchdog de la GUI); CLI status/fan/tcc operan igual que en Windows
