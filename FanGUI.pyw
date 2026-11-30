# -*- coding: utf-8 -*-
# Fan Control GUI para ThinkPad (probado en ThinkPad E590, i7-8565U)
#
# La logica de hardware vive en fanctl_core.py (compartida con el CLI).
# Caracteristicas: RPM/temp en tiempo real, grafica historica, control
# AUTO/MAXIMO/nivel 0-7, offset TCC (Aplicar / Guardar en inicio),
# minimizar al tray, opcion "iniciar con Windows", failsafe 90C -> AUTO,
# restore AUTO al cerrar.
#
# Requisitos: Windows, python (tkinter), psutil (opcional), pystray+pillow
# (opcionales, para el tray); ejecutar como administrador.

import sys, os, time, threading, traceback
from collections import deque

import fanctl_core as core

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

APP_DIR = core.APP_DIR

# ---------- instancia unica (solo GUI) ----------
k32 = core.k32
ERROR_ALREADY_EXISTS = 183
_mutex = k32.CreateMutexW(None, False, "TPCC_FanGUI_Mutex")
if k32.GetLastError() == ERROR_ALREADY_EXISTS:
    sys.exit(0)

# ---------- tkinter ----------
import tkinter as tk
from tkinter import ttk, messagebox

root = tk.Tk()
root.title("Fan Control ThinkPad")
root.geometry("580x660")
root.resizable(False, False)
root.attributes("-topmost", True)

def fatal(msg):
    root.withdraw()
    messagebox.showerror("Fan Control ThinkPad", msg)
    root.destroy()
    sys.exit(1)

try:
    core.ensure_driver()
except core.DriverError as e:
    fatal(str(e))

# ---------- widgets ----------
frm = tk.Frame(root, padx=14, pady=8)
frm.pack(fill="both", expand=True)

top = tk.Frame(frm); top.pack(fill="x")
lbl_rpm = tk.Label(top, text="--- RPM", font=("Segoe UI", 20, "bold"), fg="#0d47a1")
lbl_rpm.pack(side="left", expand=True)
lbl_temp = tk.Label(top, text="-- C", font=("Segoe UI", 20, "bold"), fg="#b71c1c")
lbl_temp.pack(side="left", expand=True)

lbl_mode = tk.Label(frm, text="Modo: AUTO (EC)", font=("Segoe UI", 11, "bold"), fg="#1a7a2e")
lbl_mode.pack(anchor="w")

canvas = tk.Canvas(frm, width=540, height=120, bg="#101418", highlightthickness=1,
                   highlightbackground="#444")
canvas.pack(fill="x", pady=4)

lbl_ceiling = tk.Label(frm, text="Techo termico: --  |  Throttle: --", font=("Segoe UI", 9))
lbl_ceiling.pack(anchor="w")

# offset TCC: una accion por boton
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

# controles del ventilador (una fila, una funcion)
ctrl = tk.Frame(frm); ctrl.pack(fill="x", pady=(8, 0))
btn_auto = tk.Button(ctrl, text="AUTO", width=12, height=2, bg="#e8f5e9")
btn_max = tk.Button(ctrl, text="MÁXIMO", width=12, height=2, bg="#ffebee")
btn_auto.pack(side="left", padx=(0, 6))
btn_max.pack(side="left")
lbl_lvl = tk.Label(ctrl, text="Nivel manual\n(0=mín, 7=máx):", justify="center", font=("Segoe UI", 9))
lbl_lvl.pack(side="left", padx=(14, 4))
cmb = ttk.Combobox(ctrl, values=[str(i) for i in range(8)], width=3, state="readonly")
cmb.current(4)
cmb.pack(side="left")
btn_apply = tk.Button(ctrl, text="Aplicar", width=8)
btn_apply.pack(side="left", padx=6)

# opciones (fila propia, casillas legibles)
optf = tk.Frame(frm); optf.pack(fill="x", pady=(8, 0))
tk.Label(optf, text="Opciones:", font=("Segoe UI", 9, "bold")).pack(side="left")
top_chk_var = tk.BooleanVar(value=True)
tk.Checkbutton(optf, text="Siempre visible", variable=top_chk_var,
               font=("Segoe UI", 10)).pack(side="right")
auto_var = tk.BooleanVar(value=core.get_autostart())
tk.Checkbutton(optf, text="Iniciar con Windows", variable=auto_var,
               font=("Segoe UI", 10)).pack(side="right", padx=(0, 16))

lbl_warn = tk.Label(frm, text="", fg="#b22222", font=("Segoe UI", 9, "bold"),
                    wraplength=540, justify="left")
lbl_warn.pack(anchor="w", pady=(6, 0))
lbl_status = tk.Label(frm, text="", fg="#666", font=("Segoe UI", 8))
lbl_status.pack(anchor="w")

# ---------- tray ----------
tray = {"icon": None}

def _tray_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (64, 64), (13, 71, 161))
    d = ImageDraw.Draw(img)
    d.ellipse((10, 10, 54, 54), fill=(13, 71, 161), outline=(255, 255, 255), width=3)
    d.ellipse((26, 26, 38, 38), fill=(255, 255, 255))
    return img

def start_tray():
    if tray["icon"]:
        return
    try:
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem("Mostrar", lambda ic, it: root.after(0, show_from_tray), default=True),
            pystray.MenuItem("Salir", lambda ic, it: root.after(0, exit_from_tray)))
        ic = pystray.Icon("fanctl", _tray_image(), "Fan Control ThinkPad", menu)
        threading.Thread(target=ic.run, daemon=True).start()
        tray["icon"] = ic
        core.log("tray activo")
    except Exception:
        core.log("tray no disponible: " + traceback.format_exc())

def hide_to_tray():
    root.withdraw()
    start_tray()
    core.log("minimizado al tray")

def show_from_tray():
    root.deiconify()
    root.lift()

def exit_from_tray():
    on_close()

def on_unmap(e):
    if e.widget is root and root.state() == "iconic":
        root.after(50, hide_to_tray)
root.bind("<Unmap>", on_unmap)

def set_topmost():
    root.attributes("-topmost", bool(top_chk_var.get()))
top_chk_var.trace_add("write", lambda *a: set_topmost())

# ---------- acciones ----------
manual = {"flag": False}
history = deque(maxlen=150)   # (temp_max, rpm)
FAILSAFE_TEMP = 90
# watchdog del offset TCC: la GUI defiende el ultimo valor aplicado/intentado;
# si el firmware o algun software lo cambia por sorpresa, lo repone en <=5 s
tcc_watch = {"target": core.get_target()}

def restore_auto(why):
    core.set_fan(core.FAN_AUTO)
    manual["flag"] = False
    lbl_mode.config(text="Modo: AUTO (EC)", fg="#1a7a2e")
    lbl_warn.config(text="")
    core.log("restaurado AUTO: " + why)

def do_auto():
    restore_auto("boton AUTO")

def do_max():
    core.set_fan(7)
    manual["flag"] = True
    lbl_mode.config(text="Modo: MANUAL - MAXIMO", fg="#b22222")
    lbl_warn.config(text="Manual: el EC solo retoma el control en temperatura critica. Pulsa AUTO o cierra para volver.")
    core.log("modo MAXIMO")

def do_level():
    lv = int(cmb.get())
    core.set_fan(lv)
    manual["flag"] = True
    lbl_mode.config(text="Modo: MANUAL - nivel %d" % lv, fg="#b22222")
    lbl_warn.config(text="Manual: el EC solo retoma el control en temperatura critica. Pulsa AUTO o cierra para volver.")
    core.log("nivel manual " + str(lv))

def do_tcc():
    try:
        target = int(cmb_tcc.get())
    except ValueError:
        return
    tj, off, lock = core.get_tcc()
    if lock:
        messagebox.showwarning("Fan Control ThinkPad",
            "El offset TCC esta BLOQUEADO por el firmware; no se puede cambiar.")
        return
    techo = (tj or 100) - target
    if not messagebox.askyesno("Fan Control ThinkPad",
            "Se escribira offset TCC = %d en el CPU.\n"
            "Techo termico resultante: ~%d C%s.\n\n"
            "Offsets bajos dejan el CPU calentarse mas.\n\nContinuar?"
            % (target, techo, "  (¡mucho calor!)" if target <= 5 else "")):
        return
    off2 = core.set_tcc_offset(target)
    if off2 is None:
        messagebox.showerror("Fan Control ThinkPad",
            "La escritura del MSR no se aplico (bloqueado o no soportado).")
        core.log("TCC: escritura fallida (target=%d)" % target)
    else:
        core.log("TCC: offset %d -> %d (techo %d C)" % (off, off2, (tj or 100) - off2))
        lbl_ceiling.config(text="Techo termico: %d C (TjMax %d, offset %d)  |  Throttling: releyendo..."
                           % ((tj or 100) - off2, tj or 100, off2))
        cmb_tcc.set(str(off2))
        tcc_watch["target"] = off2   # el watchdog defiende este valor

def do_tcc_save():
    """Solo persiste: guarda el target para cada inicio sin cambiar la sesion actual."""
    try:
        target = int(cmb_tcc.get())
    except ValueError:
        return
    tj, off, lock = core.get_tcc()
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
    if core.persist_tcc(target):
        tcc_watch["target"] = target
        messagebox.showinfo("Fan Control ThinkPad",
            "Guardado. Se aplicara offset %d en cada inicio de sesion\n"
            "(tarea TPCC-FixTCC -> fix_tcc_target.txt)." % target)
    else:
        messagebox.showwarning("Fan Control ThinkPad",
            "NO se pudo actualizar la tarea TPCC-FixTCC\n"
            "(ejecuta la GUI como administrador).")

def on_autostart_toggle(*_a):
    want = bool(auto_var.get())
    if core.set_autostart(want):
        core.log("autostart GUI -> %s" % want)
    else:
        auto_var.set(not want)   # revertir silenciosamente
        messagebox.showwarning("Fan Control ThinkPad",
            "No se pudo %s la tarea de inicio (ejecuta como administrador)."
            % ("crear" if want else "eliminar"))

btn_auto.config(command=do_auto)
btn_max.config(command=do_max)
btn_apply.config(command=do_level)
btn_tcc.config(command=do_tcc)
btn_tcc_save.config(command=do_tcc_save)
auto_var.trace_add("write", on_autostart_toggle)

def on_close():
    try:
        restore_auto("cierre de la GUI")
    except Exception:
        core.log("error al restaurar: " + traceback.format_exc())
    if tray["icon"]:
        try:
            tray["icon"].stop()
        except Exception:
            pass
    root.destroy()

root.protocol("WM_DELETE_WINDOW", on_close)

# ---------- grafica ----------
def draw_history():
    canvas.delete("all")
    w, h = 540, 120
    pad = 4
    if len(history) < 2:
        return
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

# ---------- bucle ----------
tick_count = {"n": 0}

def tick():
    try:
        rpm = core.get_rpm()
        temps = core.get_core_temps()
        tmax = max(temps) if temps else 0
        if rpm is not None:
            lbl_rpm.config(text="%d RPM" % rpm)
        if tmax > 0:
            lbl_temp.config(text="%d C" % tmax, fg="#b71c1c" if tmax >= 80 else "#0d47a1")
        history.append((tmax, rpm if rpm is not None else 0))
        draw_history()

        # techo termico / throttle + watchdog del offset (cada 5 ticks)
        if tick_count["n"] % 5 == 0:
            tj, off, lock = core.get_tcc()
            thr = core.get_throttle_flags()
            if tj is not None:
                thr_txt = "SI" if any(f for f in thr if f is not None) else "no"
                extra = " (LOCKED)" if lock else ""
                lbl_ceiling.config(text="Techo termico: %d C (TjMax %d, offset %d%s)  |  Throttling: %s"
                                   % (tj - off, tj, off, extra, thr_txt))
                if off is not None and not lock and off != tcc_watch["target"]:
                    # el offset cambio por fuera (firmware/software): reponerlo
                    off2 = core.set_tcc_offset(tcc_watch["target"])
                    if off2 == tcc_watch["target"]:
                        core.log("TCC: watchdog repuso %d (habia quedado en %d)"
                                 % (off2, off))
                        lbl_ceiling.config(text="Techo termico: %d C (TjMax %d, offset %d)  |  Throttling: %s"
                                           % (tj - off2, tj, off2, thr_txt))
                        cmb_tcc.set(str(off2))
                    else:
                        core.log("TCC: watchdog fallo al reponer %d (quedo en %d)" % (tcc_watch["target"], off))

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
            m = core.get_fan_mode()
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
        core.log("tick error: " + traceback.format_exc())
    tick_count["n"] += 1
    root.after(1000, tick)

def init():
    core.log("GUI iniciada (psutil=%s)" % HAS_PSUTIL)
    tj, off, lock = core.get_tcc()
    if off is not None:
        cmb_tcc.set(str(off))
    if lock:
        cmb_tcc.config(state="disabled")
        btn_tcc.config(state="disabled")
        btn_tcc_save.config(state="disabled")
        core.log("TCC bloqueado por firmware: controles deshabilitados")
    if HAS_PSUTIL:
        psutil.cpu_percent(percpu=True)  # primera lectura de referencia
    if "--minimized" in sys.argv:
        root.after(200, hide_to_tray)
        core.log("iniciada minimizada (autostart)")
    tick()

root.after(300, init)
root.mainloop()
try:
    core.close_driver()
except Exception:
    pass
core.log("GUI cerrada")
