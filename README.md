# Fan Control ThinkPad

GUI ligera para monitorear y controlar el ventilador de laptops Lenovo ThinkPad
en Windows, hablando directamente con el **Embedded Controller (EC)** del equipo.

> Probada en: **ThinkPad E590 (Type 20NC) + Intel Core i7-8565U**, Windows 11.
> La interfaz del EC usada (registros 0x2F control / 0x84-0x85 RPM) es la clásica
> de ThinkPads y debería funcionar en muchos otros modelos — sin garantía.

![captura](docs/screenshot.png)

## Qué hace

- **RPM del ventilador en tiempo real** (leído del EC, no estimado)
- **Temperatura del CPU por núcleo** (MSR `IA32_THERM_STATUS`, precisión DTS)
- **Carga de CPU por núcleo, uso de RAM y batería** (si `psutil` está instalado)
- **Estado térmico del firmware**: techo térmico efectivo (TjMax − offset TCC),
  candado del offset y si el CPU está haciendo *thermal throttling* ahora mismo
- **Gráfica histórica** de temperatura y RPM (últimos ~2.5 minutos)
- **Controles**:
  - `AUTO` → devuelve el control al EC/firmware
  - `MAXIMO` → ventilador al 100 %
  - `Aplicar nivel 0-7` → nivel fijo manual
- **Offset TCC** (techo térmico): `Aplicar` lo cambia en caliente,
  `Guardar en inicio` lo fija para cada arranque
- **Minimiza a la bandeja del sistema** (icono en el tray con menú Mostrar/Salir)
- **Casilla "Iniciar con Windows"**: crea/elimina la tarea que arranca la app
  minimizada al tray en cada inicio de sesión
- **CLI** (`fanctl.cmd`) para usarlo sin GUI
- **Failsafe**: si en modo manual el CPU alcanza 90 °C, vuelve a AUTO sola
- **Siempre restaura AUTO al cerrar** la aplicación (ventana o tray)

## Advertencias (léelas de verdad)

- Escribir en el EC es escribir en el firmware de tu laptop. Esta app solo toca
  el registro del ventilador, **pero úsala bajo tu propio riesgo**.
- En modo manual el EC solo retoma el control en temperatura crítica: no dejes
  el ventilador en niveles bajos con cargas pesadas.
- No ejecutes dos instancias a la vez (hay mutex que lo impide).
- Otro software que sondée el EC a la vez (LHM/HWiNFO en algunos equipos)
  puede desincronizar el protocolo; los valores pueden leer mal hasta reintentar.

## Requisitos

- Windows 10/11, cuenta de administrador (para acceso ring0 al EC y MSRs)
- Python 3 con tkinter (el instalador estándar de python.org lo incluye)
- `psutil` (opcional, carga/RAM/batería) y `pystray`+`pillow` (opcionales,
  icono de bandeja): `pip install psutil pystray pillow`
- Driver kernel WinRing0-compatible: usa `LibreHardwareMonitor.sys`
  (de [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor),
  MPL-2.0; ver `THIRD_PARTY_NOTICES.md`)

## Instalación

1. Clona o copia esta carpeta a tu disco, p. ej. `C:\dev\thinkpad-fan-control`.
2. Coloca `LibreHardwareMonitor.sys` junto a `FanGUI.pyw`
   (viene en el ZIP portable de LibreHardwareMonitor).
3. `pip install psutil pystray pillow` (opcional: carga/RAM/batería y tray).
4. Ejecuta `install.cmd` **como administrador**: registra las tareas programadas
   `TPCC-FanGUI` (abre la app minimizada al tray, elevada y sin UAC) y
   `TPCC-FixTCC` (baja el offset TCC en cada inicio).
5. La casilla **"Iniciar con Windows"** de la GUI crea/elimina esa tarea sin
   tocar scripts. Abre la app con el acceso directo o: `schtasks /run /tn TPCC-FanGUI`.

## Uso sin GUI (CLI)

`fanctl.cmd` comparte el mismo núcleo (`fanctl_core.py`) que la GUI:

```
fanctl status            RPM, modo, temperaturas, TCC y throttling
fanctl temp              solo temperaturas
fanctl auto|max|0-7      fijar el ventilador (fan 7 = maximo)
fanctl tcc show          techo termico y offset
fanctl tcc set 15        aplicar offset en caliente (solo esta sesion)
fanctl tcc save 15       fijar el offset de cada inicio
fanctl monitor 5         imprimir estado cada 5 s (Ctrl+C para salir)
```

En modo manual el CLI no vigila la temperatura (no hay failsafe en consola):
deja `fan auto` si no vas a estar pendiente.

## Cómo funciona (resumen técnico)

- **EC**: protocolo ACPI estándar en puertos 0x66 (comandos) / 0x62 (datos).
  `RD_EC (0x80)` y `WR_EC (0x81)` con polling de IBF/OBF.
  - `0x2F` = modo del ventilador: `0x80` AUTO, `0x00-0x07` niveles manuales
  - `0x84/0x85` = RPM (byte bajo y alto)
- **Acceso ring0** vía el driver de LibreHardwareMonitor (fork de WinRing0),
  con los IOCTL de OpenLibSys (`READ_MSR 0x9C402084`, port I/O `0x9C4060CC`/`0x9C40A0D8`).
- **MSRs**: `IA32_THERM_STATUS (0x19C)` por núcleo (con afinidad de hilo),
  `MSR_TEMPERATURE_TARGET (0x1A2)` para TjMax/offset TCC.

## El fix del techo térmico (offset TCC)

Al flashear la BIOS, Lenovo restauró `TccActivationOffset = 35`, que dejaba el
techo térmico del CPU en **65 °C** (TjMax 100 − 35) y el equipo perdía ~30 % de
rendimiento sostenido. `fix_tcc.ps1` lo baja a **15** (techo 85 °C) en cada inicio
de sesión; solo escribe si el offset es mayor y el registro no está bloqueado.
`install.cmd` registra esa tarea (`TPCC-FixTCC`) automáticamente.

Puedes ajustar el objetivo: `powershell -File fix_tcc.ps1 -Target 15`

## Estructura

```
fanctl_core.py        nucleo compartido: driver, EC, MSRs, TCC, persistencia
FanGUI.pyw            GUI (tkinter + tray), usa fanctl_core
fanctl_cli.py         CLI (consola), usa fanctl_core
fanctl.cmd            lanzador del CLI
launch_fangui.cmd     lanzador de la GUI (acepta --minimized)
install.cmd           registra las tareas programadas (ejecutar como admin)
fix_tcc.ps1           fix del offset TCC (leido por la tarea TPCC-FixTCC)
LibreHardwareMonitor.sys   driver ring0 (MPL-2.0)
THIRD_PARTY_NOTICES.md     licencias de terceros
docs/PORTING-LINUX.md      plan de portabilidad a Linux (sin implementar)
```

## Solución de problemas

- **"No se pudo abrir el driver WinRing0"**: ejecuta como administrador y
  verifica que el servicio `R0LibreHardwareMonitor` apunte a un `.sys` válido
  (`sc query R0LibreHardwareMonitor`).
- **RPM se lee 0 o basura**: otra app está sondando el EC a la vez; ciérrala y
  reintentar (la app reintenta sola cada segundo).
- **No aparece la carga/RAM/batería**: `pip install psutil`.

## Licencia

MIT para el código de este repo. El driver incluido es de LibreHardwareMonitor (MPL-2.0).
