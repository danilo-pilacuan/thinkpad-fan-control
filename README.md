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
- **Failsafe**: si en modo manual el CPU alcanza 90 °C, vuelve a AUTO sola
- **Siempre restaura AUTO al cerrar** la aplicación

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
- `psutil` (opcional, para carga/RAM/batería): `pip install psutil`
- Driver kernel WinRing0-compatible: usa `LibreHardwareMonitor.sys`
  (de [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor),
  MPL-2.0; ver `THIRD_PARTY_NOTICES.md`)

## Instalación

1. Clona o copia esta carpeta a tu disco, p. ej. `C:\dev\thinkpad-fan-control`.
2. Coloca `LibreHardwareMonitor.sys` junto a `FanGUI.pyw`
   (viene en el ZIP portable de LibreHardwareMonitor).
3. `pip install psutil` (opcional).
4. Ejecuta `install.cmd` **como administrador**: registra la tarea programada
   `TPCC-FanGUI` que abre la app elevada y sin prompt de UAC.
5. Abre la app con el acceso directo o: `schtasks /run /tn TPCC-FanGUI`.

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
FanGUI.pyw            aplicacion (tkinter, un solo archivo)
launch_fangui.cmd     lanzador: busca pythonw y abre la app
install.cmd           registra la tarea programada (ejecutar como admin)
LibreHardwareMonitor.sys   driver ring0 (MPL-2.0)
THIRD_PARTY_NOTICES.md     licencias de terceros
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
