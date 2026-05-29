# main_kiosk.py — Shift Kiosk Client Application
# Language: English / German | Version: 2.0.0
# Phase 1: Fullscreen startup block
# Phase 2: Floating widget after ON SHIFT

import configparser
import ctypes
import ctypes.wintypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import messagebox, simpledialog

try:
    import requests
except ImportError:
    subprocess.call([sys.executable, "-m", "pip", "install", "requests", "--quiet"])
    import requests

# ---------------------------------------------------------------------------
# Paths / Pfade
# ---------------------------------------------------------------------------
BASE_DIR    = Path("C:/ShiftKiosk/kiosk")
CONFIG_FILE = BASE_DIR / "config.ini"
QUEUE_FILE  = BASE_DIR / "pending_queue.json"
LOG_FILE    = BASE_DIR / "kiosk.log"
BASE_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Logging / Protokollierung
# ---------------------------------------------------------------------------
def log(msg: str):
    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{ts} {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Config / Konfiguration
# ---------------------------------------------------------------------------
cfg = configparser.ConfigParser()
cfg.read(CONFIG_FILE, encoding="utf-8")

COMPANY_NAME  = cfg.get("Company",  "name",                     fallback="Infosys - E.ON")
SERVER_URL    = cfg.get("Server",   "url",                      fallback="http://localhost:8000")
API_KEY       = cfg.get("Server",   "api_key",                  fallback="")

USERNAME = os.getlogin()
HOSTNAME = socket.gethostname()

# ---------------------------------------------------------------------------
# Colors / Farben
# ---------------------------------------------------------------------------
BG_COLOR      = "#0D1117"
BTN_ON        = "#00C851"
BTN_SICK      = "#FFD600"
BTN_OFF       = "#2196F3"
BTN_EMERG     = "#FF1744"
TEXT_COLOR    = "#FFFFFF"
SUBTEXT_COLOR = "#8B949E"

# ---------------------------------------------------------------------------
# Offline Queue / Offline-Warteschlange
# ---------------------------------------------------------------------------
_queue_lock = threading.Lock()

def queue_load() -> list:
    try:
        if QUEUE_FILE.exists():
            with open(QUEUE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []

def queue_save(items: list):
    try:
        with open(QUEUE_FILE, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"Queue save error: {e}")

def queue_add(payload: dict):
    with _queue_lock:
        items = queue_load()
        items.append(payload)
        queue_save(items)
    log(f"Queued offline / Offline gespeichert: {payload['status']}")

def queue_flush():
    with _queue_lock:
        items = queue_load()
        if not items:
            return
        remaining = []
        for p in items:
            ok, _ = http_post(p)
            if ok:
                log(f"Queue flushed: {p['status']} @ {p['timestamp']}")
            else:
                remaining.append(p)
        queue_save(remaining)

# ---------------------------------------------------------------------------
# HTTP / Netzwerk
# ---------------------------------------------------------------------------
def http_post(payload: dict) -> tuple:
    try:
        r = requests.post(
            f"{SERVER_URL}/api/status",
            json=payload,
            headers={"X-API-Key": API_KEY},
            timeout=5,
            verify=False
        )
        if r.status_code == 200:
            log(f"Sent / Gesendet: {payload['status']}")
            return True, ""
        return False, str(r.status_code)
    except Exception as e:
        log(f"Network error: {e}")
        return False, str(e)

def http_health() -> bool:
    try:
        r = requests.get(f"{SERVER_URL}/health", timeout=3, verify=False)
        return r.status_code == 200
    except Exception:
        return False

def send_status(status: str, note: str = "") -> bool:
    payload = {
        "agent_username": USERNAME,
        "agent_hostname":  HOSTNAME,
        "status":          status,
        "note":            note,
        "timestamp":       datetime.now().isoformat(),
        "client_version":  "2.0.0"
    }
    if http_health():
        ok, _ = http_post(payload)
        if ok:
            queue_flush()
            return True
    queue_add(payload)
    return False

# ---------------------------------------------------------------------------
# Background retry thread / Hintergrund-Wiederholungsthread
# ---------------------------------------------------------------------------
def _retry_worker():
    while True:
        time.sleep(30)
        try:
            if http_health():
                queue_flush()
        except Exception as e:
            log(f"Retry error: {e}")

threading.Thread(target=_retry_worker, daemon=True).start()

# ---------------------------------------------------------------------------
# Windows key blocking / Windows-Tasten sperren
# ---------------------------------------------------------------------------
WH_KEYBOARD_LL = 13
WM_KEYDOWN     = 0x0100
WM_SYSKEYDOWN  = 0x0104
VK_LWIN        = 0x5B
VK_RWIN        = 0x5C
VK_TAB         = 0x09
VK_F4          = 0x73

_hook_handle   = None
_hook_proc_ref = None
_blocking_keys = True

def _install_key_hook():
    global _hook_handle, _hook_proc_ref
    try:
        HOOKPROC = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p)
        )
        def _hook(nCode, wParam, lParam):
            if _blocking_keys and nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                vk  = ctypes.cast(lParam, ctypes.POINTER(ctypes.c_ulong))[0]
                alt = ctypes.windll.user32.GetKeyState(0x12) & 0x8000
                if vk in (VK_LWIN, VK_RWIN): return 1
                if vk == VK_F4  and alt: return 1
                if vk == VK_TAB and alt: return 1
            return ctypes.windll.user32.CallNextHookEx(
                _hook_handle, nCode, wParam, lParam)
        _hook_proc_ref = HOOKPROC(_hook)
        _hook_handle   = ctypes.windll.user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, _hook_proc_ref, None, 0)
        msg = ctypes.wintypes.MSG()
        while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0):
            ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
            ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as e:
        log(f"Key hook error: {e}")

threading.Thread(target=_install_key_hook, daemon=True).start()

# ---------------------------------------------------------------------------
# System actions / Systemaktionen
# ---------------------------------------------------------------------------
def lock_workstation():
    try:
        ctypes.windll.user32.LockWorkStation()
    except Exception as e:
        log(f"Lock error: {e}")

def logoff_windows():
    log("Logging off Windows / Windows-Abmeldung")
    subprocess.Popen(["shutdown.exe", "/l"])

def _unhook():
    global _blocking_keys
    _blocking_keys = False
    try:
        if _hook_handle:
            ctypes.windll.user32.UnhookWindowsHookEx(_hook_handle)
    except Exception:
        pass

# ---------------------------------------------------------------------------
# 9-Hour Auto-Logout Timer
# ---------------------------------------------------------------------------
AUTO_LOGOUT_SECONDS = 9 * 3600
WARNING_SECONDS     = 30

_auto_timer = None

def _cancel_auto_timer():
    global _auto_timer
    if _auto_timer and _auto_timer.is_alive():
        _auto_timer.cancel()
        log("Auto-logout timer cancelled / Timer abgebrochen")
    _auto_timer = None

def _start_auto_timer(callback):
    global _auto_timer
    _cancel_auto_timer()
    _auto_timer = threading.Timer(AUTO_LOGOUT_SECONDS, callback)
    _auto_timer.daemon = True
    _auto_timer.start()
    log("Auto-logout timer started (9h) / Timer gestartet (9h)")

# ===========================================================================
# PHASE 1 — Fullscreen startup kiosk
# ===========================================================================
class Phase1Kiosk:
    def __init__(self, on_shift_callback):
        self.root = tk.Tk()
        self.on_shift_callback = on_shift_callback
        self._setup_window()
        self._build_ui()
        self._bind_exit()
        self._start_clock()

    def _setup_window(self):
        r = self.root
        r.title("Shift Kiosk")
        r.configure(bg=BG_COLOR)
        r.attributes("-fullscreen", True)
        r.attributes("-topmost",    True)
        r.overrideredirect(True)
        r.protocol("WM_DELETE_WINDOW", lambda: None)
        r.focus_force()

    def _build_ui(self):
        r  = self.root
        sw = r.winfo_screenwidth()
        sh = r.winfo_screenheight()

        # Header
        hdr = tk.Frame(r, bg=BG_COLOR)
        hdr.place(x=0, y=0, width=sw, height=sh // 3)

        tk.Label(hdr, text=COMPANY_NAME,
                 font=("Segoe UI", 28, "bold"),
                 bg=BG_COLOR, fg=TEXT_COLOR).pack(pady=(40, 4))

        tk.Label(hdr, text=f"{USERNAME}  |  {HOSTNAME}",
                 font=("Segoe UI", 15),
                 bg=BG_COLOR, fg=SUBTEXT_COLOR).pack(pady=2)

        self.date_lbl = tk.Label(hdr, text="",
                                  font=("Segoe UI", 13),
                                  bg=BG_COLOR, fg=SUBTEXT_COLOR)
        self.date_lbl.pack(pady=2)

        self.clock_lbl = tk.Label(hdr, text="",
                                   font=("Segoe UI", 46, "bold"),
                                   bg=BG_COLOR, fg=TEXT_COLOR)
        self.clock_lbl.pack(pady=6)

        tk.Label(hdr,
                 text="Please select your shift status  /  Bitte Schichtstatus waehlen",
                 font=("Segoe UI", 14),
                 bg=BG_COLOR, fg=SUBTEXT_COLOR).pack(pady=(8, 0))

        # 3 buttons: ON SHIFT, SICK LEAVE, EMERGENCY (no OFF in Phase 1)
        bw, bh   = 220, 120
        total_w  = 3 * bw + 2 * 24
        bx_start = (sw - total_w) // 2
        by       = sh // 3 + 30

        buttons = [
            ("ON SHIFT\nIm Dienst",       BTN_ON,    "ON_SHIFT"),
            ("SICK LEAVE\nKrankmeldung",  BTN_SICK,  "SICK_LEAVE"),
            ("EMERGENCY\nNotfall",        BTN_EMERG, "EMERGENCY"),
        ]
        for i, (label, color, status) in enumerate(buttons):
            bx = bx_start + i * (bw + 24)
            tk.Button(
                r, text=label,
                font=("Segoe UI", 14, "bold"),
                bg=color, fg=TEXT_COLOR,
                activebackground=color, activeforeground=TEXT_COLOR,
                relief="flat", bd=0, cursor="hand2",
                wraplength=200,
                command=lambda s=status: self._on_button(s)
            ).place(x=bx, y=by, width=bw, height=bh)

        # Feedback label
        self.feedback_lbl = tk.Label(
            r, text="", font=("Segoe UI", 15, "bold"),
            bg=BG_COLOR, fg="#00ff88")
        self.feedback_lbl.place(
            x=sw // 2 - 320, y=by + bh + 20, width=640, height=40)

        # Queue label
        self.queue_lbl = tk.Label(
            r, text="", font=("Segoe UI", 11),
            bg=BG_COLOR, fg="#FFD600")
        self.queue_lbl.place(x=0, y=sh - 36, width=sw, height=30)

        # Warning overlay / Warn-Overlay
        self.overlay = tk.Frame(r, bg="#FFD600")
        self.overlay.place(x=0, y=0, width=sw, height=sh)
        self.overlay.place_forget()

        tk.Label(
            self.overlay,
            text=(
                "You have been working for 9 hours.\n"
                "Your session will end automatically.\n\n"
                "Sie arbeiten seit 9 Stunden.\n"
                "Ihre Sitzung wird automatisch beendet."
            ),
            font=("Segoe UI", 26, "bold"),
            bg="#FFD600", fg="#0D1117", justify="center"
        ).place(relx=0.5, rely=0.38, anchor="center")

        self.countdown_lbl = tk.Label(
            self.overlay, text="",
            font=("Segoe UI", 64, "bold"),
            bg="#FFD600", fg="#0D1117"
        )
        self.countdown_lbl.place(relx=0.5, rely=0.65, anchor="center")

    def _start_clock(self):
        def tick():
            now = datetime.now()
            self.clock_lbl.config(text=now.strftime("%H:%M:%S"))
            self.date_lbl.config(text=now.strftime("%A, %d. %B %Y"))
            n = len(queue_load())
            if n:
                self.queue_lbl.config(text=f"  {n} pending / ausstehend — retrying...")
            else:
                self.queue_lbl.config(text="")
            self.root.after(1000, tick)
        tick()

    def _on_button(self, status: str):
        confirmed = messagebox.askyesno(
            "Confirm / Bestaetigen",
            f"Are you sure? / Sind Sie sicher?\n\n  {status}",
            parent=self.root
        )
        if not confirmed:
            return

        note = ""
        if status == "EMERGENCY":
            note = simpledialog.askstring(
                "Emergency / Notfall",
                "Please describe the emergency:\nBitte Notfall beschreiben:",
                parent=self.root
            ) or ""

        ok = send_status(status, note)

        if ok:
            self._show_feedback("Submitted / Gesendet", "#00C851")
        else:
            self._show_feedback("Offline - saved locally / Offline gespeichert", "#FFD600")

        self.root.after(2000, lambda: self._post_action(status))

    def _show_feedback(self, msg: str, color: str):
        self.feedback_lbl.config(text=msg, fg=color)
        self.root.after(3000, lambda: self.feedback_lbl.config(text=""))

    def _post_action(self, status: str):
        if status == "ON_SHIFT":
            log("Phase1 ON_SHIFT: closing fullscreen / Vollbild schliessen")
            try:
                self.root.destroy()
            except Exception:
                pass
            # Start Phase 2 widget
            self.on_shift_callback()

        elif status == "SICK_LEAVE":
            _cancel_auto_timer()
            log("Phase1 SICK_LEAVE: locking / Sperren")
            self._exit()
            time.sleep(0.5)
            lock_workstation()

        elif status == "EMERGENCY":
            _cancel_auto_timer()
            log("Phase1 EMERGENCY: locking / Sperren")
            self._exit()
            time.sleep(0.5)
            lock_workstation()

    def trigger_auto_logout(self):
        log("Auto-logout triggered in Phase1 / Auto-Logout ausgeloest")
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.overlay.place(x=0, y=0, width=sw, height=sh)
        self.overlay.lift()
        self.root.attributes("-topmost", True)
        remaining = [WARNING_SECONDS]

        def countdown():
            self.countdown_lbl.config(text=str(remaining[0]))
            if remaining[0] <= 0:
                self._do_auto_logout()
                return
            remaining[0] -= 1
            self.root.after(1000, countdown)
        countdown()

    def _do_auto_logout(self):
        log("AUTO_LOGOUT: sending / Senden")
        send_status("AUTO_LOGOUT", "Agent did not log off / Agent hat sich nicht abgemeldet")
        self._exit()
        time.sleep(0.5)
        lock_workstation()

    def _bind_exit(self):
        self.root.bind("<Control-Shift-Alt-a>", lambda e: self._supervisor_exit())
        self.root.bind("<Control-Shift-Alt-A>", lambda e: self._supervisor_exit())

    def _supervisor_exit(self):
        log("Supervisor exit Phase1 / Supervisor-Beendigung")
        _cancel_auto_timer()
        self._exit()

    def _exit(self):
        _unhook()
        try:
            self.root.destroy()
        except Exception:
            pass
        sys.exit(0)

    def run(self):
        log(f"Phase1 started: {USERNAME} @ {HOSTNAME}")
        self.root.mainloop()

# ===========================================================================
# PHASE 2 — Floating widget after ON SHIFT
# ===========================================================================
class Phase2Widget:
    def __init__(self):
        self.root = tk.Tk()
        self._setup_window()
        self._build_ui()
        self._bind_exit()
        self._start_auto_timer()

    def _setup_window(self):
        r  = self.root
        sw = r.winfo_screenwidth()
        sh = r.winfo_screenheight()

        W, H = 420, 72
        x = (sw - W) // 2
        y = sh - H - 40

        r.title("Shift Kiosk")
        r.configure(bg="#1a1a2e")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.protocol("WM_DELETE_WINDOW", lambda: None)
        r.geometry(f"{W}x{H}+{x}+{y}")
        r.resizable(False, False)

        # Keep on top periodically / Periodisch im Vordergrund halten
        def keep_on_top():
            try:
                r.attributes("-topmost", True)
                r.lift()
                r.after(3000, keep_on_top)
            except Exception:
                pass
        keep_on_top()

        # Warning overlay window / Warn-Overlay Fenster
        self.warn_win = None

    def _build_ui(self):
        r = self.root

        # Thin colored top border
        tk.Frame(r, bg="#2196F3", height=3).pack(fill="x")

        # Button frame
        btn_frame = tk.Frame(r, bg="#1a1a2e")
        btn_frame.pack(fill="both", expand=True, padx=6, pady=4)

        buttons = [
            ("SICK LEAVE\nKrankmeldung", BTN_SICK,  "SICK_LEAVE"),
            ("EMERGENCY\nNotfall",       BTN_EMERG, "EMERGENCY"),
            ("OFF\nAbgemeldet",          BTN_OFF,   "OFF"),
        ]
        for i, (label, color, status) in enumerate(buttons):
            tk.Button(
                btn_frame, text=label,
                font=("Segoe UI", 9, "bold"),
                bg=color, fg=TEXT_COLOR,
                activebackground=color, activeforeground=TEXT_COLOR,
                relief="flat", bd=0, cursor="hand2",
                wraplength=110,
                command=lambda s=status: self._on_button(s)
            ).grid(row=0, column=i, padx=4, pady=2, sticky="nsew", ipady=4)
            btn_frame.grid_columnconfigure(i, weight=1)

    def _start_auto_timer(self):
        _start_auto_timer(lambda: self.root.after(0, self.trigger_auto_logout))

    def _on_button(self, status: str):
        confirmed = messagebox.askyesno(
            "Confirm / Bestaetigen",
            f"Are you sure? / Sind Sie sicher?\n\n  {status}",
            parent=self.root
        )
        if not confirmed:
            return

        note = ""
        if status == "EMERGENCY":
            note = simpledialog.askstring(
                "Emergency / Notfall",
                "Please describe the emergency:\nBitte Notfall beschreiben:",
                parent=self.root
            ) or ""

        _cancel_auto_timer()
        ok = send_status(status, note)
        log(f"Phase2 status sent: {status} online={ok}")

        self.root.after(1500, lambda: self._post_action(status))

    def _post_action(self, status: str):
        if status == "OFF":
            log("Phase2 OFF: Windows logoff / Abmelden")
            self._exit()
            logoff_windows()

        elif status == "SICK_LEAVE":
            log("Phase2 SICK_LEAVE: locking / Sperren")
            self._exit()
            time.sleep(0.5)
            lock_workstation()

        elif status == "EMERGENCY":
            log("Phase2 EMERGENCY: locking / Sperren")
            self._exit()
            time.sleep(0.5)
            lock_workstation()

    def trigger_auto_logout(self):
        log("Auto-logout triggered in Phase2 / Auto-Logout ausgeloest")
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        # Show fullscreen warning overlay / Vollbild-Warn-Overlay anzeigen
        self.warn_win = tk.Toplevel(self.root)
        self.warn_win.overrideredirect(True)
        self.warn_win.attributes("-topmost", True)
        self.warn_win.configure(bg="#FFD600")
        self.warn_win.geometry(f"{sw}x{sh}+0+0")

        tk.Label(
            self.warn_win,
            text=(
                "You have been working for 9 hours.\n"
                "Your session will end automatically.\n\n"
                "Sie arbeiten seit 9 Stunden.\n"
                "Ihre Sitzung wird automatisch beendet."
            ),
            font=("Segoe UI", 26, "bold"),
            bg="#FFD600", fg="#0D1117", justify="center"
        ).place(relx=0.5, rely=0.38, anchor="center")

        self.countdown_lbl = tk.Label(
            self.warn_win, text="",
            font=("Segoe UI", 64, "bold"),
            bg="#FFD600", fg="#0D1117"
        )
        self.countdown_lbl.place(relx=0.5, rely=0.65, anchor="center")

        remaining = [WARNING_SECONDS]

        def countdown():
            self.countdown_lbl.config(text=str(remaining[0]))
            if remaining[0] <= 0:
                self._do_auto_logout()
                return
            remaining[0] -= 1
            self.root.after(1000, countdown)
        countdown()

    def _do_auto_logout(self):
        log("AUTO_LOGOUT Phase2: sending / Senden")
        send_status("AUTO_LOGOUT", "Agent did not log off / Agent hat sich nicht abgemeldet")
        self._exit()
        time.sleep(0.5)
        lock_workstation()

    def _bind_exit(self):
        self.root.bind("<Control-Shift-Alt-a>", lambda e: self._supervisor_exit())
        self.root.bind("<Control-Shift-Alt-A>", lambda e: self._supervisor_exit())

    def _supervisor_exit(self):
        log("Supervisor exit Phase2 / Supervisor-Beendigung")
        _cancel_auto_timer()
        self._exit()

    def _exit(self):
        _unhook()
        try:
            self.root.destroy()
        except Exception:
            pass
        sys.exit(0)

    def run(self):
        log(f"Phase2 widget started: {USERNAME} @ {HOSTNAME}")
        self.root.mainloop()

# ---------------------------------------------------------------------------
# Entry point / Einstiegspunkt
# ---------------------------------------------------------------------------
def start_phase2():
    """Called after Phase1 ON_SHIFT click / Nach Phase1 ON_SHIFT Klick"""
    widget = Phase2Widget()
    widget.run()

if __name__ == "__main__":
    # Single instance guard / Einzelinstanz-Schutz
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "ShiftKioskMutex_v20")
    if ctypes.windll.kernel32.GetLastError() == 183:
        log("Already running / Bereits aktiv")
        sys.exit(0)

    log(f"Kiosk v2.0 started: {USERNAME} @ {HOSTNAME}")

    # Start Phase 1 fullscreen kiosk
    phase1 = Phase1Kiosk(on_shift_callback=start_phase2)
    phase1.run()