import sys
import os
import pathlib

# Everything — including argv access and all imports — runs inside one
# try/except so that any unhandled exception still writes a readable FAIL
# line before the process exits.  Under pythonw.exe there is no console;
# this is the only way to surface crashes.
result_path = None
try:
    result_path = pathlib.Path(sys.argv[1])
    kiosk_dir   = sys.argv[2]

    # Write a non-empty sentinel immediately.  Any subsequent crash will
    # leave this text in the file rather than 0 bytes, so the installer
    # can distinguish a crashed check from a real FAIL.
    result_path.write_text("FAIL: self-check started but did not complete")

    # Guard: reject an interpreter living in any user profile.
    # The task fires as BUILTIN\Users (agent); C:\Users\<admin>\...\pythonw.exe
    # is not accessible to the agent's Windows session.
    interp = os.path.abspath(sys.executable)
    if '\\users\\' in interp.lower():
        result_path.write_text(
            f"FAIL: interpreter at {interp} is in a user-profile path.\n"
            f"The task runs as BUILTIN\\Users (agent). "
            f"Fix: uninstall per-user Python 3.12 and re-run the installer."
        )
        sys.exit(0)

    # Insert vendor directory so self-check uses the same resolution path as
    # the running app.
    vendor_dir = pathlib.Path(kiosk_dir).parent / "vendor"
    if vendor_dir.exists():
        sys.path.insert(0, str(vendor_dir))

    import requests
    import urllib3
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root.update_idletasks()
    root.destroy()
    sys.path.insert(0, kiosk_dir)
    from theme import tok

    req_file = os.path.abspath(requests.__file__)
    if '\\users\\' in req_file.lower():
        result_path.write_text(
            f"FAIL: requests at {req_file} is in a user profile path.\n"
            f"Packages installed per-user are invisible to agents on other accounts.\n"
            f"Fix: re-run the installer to populate C:\\ShiftKiosk\\vendor."
        )
    else:
        # ACL readability probe: open a file inside the vendor tree.
        # Using subprocess (e.g. icacls) is unsafe under pythonw.exe: the
        # parent has no console handles, so child-process creation can fail
        # or leave the result file empty mid-write.  A direct open() avoids
        # all subprocess machinery and directly tests what the agent import
        # needs to succeed.
        try:
            with open(req_file, 'rb'):
                pass
        except PermissionError as pe:
            result_path.write_text(
                f"FAIL: PermissionError reading {req_file}.\n"
                f"BUILTIN\\Users likely lacks RX on C:\\ShiftKiosk\\vendor.\n"
                f"Fix: icacls \"C:\\ShiftKiosk\" /grant \"*S-1-5-32-545:(OI)(CI)RX\" /T\n"
                f"Detail: {pe}"
            )
            sys.exit(0)
        result_path.write_text(f"PASS: requests={req_file}")

except Exception as e:
    if result_path is not None:
        try:
            result_path.write_text(f"FAIL: {type(e).__name__}: {e}")
        except Exception:
            pass
