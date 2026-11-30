# -*- coding: utf-8 -*-
# Fan Control GUI para ThinkPad (probado en ThinkPad E590, i7-8565U)
# Interfaz grafica sobre el EC del equipo (puertos 0x66/0x62) + MSRs del CPU.
#
# Controles: AUTO / MAXIMO / nivel manual 0-7.  Restaura AUTO al cerrar.
# Failsafe: si en modo manual el CPU llega a 90 C, vuelve a AUTO.
#
# Requisitos: Windows, python (tkinter incluido), psutil (opcional, mas sensores),
# driver WinRing0-compatible (LibreHardwareMonitor.sys) junto a este archivo o
# registrado como servicio "R0LibreHardwareMonitor". Ejecutar como administrador.

import ctypes, struct, sys, os, time, subprocess, traceback
from collections import deque
from ctypes import wintypes

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(APP_DIR, "FanGUI.log")

def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + str(msg) + "\n")
    except Exception:
        pass

# ---------- instancia unica ----------
k32 = ctypes.windll.kernel32
ERROR_ALREADY_EXISTS = 183
_mutex = k32.CreateMutexW(None, False, "TPCC_FanGUI_Mutex")
if k32.GetLastError() == ERROR_ALREADY_EXISTS:
    sys.exit(0)

# ---------- driver WinRing0 ----------
def open_driver():
    return k32.CreateFileW(r"\\.\WinRing0_1_2_0", 0xC0000000, 0, None, 3, 0, None)

dev = open_driver()
if dev in (-1, ctypes.c_void_p(-1).value):
    try:
        svc = subprocess.run(["sc", "query", "R0LibreHardwareMonitor"], capture_output=True, text=True)
        if "RUNNING" not in svc.stdout:
            sysdir = os.path.join(APP_DIR, "LibreHardwareMonitor.sys")
            if not os.path.exists(sysdir):
                sysdir = r"C:\Users\danil\tpcc-fix\LibreHardwareMonitor.sys"
            subprocess.run(["sc", "create", "R0LibreHardwareMonitor", "type=", "kernel",
                            "start=", "demand", "binPath=", sysdir], capture_output=True, text=True)
            subprocess.run(["sc", "start", "R0LibreHardwareMonitor"], capture_output=True, text=True)
            time.sleep(1.5)
        dev = open_driver()
    except Exception:
        dev = -1
if dev in (-1, ctypes.c_void_p(-1).value):
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk(); r.withdraw()
        messagebox.showerror("Fan Control ThinkPad",
            "No se pudo abrir el driver WinRing0.\n\nEjecuta esta aplicacion como ADMINISTRADOR\ny verifica que LibreHardwareMonitor.sys exista.")
    except Exception:
        pass
    sys.exit(1)

def rdmsr(addr):
    buf = ctypes.create_string_buffer(8); got = wintypes.DWORD()
    ok = k32.DeviceIoControl(dev, 0x9C402084, struct.pack("<I", addr), 4, buf, 8, ctypes.byref(got), None)
    return struct.unpack("<Q", buf.raw)[0] if ok else None

# ---------- EC (cmd 0x66, data 0x62) ----------
def rpb(port):
    buf = ctypes.create_string_buffer(1); got = wintypes.DWORD()
    ok = k32.DeviceIoControl(dev, 0x9C4060CC, struct.pack("<I", port), 4, buf, 1, ctypes.byref(got), None)
    return buf.raw[0] if ok else None

def wpb(port, val):
    got = wintypes.DWORD()
    return k32.DeviceIoControl(dev, 0x9C40A0D8, struct.pack("<IB", port, val), 5, None, 0, ctypes.byref(got), None)

CMD, DAT = 0x66, 0x62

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
    return ec_write(0x2F, val)

# ---------- CPU: temps, throttle, TCC ----------
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

def per_core_msr(addr):
    out = []
    thread = kernel32.GetCurrentThread()
    ncpu = os.cpu_count() or 8
    for cpu in range(ncpu):
        old = kernel32.SetThreadAffinityMask(thread, ctypes.c_size_t(1 << cpu))
        v = rdmsr(addr)
        kernel32.SetThreadAffinityMask(thread, ctypes.c_size_t(old))
        out.append(v)
    return out

def get_package_temp():
    """Temperatura del package via IA32_PACKAGE_THERM_STATUS (0x1B1).
    Registro de alcance package: valido sin importar desde que nucleo se lea,
    y su digital readout se actualiza mientras haya algun nucleo despierto."""
    v = rdmsr(0x1B1)
    if v is None:
        return None
    return 100 - ((v >> 16) & 0x7F)

def get_core_temps():
    """Temps por nucleo. Devuelve None si la lectura no es valida:
    bit31 (Readout Valid) de IA32_THERM_STATUS indica si el DTS esta fresco;
    nucleos dormidos en C-states devuelven valores congelados."""
    temps = []
    for v in per_core_msr(0x19C):
        if v is not None and (v >> 31) & 1:
            temps.append(100 - ((v >> 16) & 0x7F))
        else:
            temps.append(None)
    return temps

def get_throttle_flags():
    flags = []
    for v in per_core_msr(0x19C):
        if v is not None:
            flags.append(v & 1)   # bit0: thermal status ACTUAL (bit1 es solo log historico)
    return flags

def get_tcc():
    v = rdmsr(0x1A2)
    if v is None:
        return None, None, None
    tjmax, off, lock = (v >> 16) & 0xFF, (v >> 24) & 0x3F, (v >> 31) & 1
    return tjmax, off, lock

def wrmsr(addr, val):
    got = wintypes.DWORD()
    return k32.DeviceIoControl(dev, 0x9C402088, struct.pack("<IQ", addr, val), 12, None, 0, ctypes.byref(got), None)

def per_core_wrmsr(addr, val):
    results = []
    thread = kernel32.GetCurrentThread()
    ncpu = os.cpu_count() or 8
    for cpu in range(ncpu):
        old = kernel32.SetThreadAffinityMask(thread, ctypes.c_size_t(1 << cpu))
        results.append(wrmsr(addr, val))
        kernel32.SetThreadAffinityMask(thread, ctypes.c_size_t(old))
    return results

def set_tcc_offset(target):
    """Escribe el offset TCC en MSR 0x1A2 en todos los procesadores logicos.
    Devuelve el offset re-leido tras escribir, o None si falla o esta bloqueado."""
    v = rdmsr(0x1A2)
    if v is None or ((v >> 31) & 1):
        return None
    nv = (v & ~(0x3F << 24)) | ((target & 0x3F) << 24)
    per_core_wrmsr(0x1A2, nv)
    v2 = rdmsr(0x1A2)
    return ((v2 >> 24) & 0x3F) if v2 is not None else None

# ---------- GUI ----------
import tkinter as tk
from tkinter import ttk, messagebox

manual = {"flag": False}
history = deque(maxlen=150)   # (temp_max, rpm)
FAILSAFE_TEMP = 90

root = tk.Tk()
root.title("Fan Control ThinkPad")
root.geometry("580x610")
root.resizable(False, False)
root.attributes("-topmost", True)

frm = tk.Frame(root, padx=14, pady=8)
frm.pack(fill="both", expand=True)

# fila superior: RPM y TEMP grandes
top = tk.Frame(frm); top.pack(fill="x")
lbl_rpm = tk.Label(top, text="--- RPM", font=("Segoe UI", 20, "bold"), fg="#0d47a1")
lbl_rpm.pack(side="left", expand=True)
lbl_temp = tk.Label(top, text="-- C", font=("Segoe UI", 20, "bold"), fg="#b71c1c")
lbl_temp.pack(side="left", expand=True)

lbl_mode = tk.Label(frm, text="Modo: AUTO (EC)", font=("Segoe UI", 11, "bold"), fg="#1a7a2e")
lbl_mode.pack(anchor="w")

# grafica historica
canvas = tk.Canvas(frm, width=540, height=120, bg="#101418", highlightthickness=1,
                   highlightbackground="#444")
canvas.pack(fill="x", pady=4)

lbl_ceiling = tk.Label(frm, text="Techo termico: --  |  Throttle: --", font=("Segoe UI", 9))
lbl_ceiling.pack(anchor="w")

# control del offset TCC: una accion por boton
tccf = tk.Frame(frm); tccf.pack(fill="x", pady=(2, 0))
tk.Label(tccf, text="Offset TCC:", font=("Segoe UI", 8)).pack(side="left")
cmb_tcc = ttk.Combobox(tccf, values=["0", "5", "10", "15", "20", "25", "30", "35"],
                       width=3, state="readonly")
cmb_tcc.pack(side="left", padx=(4, 2))
btn_tcc = tk.Button(tccf, text="Aplicar", width=8)
btn_tcc.pack(side="left", padx=(2, 2))
btn_tcc_save = tk.Button(tccf, text="Guardar en inicio", width=13)
btn_tcc_save.pack(side="left", padx=(2, 2))
tk.Label(tccf, text="(TjMax - offset = techo)", font=("Segoe UI", 7), fg="#666").pack(side="left", padx=(4, 0))

# temps por nucleo + sistema
mid = tk.Frame(frm); mid.pack(fill="x", pady=(4, 0))
cores_frame = tk.Frame(mid); cores_frame.pack(side="left", anchor="n")
tk.Label(cores_frame, text="Nucleos (temp / carga):", font=("Segoe UI", 8, "bold")).pack(anchor="w")
core_labels = []
grid = tk.Frame(cores_frame)
grid.pack()
for lp in range(os.cpu_count() or 8):
    l = tk.Label(grid, text="--", font=("Consolas", 9), width=13, anchor="w")
    l.grid(row=lp // 2, column=lp % 2, sticky="w", padx=(0, 10))
    core_labels.append(l)
sys_frame = tk.Frame(mid); sys_frame.pack(side="left", anchor="n", padx=(16, 0))
lbl_sys = tk.Label(sys_frame, text="", font=("Segoe UI", 9), justify="left")
lbl_sys.pack(anchor="w")

# controles
ctrl = tk.Frame(frm); ctrl.pack(fill="x", pady=(8, 0))
btn_auto = tk.Button(ctrl, text="AUTO", width=12, height=2, bg="#e8f5e9")
btn_max = tk.Button(ctrl, text="MAXIMO", width=12, height=2, bg="#ffebee")
btn_auto.pack(side="left", padx=(0, 6))
btn_max.pack(side="left")
lbl_lvl = tk.Label(ctrl, text="Nivel manual\n(0=min, 7=max):", justify="center", font=("Segoe UI", 8))
lbl_lvl.pack(side="left", padx=(14, 4))
cmb = ttk.Combobox(ctrl, values=[str(i) for i in range(8)], width=3, state="readonly")
cmb.current(4)
cmb.pack(side="left")
btn_apply = tk.Button(ctrl, text="Aplicar", width=8, command=lambda: None)
btn_apply.pack(side="left", padx=6)

top_chk_var = tk.BooleanVar(value=True)
tk.Checkbutton(ctrl, text="Siempre\nvisible", variable=top_chk_var, font=("Segoe UI", 8)).pack(side="right")

lbl_warn = tk.Label(frm, text="", fg="#b22222", font=("Segoe UI", 9, "bold"),
                    wraplength=540, justify="left")
lbl_warn.pack(anchor="w", pady=(6, 0))
lbl_status = tk.Label(frm, text="", fg="#666", font=("Segoe UI", 8))
lbl_status.pack(anchor="w")

def set_topmost():
    root.attributes("-topmost", bool(top_chk_var.get()))
top_chk_var.trace_add("write", lambda *a: set_topmost())

def restore_auto(why):
    set_fan(0x80)
    manual["flag"] = False
    lbl_mode.config(text="Modo: AUTO (EC)", fg="#1a7a2e")
    lbl_warn.config(text="")
    log("restaurado AUTO: " + why)

def do_auto():
    restore_auto("boton AUTO")

def do_max():
    set_fan(0x07)
    manual["flag"] = True
    lbl_mode.config(text="Modo: MANUAL - MAXIMO", fg="#b22222")
    lbl_warn.config(text="Manual: el EC solo retoma el control en temperatura critica. Pulsa AUTO o cierra para volver.")
    log("modo MAXIMO")

def do_level():
    lv = int(cmb.get())
    set_fan(lv)
    manual["flag"] = True
    lbl_mode.config(text="Modo: MANUAL - nivel %d" % lv, fg="#b22222")
    lbl_warn.config(text="Manual: el EC solo retoma el control en temperatura critica. Pulsa AUTO o cierra para volver.")
    log("nivel manual " + str(lv))

def persist_tcc(target):
    """Guarda el target para cada inicio: escribe fix_tcc_target.txt y
    alinea la tarea TPCC-FixTCC con la copia de fix_tcc.ps1 de esta carpeta."""
    try:
        with open(os.path.join(APP_DIR, "fix_tcc_target.txt"), "w") as fh:
            fh.write(str(target))
        tr = 'powershell.exe -ExecutionPolicy Bypass -WindowStyle Hidden -File "%s"' % os.path.join(APP_DIR, "fix_tcc.ps1")
        p = subprocess.run(["schtasks", "/create", "/tn", "TPCC-FixTCC", "/tr", tr,
                            "/sc", "onlogon", "/rl", "highest", "/f"],
                           capture_output=True, text=True)
        ok = p.returncode == 0
        log("TCC persistente=%d; tarea TPCC-FixTCC: %s" % (target, "ok" if ok else "FALLO " + (p.stderr or p.stdout).strip()))
        return ok
    except Exception:
        log("persist_tcc error: " + traceback.format_exc())
        return False

def do_tcc():
    try:
        target = int(cmb_tcc.get())
    except ValueError:
        return
    tj, off, lock = get_tcc()
    if lock:
        messagebox.showwarning("Fan Control ThinkPad",
            "El offset TCC esta BLOQUEADO por el firmware; no se puede cambiar.")
        return
    techo = (tj or 100) - target
    if not messagebox.askyesno("Fan Control ThinkPad",
            "Se escribira offset TCC = %d en el CPU.\n"
            "Techo termico resultante: ~%d C%s.\n\n"
            "Offsets bajos dejan el CPU calentarse mas; la tarea TPCC-FixTCC\n"
            "restaurara 15 en el proximo inicio de sesion.\n\nContinuar?"
            % (target, techo, "  (¡mucho calor!)" if target <= 5 else "")):
        return
    off2 = set_tcc_offset(target)
    if off2 is None:
        messagebox.showerror("Fan Control ThinkPad",
            "La escritura del MSR no se aplico (bloqueado o no soportado).")
        log("TCC: escritura fallida (target=%d)" % target)
    else:
        log("TCC: offset %d -> %d (techo %d C)" % (off, off2, (tj or 100) - off2))
        lbl_ceiling.config(text="Techo termico: %d C (TjMax %d, offset %d)  |  Throttling: releyendo..."
                           % ((tj or 100) - off2, tj or 100, off2))
        cmb_tcc.set(str(off2))

def do_tcc_save():
    """Solo persiste: guarda el target para cada inicio sin cambiar la sesion actual."""
    try:
        target = int(cmb_tcc.get())
    except ValueError:
        return
    tj, off, lock = get_tcc()
    if lock:
        messagebox.showwarning("Fan Control ThinkPad",
            "El offset TCC esta BLOQUEADO por el firmware; no se puede cambiar.")
        return
    techo = (tj or 100) - target
    if not messagebox.askyesno("Fan Control ThinkPad",
            "Se guardara offset TCC = %d como valor de cada inicio de sesion\n"
            "(la tarea TPCC-FixTCC lo aplicara; techo resultante: ~%d C).\n\n"
            "El valor de esta sesion no cambia; usa Aplicar para eso.\n\nContinuar?"
            % (target, techo)):
        return
    if persist_tcc(target):
        messagebox.showinfo("Fan Control ThinkPad",
            "Guardado. Se aplicara offset %d en cada inicio de sesion\n"
            "(tarea TPCC-FixTCC -> fix_tcc_target.txt)." % target)
    else:
        messagebox.showwarning("Fan Control ThinkPad",
            "NO se pudo actualizar la tarea TPCC-FixTCC\n"
            "(ejecuta la GUI como administrador).")

btn_auto.config(command=do_auto)
btn_max.config(command=do_max)
btn_apply.config(command=do_level)
btn_tcc.config(command=do_tcc)
btn_tcc_save.config(command=do_tcc_save)

def on_close():
    try:
        restore_auto("cierre de la GUI")
    except Exception:
        log("error al restaurar: " + traceback.format_exc())
    root.destroy()

root.protocol("WM_DELETE_WINDOW", on_close)

def draw_history():
    canvas.delete("all")
    w, h = 540, 120
    pad = 4
    if len(history) < 2:
        return
    temps = [t for t, _ in history]
    rpms = [r for _, r in history]
    tmin, tmax = 40, 100
    rmax = max(5500, max(rpms) + 100)
    n = len(history)
    pts_t, pts_r = [], []
    for i, (t, r) in enumerate(history):
        x = pad + (w - 2 * pad) * i / (n - 1)
        yt = h - pad - (h - 2 * pad) * (max(tmin, min(tmax, t)) - tmin) / (tmax - tmin)
        yr = h - pad - (h - 2 * pad) * r / rmax
        pts_t += [x, yt]; pts_r += [x, yr]
    if len(pts_t) >= 4:
        canvas.create_line(pts_t, fill="#ff6b6b", width=2)
        canvas.create_line(pts_r, fill="#4fc3f7", width=2)
    # rejilla de referencia
    for tc in (50, 70, 90):
        y = h - pad - (h - 2 * pad) * (tc - tmin) / (tmax - tmin)
        canvas.create_line(pad, y, w - pad, y, fill="#2a3138")
        canvas.create_text(w - pad - 2, y - 6, text="%dC" % tc, fill="#8a939b", font=("Segoe UI", 7), anchor="e")
    canvas.create_text(pad + 2, 8, text="rojo: temp C   azul: RPM", fill="#8a939b", font=("Segoe UI", 7), anchor="w")

tick_count = {"n": 0}

def tick():
    try:
        rpm = get_rpm()
        temps = get_core_temps()
        tmax = max(temps) if temps else 0
        if rpm is not None:
            lbl_rpm.config(text="%d RPM" % rpm)
        if tmax > 0:
            lbl_temp.config(text="%d C" % tmax, fg="#b71c1c" if tmax >= 80 else "#0d47a1")
        history.append((tmax, rpm if rpm is not None else 0))
        draw_history()

        # techo termico / throttle (cada 5 ticks, lee MSR una vez)
        if tick_count["n"] % 5 == 0:
            tj, off, lock = get_tcc()
            thr = get_throttle_flags()
            if tj is not None:
                thr_txt = "SI" if any(thr) else "no"
                extra = " (LOCKED)" if lock else ""
                lbl_ceiling.config(text="Techo termico: %d C (TjMax %d, offset %d%s)  |  Throttling: %s"
                                   % (tj - off, tj, off, extra, thr_txt))

        # por nucleo: temp + carga
        if HAS_PSUTIL and tick_count["n"] % 2 == 0:
            loads = psutil.cpu_percent(percpu=True)
        else:
            loads = None
        for i, l in enumerate(core_labels):
            t = temps[i] if i < len(temps) else None
            c = loads[i] if loads and i < len(loads) else None
            if t is None:
                l.config(text="--")
            else:
                l.config(text="CPU%d: %dC %s" % (i, t, ("%3d%%" % c) if c is not None else ""))

        # sistema
        if HAS_PSUTIL:
            ram = psutil.virtual_memory()
            bat = psutil.sensors_battery()
            sys_txt = "RAM: %d%% usado   |   Bateria: %s" % (
                ram.percent,
                ("%d%% %s" % (bat.percent, "(cargando)" if bat.power_plugged else "(bateria)")) if bat else "n/d")
            lbl_sys.config(text=sys_txt)

        # modo real del EC (cada 3 ticks)
        if tick_count["n"] % 3 == 0:
            m = get_fan_mode()
            if m == "AUTO" and manual["flag"]:
                manual["flag"] = False
                lbl_mode.config(text="Modo: AUTO (EC)", fg="#1a7a2e")
                lbl_warn.config(text="")
            elif m and not manual["flag"] and m != "AUTO":
                lbl_mode.config(text="Modo: %s" % m, fg="#b22222")

        # failsafe
        if manual["flag"] and tmax >= FAILSAFE_TEMP:
            restore_auto("FAILSAFE: temp %dC en manual" % tmax)
            lbl_mode.config(text="Modo: AUTO (failsafe por temperatura)")
            lbl_warn.config(text="Failsafe: CPU a %dC -> devuelto a AUTO." % tmax)

        lbl_status.config(text="Actualizado: " + time.strftime("%H:%M:%S") +
                              ("" if HAS_PSUTIL else "   (instala psutil para ver carga/RAM/bateria)"))
    except Exception:
        log("tick error: " + traceback.format_exc())
    tick_count["n"] += 1
    root.after(1000, tick)

def init():
    log("GUI iniciada (psutil=%s)" % HAS_PSUTIL)
    tj, off, lock = get_tcc()
    if off is not None:
        cmb_tcc.set(str(off))
    if lock:
        cmb_tcc.config(state="disabled")
        btn_tcc.config(state="disabled")
        btn_tcc_save.config(state="disabled")
        log("TCC bloqueado por firmware: controles deshabilitados")
    if HAS_PSUTIL:
        psutil.cpu_percent(percpu=True)  # primera lectura de referencia
    tick()

root.after(300, init)
root.mainloop()
try:
    k32.CloseHandle(dev)
except Exception:
    pass
log("GUI cerrada")
