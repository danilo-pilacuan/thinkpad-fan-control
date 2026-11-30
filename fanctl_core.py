# -*- coding: utf-8 -*-
"""fanctl_core: nucleo de acceso al hardware para Fan Control ThinkPad.

Compartido por la GUI (FanGUI.pyw) y el CLI (fanctl_cli.py).
Actualmente implementa SOLO Windows: driver WinRing0-compatible
(LibreHardwareMonitor.sys), EC por puertos 0x66/0x62 y MSRs del CPU.
El backend Linux esta planificado en docs/PORTING-LINUX.md (sin implementar).

Requiere ejecutar como administrador. Todo escritor del EC debe restaurar
el modo AUTO (0x80) al terminar; en modo manual el EC solo retoma el
control en temperatura critica.
"""

import ctypes, struct, sys, os, time, subprocess
from ctypes import wintypes

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(APP_DIR, "fanctl.log")

def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + str(msg) + "\n")
    except Exception:
        pass

k32 = ctypes.windll.kernel32

# ---------- driver WinRing0 ----------
class DriverError(RuntimeError):
    """No se pudo abrir el driver ring0 (falta admin o el .sys)."""

IOCTL_RDMSR      = 0x9C402084
IOCTL_WRMSR      = 0x9C402088
IOCTL_READ_PORT  = 0x9C4060CC
IOCTL_WRITE_PORT = 0x9C40A0D8

dev = None

def _open_dev():
    return k32.CreateFileW(r"\\.\WinRing0_1_2_0", 0xC0000000, 0, None, 3, 0, None)

def _dev_bad(h):
    return h in (-1, ctypes.c_void_p(-1).value, None)

def ensure_driver():
    """Abre el driver; si no existe el servicio, lo crea/arranca. Lanza DriverError."""
    global dev
    if not _dev_bad(dev):
        return
    h = _open_dev()
    if _dev_bad(h):
        try:
            svc = subprocess.run(["sc", "query", "R0LibreHardwareMonitor"],
                                 capture_output=True, text=True)
            if "RUNNING" not in svc.stdout:
                sysdir = os.path.join(APP_DIR, "LibreHardwareMonitor.sys")
                if not os.path.exists(sysdir):
                    sysdir = r"C:\Users\danil\tpcc-fix\LibreHardwareMonitor.sys"
                subprocess.run(["sc", "create", "R0LibreHardwareMonitor", "type=", "kernel",
                                "start=", "demand", "binPath=", sysdir],
                               capture_output=True, text=True)
                subprocess.run(["sc", "start", "R0LibreHardwareMonitor"],
                               capture_output=True, text=True)
                time.sleep(1.5)
            h = _open_dev()
        except Exception:
            h = -1
    if _dev_bad(h):
        raise DriverError(
            "No se pudo abrir el driver WinRing0.\n"
            "Ejecuta como ADMINISTRADOR y verifica que LibreHardwareMonitor.sys exista.")
    dev = h

def close_driver():
    global dev
    if not _dev_bad(dev):
        try:
            k32.CloseHandle(dev)
        except Exception:
            pass
    dev = None

def rdmsr(addr):
    buf = ctypes.create_string_buffer(8); got = wintypes.DWORD()
    ok = k32.DeviceIoControl(dev, IOCTL_RDMSR, struct.pack("<I", addr), 4,
                             buf, 8, ctypes.byref(got), None)
    return struct.unpack("<Q", buf.raw)[0] if ok else None

def wrmsr(addr, val):
    got = wintypes.DWORD()
    return k32.DeviceIoControl(dev, IOCTL_WRMSR, struct.pack("<IQ", addr, val), 12,
                               None, 0, ctypes.byref(got), None)

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

def _affinity_loop(fn):
    out = []
    thread = kernel32.GetCurrentThread()
    ncpu = os.cpu_count() or 8
    for cpu in range(ncpu):
        old = kernel32.SetThreadAffinityMask(thread, ctypes.c_size_t(1 << cpu))
        out.append(fn())
        kernel32.SetThreadAffinityMask(thread, ctypes.c_size_t(old))
    return out

def per_core_msr(addr):
    return _affinity_loop(lambda: rdmsr(addr))

def per_core_wrmsr(addr, val):
    return _affinity_loop(lambda: wrmsr(addr, val))

# ---------- EC (cmd 0x66, data 0x62) ----------
CMD, DAT = 0x66, 0x62

def rpb(port):
    buf = ctypes.create_string_buffer(1); got = wintypes.DWORD()
    ok = k32.DeviceIoControl(dev, IOCTL_READ_PORT, struct.pack("<I", port), 4,
                             buf, 1, ctypes.byref(got), None)
    return buf.raw[0] if ok else None

def wpb(port, val):
    got = wintypes.DWORD()
    return k32.DeviceIoControl(dev, IOCTL_WRITE_PORT, struct.pack("<IB", port, val), 5,
                               None, 0, ctypes.byref(got), None)

def drain():
    for _ in range(50):
        st = rpb(CMD)
        if st is None or not (st & 1):
            return
        rpb(DAT); time.sleep(0.001)

def wait_ibf_empty():
    for _ in range(10000):
        st = rpb(CMD)
        if st is not None and not (st & 2):
            return True
    return False

def wait_obf_full():
    for _ in range(10000):
        st = rpb(CMD)
        if st is None:
            return False
        if st & 1:
            return True
    return False

def ec_read(addr):
    for _ in range(3):
        drain()
        if not wait_ibf_empty(): continue
        if not wpb(CMD, 0x80): continue
        if not wait_ibf_empty(): continue
        if not wpb(DAT, addr): continue
        if not wait_obf_full(): continue
        v = rpb(DAT)
        if v is not None:
            return v
    return None

def ec_write(addr, val):
    for _ in range(3):
        drain()
        if not wait_ibf_empty(): continue
        if not wpb(CMD, 0x81): continue
        if not wait_ibf_empty(): continue
        if not wpb(DAT, addr): continue
        if not wait_ibf_empty(): continue
        if not wpb(DAT, val): continue
        return True
    return False

# ---------- ventilador ----------
FAN_AUTO = 0x80

def get_rpm():
    hi, lo = ec_read(0x84), ec_read(0x85)
    if hi is None or lo is None:
        return None
    return (lo << 8) | hi

def get_fan_mode():
    st = ec_read(0x2F)
    if st is None:
        return None
    if st & 0x80:
        return "AUTO"
    return "MANUAL nivel %d" % (st & 0x07)

def set_fan(val):
    """val: 0x80 (AUTO del EC/BIOS) o nivel manual 0-7."""
    return ec_write(0x2F, val)

# ---------- CPU: temps, throttle, TCC ----------
def get_package_temp():
    """Temperatura del package via IA32_PACKAGE_THERM_STATUS (0x1B1):
    siempre valida mientras haya algun nucleo despierto."""
    v = rdmsr(0x1B1)
    if v is None:
        return None
    return 100 - ((v >> 16) & 0x7F)

def get_core_temps():
    """Temps por nucleo (None si el nucleo dormido devuelve lectura invalida)."""
    temps = []
    for v in per_core_msr(0x19C):
        if v is not None and (v >> 31) & 1:
            temps.append(100 - ((v >> 16) & 0x7F))
        else:
            temps.append(None)
    return temps

def get_throttle_flags():
    """Bit 0 de IA32_THERM_STATUS por nucleo: thermal status ACTUAL."""
    return [v & 1 if v is not None else None for v in per_core_msr(0x19C)]

def get_tcc():
    """(tjmax, offset, lock) desde MSR_TEMPERATURE_TARGET (0x1A2)."""
    v = rdmsr(0x1A2)
    if v is None:
        return None, None, None
    return (v >> 16) & 0xFF, (v >> 24) & 0x3F, (v >> 31) & 1

def set_tcc_offset(target):
    """Escribe el offset TCC (0-63) en todos los CPUs logicos.
    Devuelve el offset re-leido, o None si falla o esta bloqueado."""
    v = rdmsr(0x1A2)
    if v is None or ((v >> 31) & 1):
        return None
    nv = (v & ~(0x3F << 24)) | ((target & 0x3F) << 24)
    per_core_wrmsr(0x1A2, nv)
    v2 = rdmsr(0x1A2)
    return ((v2 >> 24) & 0x3F) if v2 is not None else None

# ---------- persistencia y autostart ----------
TARGET_FILE = os.path.join(APP_DIR, "fix_tcc_target.txt")
TASK_GUI = "TPCC-FanGUI"
TASK_TCC = "TPCC-FixTCC"

def get_target():
    """Target persistente del offset TCC (archivo o 15 por defecto)."""
    try:
        with open(TARGET_FILE) as f:
            return int(f.read().strip())
    except Exception:
        return 15

def persist_tcc(target):
    """Guarda el target para cada inicio y alinea la tarea TPCC-FixTCC.
    Devuelve True si la tarea quedo creada (requiere admin)."""
    try:
        with open(TARGET_FILE, "w") as fh:
            fh.write(str(target))
        tr = 'powershell.exe -ExecutionPolicy Bypass -WindowStyle Hidden -File "%s"' % os.path.join(APP_DIR, "fix_tcc.ps1")
        p = subprocess.run(["schtasks", "/create", "/tn", TASK_TCC, "/tr", tr,
                            "/sc", "onlogon", "/rl", "highest", "/f"],
                           capture_output=True, text=True)
        ok = p.returncode == 0
        log("TCC persistente=%d; tarea %s: %s" % (target, TASK_TCC,
            "ok" if ok else "FALLO " + (p.stderr or p.stdout).strip()))
        return ok
    except Exception:
        log("persist_tcc error: " + str(subprocess.SubprocessError()))
        return False

def get_autostart():
    """True si la tarea TPCC-FanGUI (inicio de sesion) existe."""
    p = subprocess.run(["schtasks", "/query", "/tn", TASK_GUI],
                       capture_output=True, text=True)
    return p.returncode == 0

def set_autostart(enabled):
    """Crea (con --minimized) o elimina la tarea TPCC-FanGUI.
    Devuelve True si se aplico (requiere admin)."""
    try:
        if enabled:
            tr = 'cmd.exe /c "%s" --minimized' % os.path.join(APP_DIR, "launch_fangui.cmd")
            p = subprocess.run(["schtasks", "/create", "/tn", TASK_GUI, "/tr", tr,
                                "/sc", "onlogon", "/rl", "highest", "/f"],
                               capture_output=True, text=True)
        else:
            p = subprocess.run(["schtasks", "/delete", "/tn", TASK_GUI, "/f"],
                               capture_output=True, text=True)
        ok = p.returncode == 0
        log("autostart=%s; tarea %s: %s" % (enabled, TASK_GUI,
            "ok" if ok else "FALLO " + (p.stderr or p.stdout).strip()))
        return ok
    except Exception:
        log("set_autostart error: " + str(subprocess.SubprocessError()))
        return False
