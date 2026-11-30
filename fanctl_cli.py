#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fanctl_cli: consola para Fan Control ThinkPad (mismo nucleo que la GUI).

Requiere Windows y permisos de administrador (acceso ring0 al EC/MSRs).
Ejecutar desde la carpeta del proyecto o con fanctl.cmd.

Comandos:
  status               RPM, modo, temperaturas, TCC y throttling
  temp                 solo temperaturas (package + por nucleo)
  fan auto|max|0-7     fijar el ventilador (auto devuelve el control al EC)
  tcc show             techo termico, offset y estado de bloqueo
  tcc set N            aplicar offset N en caliente (sesion actual)
  tcc save N           fijar N como valor de cada inicio (tarea TPCC-FixTCC)
  monitor [SEG]        imprime RPM/temp cada SEG segundos (Ctrl+C para salir)

ADVERTENCIA: en modo manual el EC solo retoma el control en temperatura
critica y nadie vigila por ti (usa 'monitor' si dejas el fan manual).
Evita usar 'fan'/'tcc set' mientras la GUI este corriendo.
"""

import argparse, sys, time

import fanctl_core as core


def _temps_line():
    pt = core.get_package_temp()
    ct = core.get_core_temps()
    if pt is None and not any(t is not None for t in ct):
        return "temperatura: n/d"
    cores = " ".join(("--" if t is None else "%d" % t) for t in ct)
    return "package: %s C | nucleos: %s" % (
        "--" if pt is None else pt, cores)


def cmd_status(_a):
    core.ensure_driver()
    rpm, mode = core.get_rpm(), core.get_fan_mode()
    tj, off, lock = core.get_tcc()
    thr = any(f for f in core.get_throttle_flags() if f is not None)
    print("Ventilador : %s RPM" % (rpm if rpm is not None else "n/d"))
    print("Modo       : %s" % (mode or "n/d"))
    print(_temps_line())
    if tj is not None and off is not None:
        print("TCC        : TjMax %d C, offset %d%s -> techo %d C"
              % (tj, off, " (BLOQUEADO)" if lock else "", tj - off))
    print("Throttling : %s" % ("SI" if thr else "no"))
    tgt = core.get_target()
    print("Persistente: offset %d en cada inicio (TPCC-FixTCC)" % tgt)


def cmd_temp(_a):
    core.ensure_driver()
    print(_temps_line())


def cmd_fan(a):
    core.ensure_driver()
    if a.value == "auto":
        val, desc = core.FAN_AUTO, "AUTO (control del EC/BIOS)"
    elif a.value == "max":
        val, desc = 7, "MANUAL nivel 7 (maximo)"
    else:
        try:
            val = int(a.value)
            if not 0 <= val <= 7:
                print("ERROR: nivel fuera de rango (0-7).")
                return 1
        except ValueError:
            print("ERROR: valor invalido: %s (usa auto|max|0-7)" % a.value)
            return 1
        desc = "MANUAL nivel %d" % val
    if not core.set_fan(val):
        print("ERROR: no se pudo escribir el EC (reintenta).")
        return 1
    time.sleep(0.3)
    print("Ventilador -> %s" % desc)
    if val != core.FAN_AUTO:
        print("AVISO: modo manual, el EC solo retoma el control en temp critica.")
        print("       'fan auto' lo devuelve al control automatico.")
    return 0


def cmd_tcc(a):
    core.ensure_driver()
    tj, off, lock = core.get_tcc()
    if tj is None or off is None:
        print("ERROR: no se pudo leer MSR 0x1A2."); return 1
    if a.tcc_cmd == "show":
        print("TjMax %d C | offset %d%s | techo %d C | persistente: %d"
              % (tj, off, " (BLOQUEADO)" if lock else "", tj - off, core.get_target()))
        return 0
    if lock:
        print("ERROR: el offset esta BLOQUEADO por el firmware."); return 1
    if a.tcc_cmd == "set":
        off2 = core.set_tcc_offset(a.value)
        if off2 is None:
            print("ERROR: la escritura no se aplico."); return 1
        print("Offset %d -> %d (techo %d C). Solo esta sesion."
              % (off, off2, (tj or 100) - off2))
        return 0
    # save
    if core.persist_tcc(a.value):
        print("Guardado: offset %d se aplicara en cada inicio (TPCC-FixTCC)." % a.value)
        return 0
    print("ERROR: no se pudo actualizar la tarea (ejecuta como admin).")
    return 1


def cmd_monitor(a):
    core.ensure_driver()
    seg = max(1, a.interval)
    print("Monitor cada %d s (Ctrl+C para salir)" % seg)
    try:
        while True:
            rpm = core.get_rpm()
            mode = core.get_fan_mode()
            pt = core.get_package_temp()
            thr = any(f for f in core.get_throttle_flags() if f is not None)
            print("%s  %5s RPM  %3s C  %-16s throttling: %s" % (
                time.strftime("%H:%M:%S"),
                rpm if rpm is not None else "n/d",
                pt if pt is not None else "n/d",
                mode or "n/d", "SI" if thr else "no"))
            time.sleep(seg)
    except KeyboardInterrupt:
        print("\nfin del monitor")


def main():
    p = argparse.ArgumentParser(
        prog="fanctl", description="Control de ventilador y termico ThinkPad (CLI).")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="estado completo")
    sub.add_parser("temp", help="solo temperaturas")

    pf = sub.add_parser("fan", help="auto | max | 0-7")
    pf.add_argument("value")

    pt = sub.add_parser("tcc", help="show | set N | save N")
    pt.add_argument("tcc_cmd", choices=["show", "set", "save"])
    pt.add_argument("value", nargs="?", type=int)

    pm = sub.add_parser("monitor", help="imprime estado en bucle")
    pm.add_argument("interval", nargs="?", type=int, default=5)

    a = p.parse_args()
    try:
        rc = {"status": cmd_status, "temp": cmd_temp, "fan": cmd_fan,
              "tcc": cmd_tcc, "monitor": cmd_monitor}[a.cmd](a)
    except core.DriverError as e:
        print("ERROR: %s" % e)
        rc = 1
    sys.exit(rc or 0)


if __name__ == "__main__":
    main()
