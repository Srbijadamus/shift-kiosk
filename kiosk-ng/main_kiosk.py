# main_kiosk.py — Shift Kiosk Client Application
# Language: Configurable (DE / EN) | Version: 3.0.0-ng
# Phase 1: Fullscreen startup block
# Phase 2: Floating widget after ON SHIFT
# v2.1.1 — Added drag&drop and clock-click toggle buttons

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
from datetime import datetime, timedelta
from pathlib import Path
from kiosk_runtime import migrate_pending_queue, user_data_dir

sys.dont_write_bytecode = True

# Early breadcrumb + stdout/stderr redirect — stdlib only.
# Must precede every third-party import so an ImportError leaves evidence in the log.
try:
    _USER_DATA_DIR = user_data_dir()
    _LOG_FILE_EARLY = _USER_DATA_DIR / "kiosk.log"
    _LOG_FILE_EARLY.parent.mkdir(parents=True, exist_ok=True)
    with open(_LOG_FILE_EARLY, "a", encoding="utf-8") as _f:
        _f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " [BOOT] main_kiosk.py loading\n")
except OSError as exc:
    ctypes.windll.user32.MessageBoxW(None, f"Cannot write kiosk log: {exc}",
                                    "ShiftKiosk NG startup error", 0x10)
    raise
if sys.stdout is None:
    sys.stdout = open(_LOG_FILE_EARLY, "a", encoding="utf-8", buffering=1)
if sys.stderr is None:
    sys.stderr = sys.stdout

import tkinter as tk
from tkinter import messagebox, simpledialog, font as tkfont

BASE_DIR    = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.ini"
QUEUE_FILE  = _USER_DATA_DIR / "pending_queue.json"
LOG_FILE    = _LOG_FILE_EARLY

STRINGS = {
    "de": {
        # Buttons — main screen
        "btn_on_shift":              "Schicht beginnen",
        "btn_sick_leave":            "Krankmeldung",
        "btn_off":                   "Abmelden",
        "btn_emergency":             "Notfall",
        # Buttons — widget (after shift started)
        "btn_sick_leave_widget":     "Krankmeldung einreichen",
        "btn_emergency_widget":      "Notfall melden",
        "btn_off_widget":            "Schicht beenden",
        # Window title
        "window_title":              "Schichtverwaltung",
        # Status labels
        "status_on_shift":           "Schicht aktiv",
        "status_sick":               "Krankmeldung aktiv",
        "status_off":                "Abgemeldet",
        "status_emergency":          "Notfall gemeldet",
        # Dialogs
        "emergency_prompt":          "Bitte beschreiben Sie den Notfall:",
        "emergency_title":           "Notfall melden",
        "confirm_off_title":         "Schicht beenden",
        "confirm_off_message":       "Möchten Sie Ihre Schicht wirklich beenden?",
        "confirm_sick_title":        "Krankmeldung",
        "confirm_sick_message":      "Möchten Sie sich krankmelden? Sie werden abgemeldet.",
        "confirm_yes":               "Ja",
        "confirm_no":                "Abbrechen",
        # Auto-logout warning overlay
        "autologout_title":          "Automatische Abmeldung",
        "autologout_message":        "Sie werden in {seconds} Sekunden automatisch abgemeldet.",
        "autologout_cancel":         "Angemeldet bleiben",
        # Timer display
        "shift_duration_label":      "Schichtdauer",
        "shift_remaining_label":     "Verbleibende Zeit",
        # Error messages
        "error_server":              "Verbindung zum Server nicht möglich. Daten werden lokal gespeichert.",
        "error_required_field":      "Dieses Feld ist erforderlich.",
        # Phase 1 subtitle
        "subtitle":                  "Bitte Schichtstatus wählen",
        # Holiday banner
        "holiday_banner":            "Feiertag: {name}",
        # ON_SHIFT confirm dialog
        "confirm_on_shift_title":    "Schicht beginnen",
        "confirm_on_shift_message":  "Möchten Sie Ihre Schicht beginnen?",
        # EMERGENCY confirm dialog
        "confirm_emergency_title":   "Notfall melden",
        "confirm_emergency_message": "Möchten Sie einen Notfall melden?",
        # Feedback messages
        "feedback_ok":               "Gesendet",
        "feedback_queued":           "Warten auf Serverbestätigung …",
        "feedback_offline":          "Fehler — nicht gesendet, lokal gespeichert",
        # Auto-logout overlay body text
        "autologout_body":           "Sie arbeiten seit 11 Stunden.\nIhre Sitzung wird automatisch beendet.",
        # Shift-duration reminder popups
        "reminder_3h":               "Du arbeitest seit 3 Stunden. Denk an eine kurze Pause.",
        "reminder_6h":               "Du arbeitest seit 6 Stunden. Bitte mache jetzt deine Pause (mind. 30 Min.).",
        "reminder_8h":               "Du arbeitest seit 8 Stunden. Bitte plane dein Schichtende.",
        "reminder_ok":                "OK",
        # Queue indicator
        "queue_pending":             "  {n} ausstehend – erneuter Versuch läuft",
        # Pause button — Phase1 grid and Phase2 widget
        "btn_pause":                 "Pause",
        "btn_pause_end":             "Pause beenden",
        # Pause confirm dialogs
        "confirm_pause_title":       "Pause",
        "confirm_pause_message":     "Möchten Sie eine Pause machen?",
        "confirm_pause_end_title":   "Pause beenden",
        "confirm_pause_end_message": "Möchten Sie die Pause beenden?",
        # Work-location dialog (F1) — legacy strings kept for reference
        "location_dialog_title":     "Schicht beginnen",
        "location_dialog_question":  "Von wo arbeiten Sie heute?",
        "btn_wic_center":            "WIC Center",
        "btn_home_office":           "Virtueller WIC-Support",
        # Server-driven location dialog (new)
        "loc_error_title":           "Anmeldefehler",
        "loc_error_unknown":         "Dieser Computer ist nicht im System registriert.\nBitte wenden Sie sich an Ihren Vorgesetzten.",
        "loc_error_server":          "Server nicht erreichbar. Bitte Verbindung prüfen.",
        "loc_error_conn":            "Verbindung zum Server fehlgeschlagen.\nBitte erneut versuchen.",
        "loc_select_title":          "Standort wählen",
        "loc_select_prompt":         "Wo arbeiten Sie heute?",
        "loc_confirm_center_title":  "WIC-Zentrum bestätigen",
        "loc_confirm_center_msg":    "Zugewiesenes WIC-Zentrum:\n{name} ({role})\n\nBestätigen?",
        "loc_home_office":           "Virtueller WIC-Support",  # stored value: HOME_OFFICE
        "loc_confirm":               "Bestätigen",
        "loc_cancel":                "Abbrechen",
        "credit_line":               "Entwickelt von Nebojsa Stojnic — mit der selbstlosen Unterstützung von Ion Ciuceanu — gesponsert von Sankar.",
    },
    "en": {
        # Buttons — main screen
        "btn_on_shift":              "Start Shift",
        "btn_sick_leave":            "Report Sick Leave",
        "btn_off":                   "Sign Out",
        "btn_emergency":             "Report Emergency",
        # Buttons — widget (after shift started)
        "btn_sick_leave_widget":     "Submit Sick Leave",
        "btn_emergency_widget":      "Report Emergency",
        "btn_off_widget":            "End Shift",
        # Window title
        "window_title":              "Shift Management",
        # Status labels
        "status_on_shift":           "Shift Active",
        "status_sick":               "Sick Leave Active",
        "status_off":                "Signed Out",
        "status_emergency":          "Emergency Reported",
        # Dialogs
        "emergency_prompt":          "Please describe the emergency:",
        "emergency_title":           "Report Emergency",
        "confirm_off_title":         "End Shift",
        "confirm_off_message":       "Are you sure you want to end your shift?",
        "confirm_sick_title":        "Sick Leave",
        "confirm_sick_message":      "Do you want to report sick leave? You will be signed out.",
        "confirm_yes":               "Yes",
        "confirm_no":                "Cancel",
        # Auto-logout warning overlay
        "autologout_title":          "Automatic Sign-Out",
        "autologout_message":        "You will be automatically signed out in {seconds} seconds.",
        "autologout_cancel":         "Stay Signed In",
        # Timer display
        "shift_duration_label":      "Shift Duration",
        "shift_remaining_label":     "Remaining Time",
        # Error messages
        "error_server":              "Unable to connect to server. Data will be saved locally.",
        "error_required_field":      "This field is required.",
        # Phase 1 subtitle
        "subtitle":                  "Please select your shift status",
        # Holiday banner
        "holiday_banner":            "Public Holiday: {name}",
        # ON_SHIFT confirm dialog
        "confirm_on_shift_title":    "Start Shift",
        "confirm_on_shift_message":  "Do you want to start your shift?",
        # EMERGENCY confirm dialog
        "confirm_emergency_title":   "Report Emergency",
        "confirm_emergency_message": "Do you want to report an emergency?",
        # Feedback messages
        "feedback_ok":               "Submitted",
        "feedback_queued":           "Awaiting server confirmation…",
        "feedback_offline":          "Error — not sent, saved locally",
        # Auto-logout overlay body text
        "autologout_body":           "You have been working for 11 hours.\nYour session will end automatically.",
        # Shift-duration reminder popups
        "reminder_3h":               "You have been working for 3 hours. Remember to take a short break.",
        "reminder_6h":               "You have been working for 6 hours. Please take your break now (min. 30 min).",
        "reminder_8h":               "You have been working for 8 hours. Please plan the end of your shift.",
        "reminder_ok":                "OK",
        # Queue indicator
        "queue_pending":             "  {n} pending — retrying...",
        # Pause button — Phase1 grid and Phase2 widget
        "btn_pause":                 "Pause",
        "btn_pause_end":             "End Pause",
        # Pause confirm dialogs
        "confirm_pause_title":       "Pause",
        "confirm_pause_message":     "Do you want to take a break?",
        "confirm_pause_end_title":   "End Pause",
        "confirm_pause_end_message": "Do you want to end your pause?",
        # Work-location dialog (F1) — legacy strings kept for reference
        "location_dialog_title":     "Start Shift",
        "location_dialog_question":  "Where are you working today?",
        "btn_wic_center":            "WIC Center",
        "btn_home_office":           "Virtual WIC Support",
        # Server-driven location dialog (new)
        "loc_error_title":           "Login Error",
        "loc_error_unknown":         "This computer is not registered in the system.\nPlease contact your supervisor.",
        "loc_error_server":          "Server unreachable. Please check your connection.",
        "loc_error_conn":            "Connection to server failed.\nPlease try again.",
        "loc_select_title":          "Select Location",
        "loc_select_prompt":         "Where are you working today?",
        "loc_confirm_center_title":  "Confirm WIC Center",
        "loc_confirm_center_msg":    "Assigned WIC center:\n{name} ({role})\n\nConfirm?",
        "loc_home_office":           "Virtual WIC Support",  # stored value: HOME_OFFICE
        "loc_confirm":               "Confirm",
        "loc_cancel":                "Cancel",
        "credit_line":               "Developed by Nebojsa Stojnic — with the selfless support of Ion Ciuceanu — sponsored by Sankar.",
    },
}


def get_lang():
    config = configparser.ConfigParser()
    try:
        config.read(CONFIG_FILE, encoding="utf-8")
        lang = config.get("settings", "language", fallback="auto").strip().lower()
    except Exception:
        lang = "auto"
    if lang in ("de", "en"):
        return lang
    # auto-detect from Windows UI language
    try:
        lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        primary = lang_id & 0x3FF
        return "de" if primary == 0x07 else "en"
    except Exception:
        return "en"


def t(key):
    return STRINGS.get(get_lang(), STRINGS["de"]).get(key, f"[{key}]")


_CONFIRM_MAP = {
    "ON_SHIFT":   ("confirm_on_shift_title",   "confirm_on_shift_message"),
    "SICK_LEAVE": ("confirm_sick_title",        "confirm_sick_message"),
    "EMERGENCY":  ("confirm_emergency_title",   "confirm_emergency_message"),
    "OFF":        ("confirm_off_title",         "confirm_off_message"),
    "PAUSE":      ("confirm_pause_title",       "confirm_pause_message"),
    "PAUSE_END":  ("confirm_pause_end_title",   "confirm_pause_end_message"),
}


def _rotate_log():
    """Bounded, rotating log -- support needs yesterday's file, not a 2 GB one."""
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 2_000_000:
            for i in (3, 2, 1):
                older, newer = LOG_FILE.with_suffix(f".{i}.log"), (
                    LOG_FILE if i == 1 else LOG_FILE.with_suffix(f".{i-1}.log"))
                if newer.exists():
                    try:
                        if older.exists():
                            older.unlink()
                        newer.rename(older)
                    except Exception:
                        pass
    except Exception:
        pass


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{ts} {msg}"
    if sys.stdout is not None:
        try:
            print(line)
        except UnicodeEncodeError:
            print(line.encode("ascii", "replace").decode("ascii"))
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _excepthook(exc_type, exc_value, exc_tb):
    import traceback
    log("UNHANDLED EXCEPTION: " + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).rstrip())


sys.excepthook = _excepthook


def _tk_report_error(exc_type, exc_value, exc_tb):
    import traceback
    log("TK CALLBACK ERROR: " + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).rstrip())

cfg = configparser.ConfigParser()
cfg.read(CONFIG_FILE, encoding="utf-8")
COMPANY_NAME = cfg.get("Company", "name",     fallback="Infosys - E.ON")
# ---------------------------------------------------------------------------
# ShiftKiosk NG. The SCREENS AND FLOW ARE UNCHANGED from the installed client:
# the agent sees exactly what they see today and does nothing new. The only
# difference is the transport -- every server call goes through ngtransport,
# which talks to the SYSTEM broker (device token + OS-asserted identity) and
# falls back to the old direct call with the legacy key when the broker is not
# reachable. See kiosk-ng/broker.py for why.
# ---------------------------------------------------------------------------
import ngtransport as NGT
NGT.set_logger(log)

SERVER_URL   = cfg.get("Server",  "url",       fallback="http://localhost:8000")
API_KEY      = cfg.get("Server",  "api_key",   fallback="")
USERNAME = os.getlogin()
HOSTNAME = socket.gethostname()
try:
    migrated = migrate_pending_queue(BASE_DIR / "pending_queue.json", QUEUE_FILE, USERNAME)
    if migrated:
        log(f"Migrated {migrated} pending event(s) to the user queue")
except (OSError, ValueError) as exc:
    log(f"Could not migrate old pending queue; source retained: {exc}")

from theme import tok

def pick(*candidates):
    _tmp = tk.Tk(); _tmp.withdraw()
    available = set(tkfont.families(_tmp))
    _tmp.destroy()
    for c in candidates:
        if c in available:
            return c
    return candidates[-1]

UI_FONT   = pick("Segoe UI Variable Text", "Segoe UI", "Tahoma")
MONO_FONT = pick("Cascadia Mono", "Consolas", "Courier New")

BG_COLOR      = tok("surface-page")
BTN_ON        = tok("st-good-solid")
BTN_SICK      = tok("st-warn-solid")
BTN_OFF       = tok("action-solid")
BTN_EMERG     = tok("st-crit-solid")
BTN_PAUSE     = tok("st-neutral-solid")
TEXT_COLOR    = tok("text-primary")
SUBTEXT_COLOR = tok("text-secondary")
BTN_FG_INV    = tok("text-inverse")

def _pulse_button(parent, text, command, style="default", wraplength=190):
    colors = {
        "default": ("surface-raised", "text-primary", "border-default", "surface-hover"),
        "primary": ("action-solid", "action-fg", "action-solid", "action-solid-hover"),
        "good": ("st-good-solid", "text-inverse", "st-good-solid", "st-good-fg"),
        "warning": ("st-warn-solid", "text-inverse", "st-warn-solid", "st-warn-fg"),
        "danger": ("st-crit-solid", "text-inverse", "st-crit-solid", "st-crit-fg"),
        "neutral": ("st-neutral-mid", "text-primary", "st-neutral-solid", "st-neutral-solid"),
    }
    bg, fg, border, hover = colors[style]
    return tk.Button(
        parent, text=text, command=command, font=(UI_FONT, -12),
        bg=tok(bg), fg=tok(fg), activebackground=tok(hover), activeforeground=tok(fg),
        relief="flat", bd=0, highlightthickness=1, highlightbackground=tok(border),
        highlightcolor=tok("focus-ring"), cursor="hand2", padx=12, pady=6,
        wraplength=wraplength,
    )

_queue_lock = threading.Lock()

def queue_load():
    try:
        if QUEUE_FILE.exists():
            with open(QUEUE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []

def queue_save(items):
    try:
        with open(QUEUE_FILE, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"Queue save error: {e}")

def queue_add(payload):
    with _queue_lock:
        items = queue_load()
        items.append(payload)
        queue_save(items)
    log(f"Queued offline: {payload['status']}")

def queue_flush():
    with _queue_lock:
        items = queue_load()
        if not items:
            return
        remaining = []
        for p in items:
            handled, _state, _detail = http_post(p)
            if handled:
                log(f"Queue flushed: {p['status']}")
            else:
                remaining.append(p)
        queue_save(remaining)

def http_post(payload):
    """Broker first (device token, OS identity, durable queue), legacy fallback.

    Returns (handled, state, detail):
      handled -- True if this event is now safely stored somewhere (server or
                 the broker's own durable queue) and must NOT be queued again
                 locally; False only when nothing has accepted it yet.
      state   -- "ok" (server confirmed), "queued" (broker holds it, retrying,
                 NOT yet confirmed by the server), or "failed" (nothing
                 accepted it -- the caller's local fallback queue is used).
    """
    try:
        delivered, queued = NGT.send_status(payload)
        if delivered:
            log(f"Sent: {payload['status']}")
            return True, "ok", ""
        if queued:
            # The broker owns the retry queue, so the event is NOT lost and the
            # UI must not queue it a second time -- but it is NOT confirmed
            # delivered either, so callers must not report it as a plain success.
            log(f"Queued by broker: {payload['status']}")
            return True, "queued", "queued by broker, awaiting server confirmation"
        return False, "failed", "not delivered"
    except Exception as e:
        log(f"Network error: {e}")
        return False, "failed", str(e)

def http_health():
    try:
        return NGT.health()
    except Exception:
        return False

# ---------------------------------------------------------------------------
# Agent identity — resolved at startup from Windows username
# ---------------------------------------------------------------------------
_agent_id = None  # cached for the session

def _resolve_agent_identity():
    """Single lookup attempt. Returns 'ok', 'not_found', or 'error'."""
    global _agent_id
    try:
        _aid = NGT.agent_lookup(USERNAME)
        class _R:                      # keep the old control flow intact
            status_code = 200 if _aid is not None else 404
            @staticmethod
            def json(): return {"agent_id": _aid}
        r = _R()
        if r.status_code == 200:
            _agent_id = r.json().get("agent_id")
            log(f"Identity resolved: {USERNAME} -> agent_id={_agent_id}")
            return "ok"
        elif r.status_code == 404:
            log(f"Identity: username={USERNAME} not in agents table")
            _agent_id = None
            return "not_found"
        else:
            log(f"Identity resolution: HTTP {r.status_code} for username={USERNAME}")
            _agent_id = None
            return "error"
    except Exception as e:
        log(f"Identity resolution error: {e}")
        _agent_id = None
        return "error"

def _startup_identity_thread():
    """Background thread: resolve identity with retries on transient server failure."""
    for attempt in range(1, 4):
        result = _resolve_agent_identity()
        if result in ("ok", "not_found"):
            return
        if attempt < 3:
            log(f"Identity lookup attempt {attempt} failed, retrying in 5s...")
            time.sleep(5)
    log("Identity lookup failed after 3 attempts; will retry on demand at clock-in")

def get_today_holiday():
    try:
        return NGT.today_holiday()
    except Exception as e:
        log(f"Holiday check error: {e}")
    return False, ""

def send_status(status, note="", work_location="", wic_center_id=None):
    """Returns (ok, state). state is "ok" | "queued" | "failed" so callers that
    need to tell the user apart from a silent assumption of success can -- "ok"
    is the only state that was actually confirmed by the server."""
    payload = {"agent_username": USERNAME, "agent_hostname": HOSTNAME,
               "status": status, "note": note, "work_location": work_location,
               "timestamp": datetime.now().isoformat(), "client_version": NGT.CLIENT_VERSION,
               "wic_center_id": wic_center_id}
    if http_health():
        handled, state, _detail = http_post(payload)
        if state == "ok":
            queue_flush()
            return True, "ok"
        if handled:
            # Broker already holds it durably (state == "queued") -- do not
            # queue it a second time locally.
            return False, "queued"
    queue_add(payload)
    return False, "failed"

def _ask_work_location(parent):
    """Show modal dialog asking WIC Center or Home Office. Returns 'WIC' | 'HOME_OFFICE' | None."""
    result = {"value": None}

    # Lower parent's -topmost so the dialog can appear in front of the fullscreen kiosk
    try:
        parent.attributes("-topmost", False)
    except Exception:
        pass

    dlg = tk.Toplevel(parent)
    dlg.title(t("location_dialog_title"))
    dlg.configure(bg=BG_COLOR)
    dlg.resizable(False, False)
    dlg.transient(parent)

    w, h = 420, 240
    sw = parent.winfo_screenwidth(); sh = parent.winfo_screenheight()
    dlg.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")

    dlg.attributes("-topmost", True)
    dlg.lift()
    dlg.focus_force()
    dlg.grab_set()

    tk.Label(dlg, text=t("credit_line"), bg=BG_COLOR, fg=SUBTEXT_COLOR,
             font=(UI_FONT, 8)).pack(pady=(6, 0))
    tk.Label(dlg, text=t("location_dialog_question"),
             bg=BG_COLOR, fg=TEXT_COLOR,
             font=(UI_FONT, 14, "bold")).pack(pady=(28, 18))

    btn_frame = tk.Frame(dlg, bg=BG_COLOR)
    btn_frame.pack()

    def _pick(val):
        result["value"] = val
        dlg.destroy()

    tk.Button(btn_frame, text=t("btn_wic_center"),
              bg=BTN_ON, fg=BTN_FG_INV, font=(UI_FONT, 12, "bold"),
              width=14, height=2, relief="flat", cursor="hand2",
              command=lambda: _pick("WIC")).pack(side="left", padx=10)
    tk.Button(btn_frame, text=t("btn_home_office"),
              bg=BTN_OFF, fg=BTN_FG_INV, font=(UI_FONT, 12, "bold"),
              width=14, height=2, relief="flat", cursor="hand2",
              command=lambda: _pick("HOME_OFFICE")).pack(side="left", padx=10)

    tk.Button(dlg, text=t("confirm_no"),
              bg=tok("action-solid"), fg=BTN_FG_INV, font=(UI_FONT, 10),
              relief="flat", cursor="hand2",
              command=dlg.destroy).pack(pady=(14, 0))

    parent.wait_window(dlg)

    # Restore kiosk lockdown: parent must be topmost again
    try:
        parent.attributes("-topmost", True)
        parent.lift()
        parent.focus_force()
    except Exception:
        pass

    return result["value"]


def _show_center_dialog(parent, centers):
    """
    Modal Tkinter dialog for WIC center selection.
    1 center  → pre-select + confirm/Home Office/Cancel.
    2+ centers → radio-button list + Home Office + Confirm/Cancel.
    Returns (work_location, wic_center_id) or (None, None) on cancel.
    """
    result = {"value": (None, None)}

    try:
        parent.attributes("-topmost", False)
    except Exception:
        pass

    dlg = tk.Toplevel(parent)
    dlg.title(t("loc_select_title"))
    dlg.configure(bg=BG_COLOR)
    dlg.resizable(False, False)
    dlg.transient(parent)
    dlg.attributes("-topmost", True)
    dlg.lift()
    dlg.focus_force()
    dlg.grab_set()

    def _restore():
        try:
            parent.attributes("-topmost", True)
            parent.lift()
            parent.focus_force()
        except Exception:
            pass

    def _pick(wl, cid):
        result["value"] = (wl, cid)
        dlg.destroy()

    sw = parent.winfo_screenwidth()
    sh = parent.winfo_screenheight()
    role_colors = {"MAIN": BTN_ON, "BACKUP": BTN_OFF, "REGIONAL": tok("st-learn-solid")}
    role_fg     = {"MAIN": BTN_FG_INV, "BACKUP": BTN_FG_INV, "REGIONAL": TEXT_COLOR}

    if len(centers) == 1:
        c = centers[0]
        w, h = 440, 270
        dlg.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

        tk.Label(dlg, text=t("credit_line"), bg=BG_COLOR, fg=SUBTEXT_COLOR,
                 font=(UI_FONT, 8)).pack(pady=(6, 0))
        tk.Label(dlg, text=t("loc_select_prompt"),
                 bg=BG_COLOR, fg=TEXT_COLOR,
                 font=(UI_FONT, 14, "bold")).pack(pady=(10, 8))

        info = tk.Frame(dlg, bg=tok("surface-raised"), padx=14, pady=10)
        info.pack(padx=20, fill="x")
        tk.Label(info, text=c["name"], bg=tok("surface-raised"), fg=TEXT_COLOR,
                 font=(UI_FONT, 13, "bold"), anchor="w").pack(fill="x")
        rc = role_colors.get(c["role"], BTN_ON)
        rfg = role_fg.get(c["role"], BTN_FG_INV)
        tk.Label(info, text=c["role"], bg=rc, fg=rfg,
                 font=(UI_FONT, 9, "bold"), padx=6, pady=2,
                 anchor="w").pack(anchor="w", pady=(3, 0))

        bf = tk.Frame(dlg, bg=BG_COLOR)
        bf.pack(pady=14)
        tk.Button(bf, text=t("loc_confirm"),
                  bg=BTN_ON, fg=BTN_FG_INV, font=(UI_FONT, 11, "bold"),
                  width=11, height=2, relief="flat", cursor="hand2",
                  command=lambda: _pick("WIC", c["id"])).grid(row=0, column=0, padx=6)
        tk.Button(bf, text=t("loc_home_office"),
                  bg=BTN_OFF, fg=BTN_FG_INV, font=(UI_FONT, 11, "bold"),
                  width=12, height=2, relief="flat", cursor="hand2",
                  command=lambda: _pick("HOME_OFFICE", None)).grid(row=0, column=1, padx=6)
        tk.Button(dlg, text=t("loc_cancel"),
                  bg=tok("action-solid"), fg=BTN_FG_INV, font=(UI_FONT, 10),
                  relief="flat", cursor="hand2",
                  command=dlg.destroy).pack(pady=(0, 8))

    else:  # 2+ centers
        h = min(360 + len(centers) * 28, sh - 80)
        w = 460
        dlg.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

        tk.Label(dlg, text=t("credit_line"), bg=BG_COLOR, fg=SUBTEXT_COLOR,
                 font=(UI_FONT, 8)).pack(pady=(6, 0))
        tk.Label(dlg, text=t("loc_select_prompt"),
                 bg=BG_COLOR, fg=TEXT_COLOR,
                 font=(UI_FONT, 14, "bold")).pack(pady=(10, 8))

        var = tk.StringVar(dlg, value=f"wic:{centers[0]['id']}")

        scroll_frame = tk.Frame(dlg, bg=BG_COLOR)
        scroll_frame.pack(padx=20, fill="x")
        for c in centers:
            rc = role_colors.get(c["role"], BTN_ON)
            rfg = role_fg.get(c["role"], BTN_FG_INV)
            row_f = tk.Frame(scroll_frame, bg=BG_COLOR)
            row_f.pack(fill="x", pady=2)
            tk.Radiobutton(row_f, text=c["name"],
                           variable=var, value=f"wic:{c['id']}",
                           bg=BG_COLOR, fg=TEXT_COLOR, selectcolor=tok("surface-overlay"),
                           activebackground=BG_COLOR, activeforeground=TEXT_COLOR,
                           font=(UI_FONT, 11), cursor="hand2",
                           anchor="w").pack(side="left")
            tk.Label(row_f, text=f" [{c['role']}]", bg=rc, fg=rfg,
                     font=(UI_FONT, 8, "bold"), padx=4, pady=1).pack(side="left", padx=4)

        tk.Frame(dlg, bg=tok("border-default"), height=1).pack(fill="x", padx=20, pady=8)
        tk.Radiobutton(dlg, text=t("loc_home_office"),
                       variable=var, value="ho",
                       bg=BG_COLOR, fg=BTN_OFF, selectcolor=tok("surface-overlay"),
                       activebackground=BG_COLOR, activeforeground=BTN_OFF,
                       font=(UI_FONT, 11, "bold"), cursor="hand2",
                       anchor="w").pack(padx=20, fill="x")

        def _confirm():
            v = var.get()
            if v == "ho":
                _pick("HOME_OFFICE", None)
            elif v.startswith("wic:"):
                _pick("WIC", int(v.split(":")[1]))
            else:
                dlg.destroy()

        bf = tk.Frame(dlg, bg=BG_COLOR)
        bf.pack(pady=14)
        tk.Button(bf, text=t("loc_confirm"),
                  bg=BTN_ON, fg=BTN_FG_INV, font=(UI_FONT, 12, "bold"),
                  width=13, height=2, relief="flat", cursor="hand2",
                  command=_confirm).grid(row=0, column=0, padx=8)
        tk.Button(bf, text=t("loc_cancel"),
                  bg=tok("action-solid"), fg=BTN_FG_INV, font=(UI_FONT, 12),
                  width=10, height=2, relief="flat", cursor="hand2",
                  command=dlg.destroy).grid(row=0, column=1, padx=8)

    parent.wait_window(dlg)
    _restore()
    return result["value"]


def _ask_work_location_v2(parent):
    """
    Server-driven clock-in location resolution.
    Silently returns HOME_OFFICE for 0-WIC agents.
    Shows pre-select dialog for 1-WIC agents.
    Shows dropdown for 2+ WIC agents.
    Returns (work_location, wic_center_id) or (None, None) on cancel/error.
    NO login step — identity from Windows session only.
    """
    global _agent_id
    last_result = "ok" if _agent_id is not None else "error"
    if _agent_id is None:
        for attempt in range(1, 4):
            last_result = _resolve_agent_identity()
            if last_result in ("ok", "not_found"):
                break
            if attempt < 3:
                time.sleep(1)

    if _agent_id is None:
        if last_result == "not_found":
            messagebox.showerror(t("loc_error_title"), t("loc_error_unknown"), parent=parent)
        else:
            messagebox.showerror(t("loc_error_title"), t("loc_error_conn"), parent=parent)
        return None, None

    try:
        opts = NGT.location_options(_agent_id)
        if opts is None:
            messagebox.showerror(t("loc_error_title"), t("loc_error_server"), parent=parent)
            return None, None
    except Exception as e:
        log(f"Location options error: {e}")
        messagebox.showerror(t("loc_error_title"), t("loc_error_server"), parent=parent)
        return None, None

    centers = opts.get("wic_centers", [])
    if len(centers) == 0:
        return "HOME_OFFICE", None

    return _show_center_dialog(parent, centers)


def _retry_worker():
    while True:
        time.sleep(30)
        try:
            if http_health():
                queue_flush()
        except Exception as e:
            log(f"Retry error: {e}")

threading.Thread(target=_retry_worker, daemon=True).start()

WH_KEYBOARD_LL = 13
WM_KEYDOWN     = 0x0100
WM_SYSKEYDOWN  = 0x0104
VK_LWIN = 0x5B; VK_RWIN = 0x5C; VK_TAB = 0x09; VK_F4 = 0x73
_hook_handle = None; _hook_proc_ref = None; _blocking_keys = True

def _install_key_hook():
    global _hook_handle, _hook_proc_ref
    try:
        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
        def _hook(nCode, wParam, lParam):
            if _blocking_keys and nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                vk = ctypes.cast(lParam, ctypes.POINTER(ctypes.c_ulong))[0]
                alt = ctypes.windll.user32.GetKeyState(0x12) & 0x8000
                if vk in (VK_LWIN, VK_RWIN): return 1
                if vk == VK_F4  and alt: return 1
                if vk == VK_TAB and alt: return 1
            return ctypes.windll.user32.CallNextHookEx(_hook_handle, nCode, wParam, lParam)
        _hook_proc_ref = HOOKPROC(_hook)
        _hook_handle = ctypes.windll.user32.SetWindowsHookExW(WH_KEYBOARD_LL, _hook_proc_ref, None, 0)
        log("[hook] Key hook installed — Win/Alt+F4/Alt+Tab blocked (Phase1 active)")
        msg = ctypes.wintypes.MSG()
        while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0):
            ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
            ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as e:
        log(f"Key hook error: {e}")

threading.Thread(target=_install_key_hook, daemon=True).start()

def lock_workstation():
    try: ctypes.windll.user32.LockWorkStation()
    except Exception as e: log(f"Lock error: {e}")

def logoff_windows():
    log("Logging off Windows")
    subprocess.Popen(["shutdown.exe", "/l"])

def _unhook():
    global _blocking_keys
    _blocking_keys = False
    log("[hook] Key hook released — Win key restored")
    try:
        if _hook_handle:
            ctypes.windll.user32.UnhookWindowsHookEx(_hook_handle)
    except Exception:
        pass

AUTO_LOGOUT_SECONDS = 11 * 3600
WARNING_SECONDS     = 30
AUTO_LOGOUT_POLL_SECONDS = 15
_auto_timer = None

class _WallClockDeadline(threading.Thread):
    """Fires callback once when the local wall clock reaches deadline.

    A single long threading.Timer wait does not count time the host spends
    suspended/hibernated (Windows 8+ wait semantics), so a Cloud PC that slept
    overnight never reached the 11h deadline (CPCS69307-BQT8Y, 2026-10-04).
    Short waits compared against the wall clock fire at most one poll after
    the deadline or after resume."""
    def __init__(self, deadline, callback, poll_seconds=AUTO_LOGOUT_POLL_SECONDS, now=datetime.now):
        super().__init__(daemon=True)
        self.deadline = deadline
        self._callback = callback
        self._poll = poll_seconds
        self._now = now
        self._stopped = threading.Event()

    def run(self):
        while not self._stopped.is_set():
            if self._now() >= self.deadline:
                if not self._stopped.is_set():
                    self._callback()
                return
            self._stopped.wait(self._poll)

    def cancel(self):
        self._stopped.set()

def _cancel_auto_timer():
    global _auto_timer
    if _auto_timer and _auto_timer.is_alive():
        _auto_timer.cancel()
        log("Auto-logout timer cancelled")
    _auto_timer = None

def _start_auto_timer(callback, shift_start=None):
    """GRC fix (2026-09-15): base the 11h AUTO_LOGOUT timer on the real shift start
    (from the server, when known) instead of always starting a fresh 11h countdown
    from process start -- otherwise a Windows Update restart resets the timer and
    silently extends the effective auto-logout point by the restart's downtime."""
    global _auto_timer
    _cancel_auto_timer()
    now = datetime.now()
    deadline = (shift_start or now) + timedelta(seconds=AUTO_LOGOUT_SECONDS)
    remaining = max(0, (deadline - now).total_seconds())
    _auto_timer = _WallClockDeadline(deadline, callback)
    _auto_timer.start()
    log(f"Auto-logout timer started (remaining={remaining:.0f}s, deadline={deadline}, "
        f"shift_start={shift_start}, wall-clock poll={AUTO_LOGOUT_POLL_SECONDS}s)")

def get_shift_status():
    """GRC fix (2026-09-15): ask the server whether this username already has an open
    shift today (used at startup to resume Phase2 instead of showing Phase1 again,
    and to base the AUTO_LOGOUT timer on the real shift start). Returns a dict with
    keys open/status/shift_start, or None if the server could not be reached."""
    try:
        d = NGT.shift_status(USERNAME)
        if d is not None:
            if d.get("shift_start"):
                d["shift_start"] = datetime.fromisoformat(d["shift_start"])
            return d
        log(f"shift-status: no response for username={USERNAME}")
    except Exception as e:
        log(f"shift-status error: {e}")
    return None

class Phase1Kiosk:
    def __init__(self, on_shift_callback):
        self.root = tk.Tk()
        self.on_shift_callback = on_shift_callback
        self._clock_after    = None
        self._feedback_after = None
        self._action_after   = None
        self._shift_start_now = None
        self._setup_window()
        self._build_ui()
        self._bind_exit()
        self._start_clock()
        is_hol, hol_name = get_today_holiday()
        if is_hol:
            self.holiday_lbl.config(
                text=f"  {t('holiday_banner').format(name=hol_name)}  ",
                pady=8,
                bg=tok("st-warn-bg")
            )
            log(f"Holiday banner shown: {hol_name}")
        threading.Thread(target=_startup_identity_thread, daemon=True).start()

    def _setup_window(self):
        r = self.root
        r.title(t("window_title")); r.configure(bg=BG_COLOR)
        r.attributes("-fullscreen", True); r.attributes("-topmost", True)
        r.overrideredirect(True); r.protocol("WM_DELETE_WINDOW", lambda: None)
        r.focus_force()
        r.report_callback_exception = _tk_report_error

    def _build_ui(self):
        r = self.root
        sw = r.winfo_screenwidth(); sh = r.winfo_screenheight()
        rail_width = 248
        rail = tk.Frame(r, bg=tok("nav-surface"), width=rail_width)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)

        def _rail_resize(event):
            if event.widget is not r:
                return  # a toplevel binding also receives child <Configure> events
            width = 248 if event.width >= 1200 else (208 if event.width >= 1000 else 176)
            if getattr(self, "_rail_width", None) == width:
                return
            self._rail_width = width
            rail.configure(width=width)
            for widget in rail_wrapped:
                widget.configure(wraplength=width - 40)
        rail_wrapped = []
        r.bind("<Configure>", _rail_resize)
        brand = tk.Frame(rail, bg=tok("nav-surface"), height=56)
        brand.pack(fill="x")
        brand.pack_propagate(False)
        tk.Label(brand, text=COMPANY_NAME, font=(UI_FONT, -13, "bold"),
                 bg=tok("nav-surface"), fg=tok("nav-ink"), anchor="w"
                 ).pack(fill="both", expand=True, padx=20)
        tk.Frame(rail, bg=tok("nav-border"), height=1).pack(fill="x")
        identity = tk.Frame(rail, bg=tok("nav-surface"))
        identity.pack(fill="x", padx=20, pady=24)
        user_lbl = tk.Label(identity, text=USERNAME, font=(MONO_FONT, -14),
                            bg=tok("nav-surface"), fg=tok("nav-ink"), anchor="w",
                            wraplength=208)
        user_lbl.pack(fill="x")
        host_lbl = tk.Label(identity, text=HOSTNAME, font=(MONO_FONT, -12),
                            bg=tok("nav-surface"), fg=tok("nav-muted"), anchor="w",
                            wraplength=208)
        host_lbl.pack(fill="x", pady=(6, 0))
        clock_panel = tk.Frame(rail, bg=tok("nav-surface"))
        clock_panel.pack(side="bottom", fill="x", padx=20, pady=24)
        self.date_lbl = tk.Label(clock_panel, text="", font=(UI_FONT, -12),
                                 bg=tok("nav-surface"), fg=tok("nav-muted"),
                                 anchor="w", justify="left", wraplength=208)
        self.date_lbl.pack(fill="x", pady=(8, 0))
        rail_wrapped.extend([user_lbl, host_lbl, self.date_lbl])

        column = tk.Frame(r, bg=BG_COLOR)
        column.pack(side="left", fill="both", expand=True)
        topbar = tk.Frame(column, bg=tok("surface-raised"), height=56)
        topbar.pack(fill="x")
        topbar.pack_propagate(False)
        tk.Label(topbar, text=t("window_title"), font=(UI_FONT, -16, "bold"),
                 bg=tok("surface-raised"), fg=TEXT_COLOR, anchor="w"
                 ).pack(fill="both", expand=True, padx=24)
        tk.Frame(column, bg=tok("border-subtle"), height=1).pack(fill="x")
        credit_lbl = tk.Label(column, text=t("credit_line"), font=(UI_FONT, -11),
                              bg=tok("surface-sunken"), fg=tok("text-tertiary"), anchor="w",
                              justify="left", wraplength=240, padx=24, pady=4)
        credit_lbl.pack(fill="x")
        page = tk.Frame(column, bg=BG_COLOR, padx=24, pady=24)
        page.pack(fill="both", expand=True)
        hdr = tk.Frame(page, bg=BG_COLOR)
        hdr.pack(fill="x")
        title_lbl = tk.Label(hdr, text=t("subtitle"), font=(UI_FONT, -24, "bold"),
                             bg=BG_COLOR, fg=TEXT_COLOR, anchor="w",
                             wraplength=240, justify="left")
        title_lbl.pack(fill="x")
        self.holiday_lbl = tk.Label(hdr, text="", font=(UI_FONT, -13),
                                    bg=BG_COLOR, fg=tok("st-warn-fg"), padx=16, pady=0,
                                    anchor="w", wraplength=208)
        self.holiday_lbl.pack(fill="x", pady=(12, 0))
        hdr.update_idletasks()
        hdr_h = hdr.winfo_reqheight()
        bh = 124
        by = hdr_h + 40
        if by + bh + 60 > sh:
            log(f"LAYOUT: hdr={hdr_h} by={by} bh={bh} sh={sh} — ne staje")
        actions = tk.Frame(page, bg=BG_COLOR, height=bh)
        actions.pack(fill="x", expand=True, pady=(20, 0))
        cards = []
        for i, (label_key, color, style, status) in enumerate([
            ("btn_on_shift",   BTN_ON,    "good",    "ON_SHIFT"),
            ("btn_sick_leave", BTN_SICK,  "warning", "SICK_LEAVE"),
            ("btn_pause",      BTN_PAUSE, "neutral", "PAUSE"),
            ("btn_emergency",  BTN_EMERG, "danger",  "EMERGENCY"),
        ]):
            # width=1 so a long label never widens the column: the grid splits the
            # real width evenly and the label wraps instead of overflowing the screen.
            card = tk.Frame(actions, bg=tok("surface-raised"), width=1, height=bh,
                            highlightthickness=1, highlightbackground=tok("border-subtle"))
            card.grid_propagate(False)
            card.pack_propagate(False)
            tk.Frame(card, bg=color, height=3).pack(fill="x")
            button = _pulse_button(card, t(label_key), lambda s=status: self._on_button(s),
                                   style=style, wraplength=96)
            button.configure(font=(UI_FONT, -15, "bold"))
            button.pack(fill="both", expand=True, padx=12, pady=12)
            cards.append((card, button))
        # Re-flow from the real widget width, not from the reported screen size:
        # with Windows display scaling the window is narrower than winfo_screenwidth().
        def _reflow(event):
            if event.widget is not actions:
                return
            columns = 4 if event.width >= 760 else 2
            width = max(96, (event.width - (columns - 1) * 12) // columns)
            if getattr(self, "_action_layout", None) == (columns, width):
                return  # idempotent: re-gridding fires <Configure> again
            self._action_layout = (columns, width)
            card_h = 208 if columns == 4 else 132
            for index, (card, button) in enumerate(cards):
                row, col = index // columns, index % columns
                card.configure(height=card_h)
                card.grid(row=row, column=col, sticky="nsew",
                          padx=(0 if col == 0 else 6, 0 if col == columns - 1 else 6),
                          pady=(0 if row == 0 else 12, 0))
                button.configure(wraplength=max(72, width - 64))
            for index in range(4):
                actions.grid_columnconfigure(index, weight=1 if index < columns else 0,
                                             uniform="actions")
            for index in range(2):
                actions.grid_rowconfigure(index, weight=1, minsize=card_h if index * columns < 4 else 0)
            actions.configure(height=card_h if columns == 4 else card_h * 2 + 12)
        actions.bind("<Configure>", _reflow)
        wrapped = [(credit_lbl, 56), (title_lbl, 56), (self.holiday_lbl, 88)]
        self.feedback_lbl = tk.Label(page, text="", font=(UI_FONT, -14), bg=BG_COLOR,
                                     fg=tok("st-good-solid"))
        self.feedback_lbl.pack(fill="x", pady=(8, 0))
        self.queue_lbl = tk.Label(page, text="", font=(UI_FONT, -12), bg=BG_COLOR,
                                  fg=tok("st-warn-fg"), anchor="w",
                                  wraplength=240)
        self.queue_lbl.pack(side="bottom", fill="x", pady=(16, 0))
        wrapped.append((self.queue_lbl, 56))

        def _rewrap(event):
            if event.widget is not column:
                return
            if getattr(self, "_wrap_width", None) == event.width:
                return
            self._wrap_width = event.width
            for widget, padding in wrapped:
                widget.configure(wraplength=max(200, event.width - padding))
        column.bind("<Configure>", _rewrap)
        self.overlay = tk.Frame(r, bg=tok("surface-page"))
        self.overlay.place(x=0, y=0, width=sw, height=sh)
        self.overlay.place_forget()
        tk.Label(self.overlay, text=t("autologout_body"),
                 font=(UI_FONT, -24, "bold"), bg=tok("surface-page"), fg=tok("st-warn-fg"),
                 wraplength=sw-48, justify="center"
        ).place(relx=0.5, rely=0.38, anchor="center")
        self.countdown_lbl = tk.Label(self.overlay, text="",
                                      font=(MONO_FONT, -64, "bold"),
                                      bg=tok("surface-page"), fg=tok("st-warn-solid"))
        self.countdown_lbl.place(relx=0.5, rely=0.65, anchor="center")

    def _start_clock(self):
        def tick():
            if not self.root.winfo_exists():
                self._clock_after = None
                return
            now = datetime.now()
            self.date_lbl.config(text=now.strftime("%A, %d. %B %Y"))
            n = len(queue_load())
            self.queue_lbl.config(text=t("queue_pending").format(n=n) if n else "")
            self._clock_after = self.root.after(1000, tick)
        tick()

    def _on_button(self, status):
        work_location = ""
        wic_center_id = None
        if status == "ON_SHIFT":
            work_location, wic_center_id = _ask_work_location_v2(self.root)
            if work_location is None:
                return
        else:
            title_key, msg_key = _CONFIRM_MAP.get(status, ("confirm_on_shift_title", "confirm_on_shift_message"))
            if not messagebox.askyesno(t(title_key), t(msg_key), parent=self.root):
                return
        note = ""
        if status == "EMERGENCY":
            note = simpledialog.askstring(t("emergency_title"), t("emergency_prompt"), parent=self.root) or ""
        # GRC fix (2026-09-15): capture the ON_SHIFT timestamp so Phase2 can base the
        # AUTO_LOGOUT timer on the real shift start instead of Phase2's own construction time.
        self._shift_start_now = datetime.now() if status == "ON_SHIFT" else None
        ok, state = send_status(status, note, work_location, wic_center_id)
        _FEEDBACK_MAP = {"ok": ("feedback_ok", "st-good-solid"),
                          "queued": ("feedback_queued", "st-warn-solid"),
                          "failed": ("feedback_offline", "st-crit-solid")}
        msg_key, color_key = _FEEDBACK_MAP.get(state, ("feedback_offline", "st-crit-solid"))
        self._show_feedback(t(msg_key), tok(color_key))
        if self._action_after:
            self.root.after_cancel(self._action_after)
        self._action_after = self.root.after(2000, lambda: self._post_action(status))

    def _show_feedback(self, msg, color):
        self.feedback_lbl.config(text=msg, fg=color)
        if self._feedback_after:
            self.root.after_cancel(self._feedback_after)
        def _clear():
            self._feedback_after = None
            if self.root.winfo_exists():
                self.feedback_lbl.config(text="")
        self._feedback_after = self.root.after(3000, _clear)

    def _post_action(self, status):
        if status == "ON_SHIFT":
            log("Phase1 ON_SHIFT: closing fullscreen")
            _unhook()
            self._cancel_all_afters()
            try: self.root.destroy()
            except Exception: pass
            self.on_shift_callback(self._shift_start_now)
        elif status == "SICK_LEAVE":
            _cancel_auto_timer(); log("Phase1 SICK_LEAVE: locking")
            self._exit(); time.sleep(0.5); lock_workstation()
        elif status == "EMERGENCY":
            _cancel_auto_timer(); log("Phase1 EMERGENCY: locking")
            self._exit(); time.sleep(0.5); lock_workstation()

    def trigger_auto_logout(self):
        sw = self.root.winfo_screenwidth(); sh = self.root.winfo_screenheight()
        self.overlay.place(x=0, y=0, width=sw, height=sh)
        self.overlay.lift(); self.root.attributes("-topmost", True)
        remaining = [WARNING_SECONDS]
        def countdown():
            self.countdown_lbl.config(text=str(remaining[0]))
            if remaining[0] <= 0: self._do_auto_logout(); return
            remaining[0] -= 1; self.root.after(1000, countdown)
        countdown()

    def _do_auto_logout(self):
        send_status("AUTO_LOGOUT", "Auto-logout: agent did not sign out")
        self._exit(); time.sleep(0.5); lock_workstation()

    def _cancel_all_afters(self):
        for attr in ("_clock_after", "_feedback_after", "_action_after"):
            after_id = getattr(self, attr, None)
            if after_id:
                try: self.root.after_cancel(after_id)
                except Exception: pass
            setattr(self, attr, None)

    def _bind_exit(self):
        self.root.bind("<Control-Shift-Alt-a>", lambda e: self._supervisor_exit())
        self.root.bind("<Control-Shift-Alt-A>", lambda e: self._supervisor_exit())

    def _supervisor_exit(self):
        # SECURITY: the old client exited silently on Ctrl+Shift+Alt+A -- no
        # status event, so a shift simply stopped being recorded and nothing in
        # the data showed it. The hotkey is KEPT (support needs it) but it is no
        # longer invisible. Delivery failure must never block the exit.
        try:
            sent, sent_state = send_status("OFF", "Supervisor exit (Ctrl+Shift+Alt+A)")
            log(f"Supervisor exit: OFF event state={sent_state}")
        except Exception as e:
            log(f"Supervisor exit: could not send OFF event: {e}")
        _cancel_auto_timer(); self._exit()

    def _exit(self):
        _unhook()
        self._cancel_all_afters()
        try: self.root.destroy()
        except Exception: pass
        sys.exit(0)

    def run(self):
        log(f"Phase1 started: {USERNAME} @ {HOSTNAME}")
        self.root.mainloop()

class Phase2Widget:
    def __init__(self, shift_start=None):
        self.root = tk.Tk()
        self.shift_start = shift_start
        self._shift_start_effective = shift_start or datetime.now()
        self.buttons_visible = True
        self._drag_x = 0
        self._drag_y = 0
        self._drag_moved = False
        self._paused = False
        self.pause_btn = None
        self._clock_after        = None
        self._action_after       = None
        self._reminder_timers    = []
        self._setup_window()
        self._build_ui()
        self._bind_exit()
        self._start_auto_timer()
        self._start_reminder_timers()

    # Compact Phase2 window dimensions (expanded / collapsed / height).
    _W_EXP = 560
    _W_COL = 140
    _H     = 92

    def _setup_window(self):
        r = self.root
        sw = r.winfo_screenwidth(); sh = r.winfo_screenheight()
        W, H = self._W_EXP, self._H
        r.title(t("window_title")); r.configure(bg=tok("surface-raised"))
        # Normal top-level window: taskbar entry + minimize button, no "always on top".
        r.protocol("WM_DELETE_WINDOW", lambda: None)
        r.geometry(f"{W}x{H}+{(sw-W)//2}+{sh-H-40}")
        r.resizable(False, False)
        r.report_callback_exception = _tk_report_error
        self.warn_win = None

    def _build_ui(self):
        r = self.root
        main_frame = tk.Frame(r, bg=tok("surface-raised"),
                              highlightthickness=1, highlightbackground=tok("border-default"))
        main_frame.pack(fill="both", expand=True)
        credit_lbl = tk.Label(main_frame, text=t("credit_line"), bg=tok("surface-sunken"),
                              fg=tok("text-tertiary"), font=(UI_FONT, -8), anchor="w",
                              padx=8, pady=2)
        credit_lbl.grid(row=0, column=0, columnspan=3, sticky="ew")
        main_frame.grid_columnconfigure(0, minsize=128)
        main_frame.grid_columnconfigure(2, weight=1)
        main_frame.grid_rowconfigure(1, weight=1)
        clock_frame = tk.Frame(main_frame, bg=tok("nav-surface"))
        clock_frame.grid(row=1, column=0, sticky="nsew")
        self.clock_time_lbl = tk.Label(clock_frame, text="0h 00m",
            font=(MONO_FONT, -20, "bold"), bg=tok("nav-surface"), fg=tok("nav-ink"), anchor="center", cursor="fleur")
        self.clock_time_lbl.pack(side="top", fill="x", pady=(10,0))
        self.clock_date_lbl = tk.Label(clock_frame, text="",
            font=(UI_FONT, -9), bg=tok("nav-surface"), fg=tok("nav-muted"), anchor="center", cursor="fleur")
        self.clock_date_lbl.pack(side="top", fill="x", pady=(2,8))
        self.update_clock()
        for w in (self.clock_time_lbl, self.clock_date_lbl, clock_frame):
            w.bind("<ButtonPress-1>",   self._drag_start)
            w.bind("<B1-Motion>",       self._drag_motion)
            w.bind("<ButtonRelease-1>", self._drag_release)
        self.separator = tk.Frame(main_frame, bg=tok("nav-border"), width=1)
        self.separator.grid(row=1, column=1, sticky="ns")
        self.btn_frame = tk.Frame(main_frame, bg=tok("surface-raised"))
        self.btn_frame.grid(row=1, column=2, sticky="nsew", padx=6, pady=8)
        for i, (label_key, style, status) in enumerate([
            ("btn_sick_leave_widget", "warning", "SICK_LEAVE"),
            ("btn_emergency_widget",  "danger",  "EMERGENCY"),
            ("btn_pause",             "neutral", "PAUSE"),
            ("btn_off_widget",        "primary", "OFF"),
        ]):
            btn = _pulse_button(self.btn_frame, t(label_key), lambda s=status: self._on_button(s),
                                style=style, wraplength=78)
            btn.configure(font=(UI_FONT, -9), padx=6, pady=3)
            btn.grid(row=0, column=i, padx=(0, 5 if i < 3 else 0), sticky="nsew")
            self.btn_frame.grid_columnconfigure(i, weight=1, uniform="actions")
            self.btn_frame.grid_rowconfigure(0, weight=1)
            if status == "PAUSE":
                self.pause_btn = btn

    def _drag_start(self, event):
        self._drag_x = event.x_root - self.root.winfo_x()
        self._drag_y = event.y_root - self.root.winfo_y()
        self._drag_moved = False

    def _drag_motion(self, event):
        self._drag_moved = True
        x = event.x_root - self._drag_x
        y = event.y_root - self._drag_y
        self.root.geometry(f"+{x}+{y}")

    def _drag_release(self, event):
        if not self._drag_moved:
            self._toggle_buttons()

    def _toggle_buttons(self):
        if self.buttons_visible:
            try:
                self.btn_frame.grid_remove()
                self.separator.grid_remove()
                self.root.geometry(f"{self._W_COL}x{self._H}")
            except Exception as e:
                log(f"TOGGLE ERROR: {e}")
        else:
            try:
                self.separator.grid(row=1, column=1, sticky="ns")
                self.btn_frame.grid(row=1, column=2, sticky="nsew", padx=6, pady=8)
                self.root.geometry(f"{self._W_EXP}x{self._H}")
            except Exception as e:
                log(f"TOGGLE ERROR: {e}")
        self.buttons_visible = not self.buttons_visible

    def update_clock(self):
        if not self.root.winfo_exists():
            self._clock_after = None
            return
        try:
            now = datetime.now()
            elapsed_min = int((now - self._shift_start_effective).total_seconds() // 60)
            elapsed_min = max(0, elapsed_min)
            self.clock_time_lbl.config(text=f"{elapsed_min // 60}h {elapsed_min % 60:02d}m")
            self.clock_date_lbl.config(text=now.strftime("%d.%m.%Y"))
            self._clock_after = self.root.after(60000, self.update_clock)
        except Exception as exc:
            log(f"Clock update failed: {exc}")
            self._clock_after = None

    def _start_auto_timer(self):
        def _trigger():
            if self.root.winfo_exists():
                self.root.after(0, self.trigger_auto_logout)
        _start_auto_timer(_trigger, shift_start=self.shift_start)

    # (seconds since shift start, string key) — 3h, 6h and 8h reminder popups.
    REMINDER_OFFSETS = (
        (3 * 3600, "reminder_3h"),
        (6 * 3600, "reminder_6h"),
        (8 * 3600, "reminder_8h"),
    )

    def _start_reminder_timers(self):
        """Schedule the 3h/6h/8h reminder popups against the real shift start
        (server-provided when known), so they fire once per shift and reminders
        already passed at process start (e.g. after a restart) are not re-shown."""
        base = self.shift_start or datetime.now()
        elapsed = (datetime.now() - base).total_seconds()
        for seconds, key in self.REMINDER_OFFSETS:
            remaining = seconds - elapsed
            if remaining <= 0:
                continue
            timer = threading.Timer(remaining, self._trigger_reminder, args=(key,))
            timer.daemon = True
            timer.start()
            self._reminder_timers.append(timer)
        log(f"Reminder timers scheduled: {[k for _, k in self.REMINDER_OFFSETS]}")

    def _trigger_reminder(self, key):
        if self.root.winfo_exists():
            self.root.after(0, lambda: self._show_reminder(t(key)))

    def _cancel_reminder_timers(self):
        for timer in self._reminder_timers:
            try: timer.cancel()
            except Exception: pass
        self._reminder_timers = []

    def _show_status_toast(self, state):
        """Non-modal, auto-dismissing indicator so a status that is NOT a
        confirmed server success is never silent (urgent fix: the widget used
        to report a broker-queued/unconfirmed event the same as a success)."""
        if state == "ok":
            return
        msg_key, color_key = {
            "queued": ("feedback_queued", "st-warn-solid"),
            "failed": ("feedback_offline", "st-crit-solid"),
        }.get(state, ("feedback_offline", "st-crit-solid"))
        try:
            if not self.root.winfo_exists():
                return
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg=tok(color_key))
            lbl = tk.Label(win, text=t(msg_key), font=(UI_FONT, -10, "bold"),
                           bg=tok(color_key), fg="#FFFFFF", padx=14, pady=8)
            lbl.pack()
            win.update_idletasks()
            rx, ry = self.root.winfo_x(), self.root.winfo_y()
            win.geometry(f"+{rx}+{max(0, ry - win.winfo_height() - 6)}")
            win.after(4000, lambda: win.destroy() if win.winfo_exists() else None)
        except Exception as e:
            log(f"status toast error: {e}")

    def _show_reminder(self, message):
        self._restore_window()
        win = tk.Toplevel(self.root)
        win.title(t("window_title"))
        win.configure(bg=tok("surface-raised"))
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        win.attributes("-topmost", True)
        tk.Label(win, text=message, font=(UI_FONT, -13), bg=tok("surface-raised"),
                 fg=tok("text-primary"), wraplength=340, justify="center",
                 padx=24, pady=18).pack()
        tk.Button(win, text=t("reminder_ok"), command=win.destroy, font=(UI_FONT, -11, "bold"),
                  bg=tok("action-solid"), fg=tok("action-fg"), relief="flat", bd=0,
                  padx=18, pady=6, cursor="hand2").pack(pady=(0, 18))
        win.update_idletasks()
        sw = win.winfo_screenwidth(); sh = win.winfo_screenheight()
        w = win.winfo_width(); h = win.winfo_height()
        win.geometry(f"+{(sw - w) // 2}+{(sh - h) // 2}")
        win.lift(); win.focus_force()

    def _restore_window(self):
        """Bring Phase2 to the foreground, restoring it from the taskbar if minimized."""
        try:
            if self.root.state() == "iconic":
                self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(200, lambda: self.root.attributes("-topmost", False))
        except Exception:
            pass

    def _on_button(self, status):
        if status == "PAUSE":
            if not self._paused:
                title_key, msg_key = _CONFIRM_MAP["PAUSE"]
                if not messagebox.askyesno(t(title_key), t(msg_key), parent=self.root):
                    return
                ok, state = send_status("PAUSE")
                self._paused = True
                if self.pause_btn:
                    self.pause_btn.config(text=t("btn_pause_end"))
                log(f"Phase2 PAUSE state={state}")
                self._show_status_toast(state)
            else:
                title_key, msg_key = _CONFIRM_MAP["PAUSE_END"]
                if not messagebox.askyesno(t(title_key), t(msg_key), parent=self.root):
                    return
                ok, state = send_status("ON_SHIFT")
                self._paused = False
                if self.pause_btn:
                    self.pause_btn.config(text=t("btn_pause"))
                log(f"Phase2 PAUSE_END -> ON_SHIFT state={state}")
                self._show_status_toast(state)
            return
        title_key, msg_key = _CONFIRM_MAP.get(status, ("confirm_off_title", "confirm_off_message"))
        if not messagebox.askyesno(t(title_key), t(msg_key), parent=self.root):
            return
        note = ""
        if status == "EMERGENCY":
            note = simpledialog.askstring(t("emergency_title"), t("emergency_prompt"), parent=self.root) or ""
        _cancel_auto_timer()
        ok, state = send_status(status, note)
        log(f"Phase2 status sent: {status} state={state}")
        self._show_status_toast(state)
        if self._action_after:
            self.root.after_cancel(self._action_after)
        self._action_after = self.root.after(1500, lambda: self._post_action(status))

    def _post_action(self, status):
        if status == "OFF":
            log("Phase2 OFF: logoff"); self._exit(); logoff_windows()
        elif status == "SICK_LEAVE":
            log("Phase2 SICK_LEAVE: locking"); self._exit(); time.sleep(0.5); lock_workstation()
        elif status == "EMERGENCY":
            log("Phase2 EMERGENCY: locking"); self._exit(); time.sleep(0.5); lock_workstation()

    def trigger_auto_logout(self):
        self._restore_window()
        sw = self.root.winfo_screenwidth(); sh = self.root.winfo_screenheight()
        self.warn_win = tk.Toplevel(self.root)
        self.warn_win.overrideredirect(True); self.warn_win.attributes("-topmost", True)
        self.warn_win.configure(bg=tok("surface-page")); self.warn_win.geometry(f"{sw}x{sh}+0+0")
        tk.Label(self.warn_win, text=t("autologout_body"),
                 font=(UI_FONT, -24, "bold"), bg=tok("surface-page"), fg=tok("st-warn-fg"),
                 wraplength=sw-48, justify="center"
        ).place(relx=0.5, rely=0.38, anchor="center")
        self.countdown_lbl = tk.Label(self.warn_win, text="", font=(MONO_FONT, -64, "bold"),
                                      bg=tok("surface-page"), fg=tok("st-warn-solid"))
        self.countdown_lbl.place(relx=0.5, rely=0.65, anchor="center")
        remaining = [WARNING_SECONDS]
        def countdown():
            self.countdown_lbl.config(text=str(remaining[0]))
            if remaining[0] <= 0: self._do_auto_logout(); return
            remaining[0] -= 1; self.root.after(1000, countdown)
        countdown()

    def _do_auto_logout(self):
        send_status("AUTO_LOGOUT", "Auto-logout: agent did not sign out")
        self._exit(); time.sleep(0.5); lock_workstation()

    def _cancel_all_afters(self):
        for attr in ("_clock_after", "_action_after"):
            after_id = getattr(self, attr, None)
            if after_id:
                try: self.root.after_cancel(after_id)
                except Exception: pass
            setattr(self, attr, None)
        self._cancel_reminder_timers()

    def _bind_exit(self):
        self.root.bind("<Control-Shift-Alt-a>", lambda e: self._supervisor_exit())
        self.root.bind("<Control-Shift-Alt-A>", lambda e: self._supervisor_exit())

    def _supervisor_exit(self):
        # SECURITY: the old client exited silently on Ctrl+Shift+Alt+A -- no
        # status event, so a shift simply stopped being recorded and nothing in
        # the data showed it. The hotkey is KEPT (support needs it) but it is no
        # longer invisible. Delivery failure must never block the exit.
        try:
            sent, sent_state = send_status("OFF", "Supervisor exit (Ctrl+Shift+Alt+A)")
            log(f"Supervisor exit: OFF event state={sent_state}")
        except Exception as e:
            log(f"Supervisor exit: could not send OFF event: {e}")
        _cancel_auto_timer(); self._exit()

    def _exit(self):
        _unhook()
        self._cancel_all_afters()
        try: self.root.destroy()
        except Exception: pass
        sys.exit(0)

    def run(self):
        log(f"Phase2 widget started: {USERNAME} @ {HOSTNAME}")
        self.root.mainloop()

def start_phase2(shift_start=None):
    Phase2Widget(shift_start=shift_start).run()

if __name__ == "__main__":
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "ShiftKioskNGMutex_v3")
    if ctypes.windll.kernel32.GetLastError() == 183:
        log("Already running"); sys.exit(0)
    log(f"Kiosk {NGT.CLIENT_VERSION} started: {USERNAME} @ {HOSTNAME}; log={LOG_FILE}")
    # GRC fix (2026-09-15): check the server for an already-open shift for this agent
    # today before showing Phase1. This is what makes the kiosk resume Phase2 (instead
    # of showing the ON_SHIFT/etc. buttons again and writing a duplicate ON_SHIFT) after
    # a Windows Update restart where an open shift already exists server-side.
    status = get_shift_status()
    if status and status.get("open"):
        log(f"Startup: open shift found server-side (status={status.get('status')}, "
            f"shift_start={status.get('shift_start')}); resuming Phase2 without new ON_SHIFT")
        start_phase2(shift_start=status.get("shift_start"))
    else:
        Phase1Kiosk(on_shift_callback=start_phase2).run()
