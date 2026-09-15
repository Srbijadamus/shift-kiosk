"""
kiosk_selfcheck.py — ShiftKiosk installer self-check (v2.1)
Infosys - E.ON

Run under the SAME interpreter that the scheduled task will use
(C:\\Program Files\\Python312\\pythonw.exe), so a passing check means the
agent's actual runtime environment works, not just the admin's.

Usage:
    pythonw.exe kiosk_selfcheck.py <result_file> <kiosk_dir>

Writes a single line to <result_file>:
    PASS
  or
    FAIL: <reason>

Never raises — every failure path is caught and written to the result file,
so the caller (install_kiosk.bat / Deploy-Application.ps1) can read a
deterministic result even if this script itself is run headless (pythonw.exe
has no console to show a traceback on).
"""
import sys
import os

VENDOR_DIR = r"C:\ShiftKiosk\vendor"


def write_result(path, text):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        # Nothing more we can do — no console under pythonw.exe.
        pass


def main():
    if len(sys.argv) < 3:
        # Best-effort: still try to leave a result file if a path was given.
        if len(sys.argv) == 2:
            write_result(sys.argv[1], "FAIL: missing kiosk_dir argument")
        return

    result_file = sys.argv[1]
    kiosk_dir = sys.argv[2]

    # Vendor packages take priority — mirrors how main_kiosk.py resolves deps.
    if VENDOR_DIR not in sys.path:
        sys.path.insert(0, VENDOR_DIR)
    if kiosk_dir not in sys.path:
        sys.path.insert(0, kiosk_dir)

    # 1) requests / urllib3 — and confirm they resolve from vendor, not a
    #    per-user site-packages directory (which the agent account can't read).
    try:
        import requests  # noqa: F401
        import urllib3  # noqa: F401

        req_path = os.path.normpath(requests.__file__)
        if req_path.lower().startswith(os.path.normpath(os.path.join(os.environ.get("USERPROFILE", "@@none@@"), "")).lower()):
            write_result(result_file, f"FAIL: requests at {req_path} is in a user profile path")
            return
        if "\\Users\\" in req_path and VENDOR_DIR.lower() not in req_path.lower():
            write_result(result_file, f"FAIL: requests at {req_path} is in a user profile path")
            return
    except ImportError as e:
        write_result(result_file, f"FAIL: {e}")
        return

    # 2) tkinter — create and immediately destroy a root window. This is the
    #    real-world failure mode when Python was installed without Include_tcltk=1.
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.destroy()
    except Exception as e:
        write_result(result_file, f"FAIL: {e}")
        return

    # 3) theme.py — must be importable from the installed kiosk directory.
    try:
        import theme  # noqa: F401

        if not hasattr(theme, "tok"):
            write_result(result_file, "FAIL: theme module missing tok()")
            return
    except ImportError as e:
        write_result(result_file, f"FAIL: {e}")
        return

    write_result(result_file, "PASS")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # last-resort safety net — never crash silently
        if len(sys.argv) >= 2:
            write_result(sys.argv[1], f"FAIL: unexpected error: {e}")
