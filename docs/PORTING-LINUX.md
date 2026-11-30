# Plan de portabilidad multiplataforma (Windows + Linux)

> Estado: PLAN — sin implementar. Fecha: 2026-11-29.
> Objetivo: cuando se instale Linux en esta ThinkPad E590 (o en otra máquina),
> portar la herramienta reutilizando la GUI y la lógica, cambiando solo la capa
> de acceso al hardware. Windows queda funcionando exactamente igual.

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

```
fanctl/
  __init__.py
  core.py          interfaz unica: get_rpm, set_fan, get_fan_mode, get_package_temp,
                   get_core_temps, get_loads, get_tcc, set_tcc_offset, persist_target
                   (sin ctypes, sin saber el OS; selecciona backend con sys.platform)
  backend_win.py   codigo actual: driver WinRing0 (CreateFileW + IOCTLs), EC por
                   puertos 0x66/0x62, MSRs con SetThreadAffinityMask
  backend_linux.py NUEVO (ver tabla 3)
  gui.py           tkinter: los failsafes, grafica, mutex de instancia unica y
                   modos AUTO/MAXIMO/nivel no cambian; solo import de core
  persist/         Windows: tarea programada (schtasks)
                   Linux:   unidad systemd oneshot (fix-tcc.service)
fanctl.py          punto de entrada (la extension .pyw es convencion solo-Windows)
```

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

1. **Fase 0 (sin riesgo):** reestructurar el repo en el paquete `fanctl/`
   moviendo el codigo Windows a `backend_win.py` sin cambiar nada funcional;
   la GUI de Windows sigue idéntica. Commit + verificacion en Windows.
2. **Fase 1:** `backend_linux.py` + pruebas desde un **USB vivo** con Linux
   (no instalar nada todavia): verificar coretemp, thinkpad_acpi (`fan_control=1`),
   lectura del MSR 0x1A2 y del estado del fan del E590. Documentar que se encontro.
3. **Fase 2:** capa de persistencia systemd + udev/pkexec + empaquetado
   (entry point de pip o paquete deb/rpm).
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
