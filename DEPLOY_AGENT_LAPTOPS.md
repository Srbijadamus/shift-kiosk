# ShiftKiosk — Agent Laptop Rollout (TeamViewer)

**Applies to:** `deploy/install_kiosk.bat` v2.1 — installs the kiosk client on one agent laptop at a time over TeamViewer.  
**Installer is idempotent** — running it twice on the same laptop is safe; the scheduled task is replaced, not duplicated.

---

## B1 — Preconditions checklist (verify before starting)

| # | Check | How to verify |
|---|-------|---------------|
| 1 | **Admin rights on target laptop** | You must be able to run commands as Administrator. Confirm via TeamViewer → run `net session` in CMD; if it returns "There are no entries...", admin is present. |
| 2 | **TeamViewer file transfer enabled** | In TeamViewer session: Files & Extras → Open File Transfer. If it opens, transfer works. Do this before touching anything else. |
| 3 | **Agent is logged in** | The ShiftKiosk task fires `AtLogOn` for `BUILTIN\Users`. The agent's Windows session must exist so you can confirm the kiosk appears at the end. If the agent is not logged in, install still completes but the live test (step 9) requires them to log in. |
| 4 | **Bundled Python installer present** | Both installers auto-install Python 3.12 from `Files\python-3.12.10-amd64.exe` if not already present. Python is installed **machine-wide** (`InstallAllUsers=1`) to `C:\Program Files\Python312` — readable and executable by every user account, not just the installing admin. **If Python 3.12 is already installed per-user on this laptop, the installer detects this and fails loudly before registering the task** (see Step 3 Common fixes). Confirm the file is in the package. |
| 5 | **`C:\ShiftKiosk\kiosk\` writable** | Run `mkdir C:\ShiftKiosk\kiosk 2>nul`. Folder either already exists or is created. If "Access denied" → you don't have admin. |
| 6 | **Tunnel reachable from target laptop** | Run `curl -sk https://ssr7tm2l-8000.euw.devtunnels.ms/health`. Expect `{"status":"ok"}`. If this fails, the kiosk will start but queue all events offline — acceptable for install, but note it. |
| 7 | **No existing kiosk process running** | `tasklist \| findstr pythonw` — if found, `taskkill /F /IM pythonw.exe`. The installer kills it anyway, but a frozen process can hold the log file. |

---

## B2 — Install steps (exact order)

**UAC prompt: Step 3, once.** Right-click Command Prompt → "Als Administrator ausführen". All commands from Step 3 onwards run in that elevated CMD window.

### Step 1 — Transfer the install folder

In TeamViewer File Transfer, create the folder `C:\Users\<KID>\Downloads\KIOSK` on the agent laptop (where `<KID>` is the agent's Windows login) and copy these files into it:

```
KIOSK\
  install_kiosk.bat
  Files\
    main_kiosk.py
    theme.py
    config.ini
    kiosk_selfcheck.py
    python-3.12.10-amd64.exe
```

**Do not place the folder on a OneDrive-synced Desktop** — OneDrive silently restores stale bytes; a corrupted copy is indistinguishable from a fresh one by name alone.  
**Do not use `C:\ShiftKiosk_Deploy`** — that path is from an obsolete procedure.  
`Deploy-Application.ps1` and `SupportFiles\` are not needed and should not be transferred.

`C:\ShiftKiosk\vendor\` is **not** in the transfer — the installer creates it at runtime via `pip install --target`. Do not copy vendor manually.

#### Expected kiosk files — WorkForce Pulse package, 2026-09-16

The prepared `deploy\Files\` and `KIOSK_PACKAGE\Files\` copies have these exact sizes and SHA-256 values:

| File | Size (bytes) | SHA-256 |
|---|---:|---|
| `main_kiosk.py` | 60115 | `92a66fe917bb26907aaef41a7cb374a6af4e9c643373bd21a63d5ee64470663b` |
| `theme.py` | 2819 | `01e588b79b98c4d7612e4907587ed755ea3d6aa426f8ab2ea5a39feefd6da8f1` |

Verify the transferred files in PowerShell before running the installer:

```powershell
Get-Item "C:\Users\<KID>\Downloads\KIOSK\Files\main_kiosk.py", "C:\Users\<KID>\Downloads\KIOSK\Files\theme.py" |
    Select-Object Name, Length
Get-FileHash "C:\Users\<KID>\Downloads\KIOSK\Files\main_kiosk.py", "C:\Users\<KID>\Downloads\KIOSK\Files\theme.py" -Algorithm SHA256
```

After installation, repeat the checks against `C:\ShiftKiosk\kiosk\main_kiosk.py` and `C:\ShiftKiosk\kiosk\theme.py`.
These checksums describe the prepared files' raw bytes; editor or Git checkout line-ending conversion changes them. Transfer the verified package copies without rewriting them.
The existing `ShiftKiosk_Install_T31561.zip` has **not** been rebuilt with this package; do not use that ZIP for this version.

The desktop UI now uses the WorkForce Pulse dashboard's colors, fonts and visual structure. All existing buttons and DE/EN texts remain.
The Phase1 action cards use the dashboard's KPI card pattern (dark card, coloured top border) with solid status-coloured buttons: green **Start Shift**, amber sick leave, neutral pause, red emergency.
The Phase1 layout is derived from the real window width at runtime, so all four cards stay fully visible at 1366, 1024 and 800 px and on displays with Windows scaling; below roughly 760 px of content width the cards re-flow into two rows.
At startup, if `/api/shift-status` confirms an **open shift**, the agent goes directly to the **Phase2 widget**, without another ON_SHIFT event; the auto-logout timer uses the recorded shift start.
With no open shift, or if the startup status lookup fails, the kiosk shows Phase1.

### Step 2 — Clean any previous Python install (skip if first-time install)

A prior per-user Python install can leave the `py` launcher pointing at a deleted path. Symptom: the installer prints `"Unable to create process using 'C:\Users\LAPSADMIN\...\python.exe'"`. Uninstalling Python alone is not enough — the launcher registry entries must also be removed.

In an elevated PowerShell (Start → type `powershell` → right-click → "Als Administrator ausführen"):

```powershell
Remove-Item "$env:LOCALAPPDATA\py.ini" -Force -ErrorAction SilentlyContinue
Remove-Item "C:\Windows\py.ini" -Force -ErrorAction SilentlyContinue
Get-ChildItem "HKCU:\Software\Python" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
Get-ChildItem "HKLM:\Software\Python" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
Get-ChildItem "HKLM:\Software\WOW6432Node\Python" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
```

Verify the launcher is clean:

```cmd
py -3.12 --version
```

Expected: `No installed Python found!` or `Python was not found`. If it still resolves to a path under `C:\Users\`, stop and uninstall that Python entry from Settings → Apps before continuing.

### Step 3 — Run the installer

Open an elevated CMD: right-click Command Prompt → "Als Administrator ausführen". Then:

```cmd
"C:\Users\<KID>\Downloads\KIOSK\install_kiosk.bat"
```

Replace `<KID>` with the agent's Windows login.

The installer prints progress for all 6 steps and **exits automatically on the success path** (no "press any key"). If it stalls beyond 90 seconds, read the on-screen ERROR message — it will auto-close in 30 seconds.

**Step 1 must show:**
```
  Python   : C:\Program Files\Python312\python.exe
  Pythonw  : C:\Program Files\Python312\pythonw.exe
```

**If Step 1 shows a path under `C:\Users\`, STOP.** The Python install is per-user and unusable by the agent. Close the installer, follow Step 2 above to clean the launcher entries, then re-run.

Full expected output (all 6 steps):

```
=============================================================
  ShiftKiosk Agent Installer
  Infosys E.ON | GSD Kiosk Client
  Computer : <COMPUTERNAME>
  User     : <USERNAME>
=============================================================

[1/6] Checking Python 3.12...
  OK -- Python 3.12.x
  Python   : C:\Program Files\Python312\python.exe
  Pythonw  : C:\Program Files\Python312\pythonw.exe

[2/6] Installing Python packages to C:\ShiftKiosk\vendor...
  OK -- requests installed to C:\ShiftKiosk\vendor

[3/6] Creating C:\ShiftKiosk\kiosk ...
  OK

[4/6] Copying files and applying ACL grant...
  Copied: main_kiosk.py, theme.py, config.ini
  Granting BUILTIN\Users (S-1-5-32-545) RX on C:\ShiftKiosk...
  Successfully processed X files; Failed processing 0 files.
  OK -- main_kiosk.py, theme.py, config.ini + ACL grant applied

[5/6] Registering scheduled task...
  OK -- task ShiftKiosk registered (BUILTIN\Users, at logon, RunLevel Highest)

[6/6] Self-check (running under C:\Program Files\Python312\pythonw.exe)...
  OK -- requests, urllib3, tkinter, and theme verified under C:\Program Files\Python312\pythonw.exe
=============================================================
  INSTALLATION COMPLETE
  ...
  Files installed:
    C:\ShiftKiosk\kiosk\main_kiosk.py
    C:\ShiftKiosk\kiosk\theme.py
    C:\ShiftKiosk\kiosk\config.ini
    C:\Users\Public\Desktop\ShiftKiosk.lnk  (desktop shortcut)
  ...
  The kiosk will start automatically on the next login.
=============================================================
```

Common fixes:
- `FAIL: No module named 'requests'` → vendor directory missing or empty. Re-run the installer; step [2/6] will re-populate `C:\ShiftKiosk\vendor`. Or manually: `"C:\Program Files\Python312\python.exe" -m pip install requests --target "C:\ShiftKiosk\vendor" --upgrade`
- `FAIL: requests at C:\Users\... is in a user profile path` → requests resolved from a per-user install, not vendor. Re-run the installer to populate `C:\ShiftKiosk\vendor`, which takes priority via `sys.path`.
- `FAIL: No module named '_tkinter'` → Python was installed without `Include_tcltk=1`. Reinstall from `Files\python-3.12.10-amd64.exe` with default settings.
- `FAIL: No module named 'theme'` → `theme.py` is missing from `C:\ShiftKiosk\kiosk`. Re-run the installer (step [4/6] copies it).
- `ERROR: Python resolved to a user-profile path: C:\Users\...` → Python 3.12 was already installed per-user on this laptop before the installer ran, and `py -3.12` resolved to that copy. The task was **not** registered. Fix: uninstall Python 3.12 from Settings → Apps, remove launcher registry entries (Step 2 above), then re-run the installer.
- `FAIL: interpreter at C:\Users\...` → same as above.
- `FAIL: No BUILTIN\Users (S-1-5-32-545) ACE on C:\ShiftKiosk\vendor` → icacls grant failed silently; proceed to Step 4.

### Step 4 — Grant read access to the agent (MANDATORY)

**This step is required on every install.** The installer's own icacls grant covers the install-time files, but may not be sufficient on all corporate configurations. Run this as admin in the same elevated CMD:

```cmd
icacls "C:\ShiftKiosk" /grant "*S-1-5-32-545:(OI)(CI)RX" /T
```

Use the SID (`*S-1-5-32-545`), not `"BUILTIN\Users"` — on German Windows that group is named `"Benutzer"` and the named form fails silently.

**Verify as the AGENT account** (not as admin — admin can read everything):

```cmd
"C:\Program Files\Python312\python.exe" -c "import sys; sys.path.insert(0,r'C:\ShiftKiosk\vendor'); import requests; print(requests.__file__)"
```

Expected output:
```
C:\ShiftKiosk\vendor\requests\__init__.py
```

If this command is run from the admin session the result is always correct; run it in the agent's session or ask the agent to run it if possible. A missing ACE produces:
```
PermissionError: [Errno 13] Permission denied: 'C:\ShiftKiosk\vendor\requests\__init__.py'
```
which causes `Letztes Ergebnis: 1` at logon with no kiosk on screen and no log file created.

### Step 5 — Verify the task action

In the same elevated CMD:

```cmd
schtasks /Query /TN "ShiftKiosk" /FO LIST /V | findstr /i "Auszuführende"
```

Expected (German Windows):
```
Auszuführende Aufgabe:   C:\Program Files\Python312\pythonw.exe "C:\ShiftKiosk\kiosk\main_kiosk.py"
```

The executable **must be `pythonw.exe`**, not `python.exe` or `cmd.exe`. If it shows `python.exe` or a path under `C:\Users\`, the installer ran an old version — transfer updated files and re-run.

**Note on `schtasks /Change` and `Register-ScheduledTask`:** On corporate machines these commands may fail with `0x80070005 (Access denied)` even from an elevated CMD. This is a policy restriction. The working path is always to let `install_kiosk.bat` create the task fresh (`/F` replaces an existing task). Do not attempt to modify the task manually.

### Step 6 — Test as the agent

In the elevated CMD, run the kiosk directly to confirm it starts:

```cmd
"C:\Program Files\Python312\pythonw.exe" "C:\ShiftKiosk\kiosk\main_kiosk.py"
```

The kiosk appears with no console: Phase1 fullscreen when there is no open shift, or directly as the Phase2 widget when the server confirms an open shift for the current Windows user. Check the matching startup log below. An elevated admin launch checks the admin's identity, not the agent's; the agent logoff/logon test in Step 7 verifies the agent's resume behavior.

**Note:** `schtasks /Run /TN "ShiftKiosk"` returns `"Zugriff verweigert"` (Access denied) when run by a non-admin agent. This is **expected and does not indicate a broken install** — the task is configured for `BUILTIN\Users` with `RunLevel Highest`, which cannot be triggered manually by a non-privileged account. The task fires correctly at logon.

### Step 7 — Final test (logoff / logon cycle)

Ask the agent to log off Windows (`Start → Account → Sign out`) and log back in. Wait 70 seconds (the task has a 1-minute `AtLogOn` delay).

**`AtLogOn` is not retroactive** — it does not fire for a session that is already open. A reconnect by the admin account does not trigger the task. The agent must perform a full sign-out and sign-in.

After logon, check:

```cmd
type C:\ShiftKiosk\kiosk\kiosk.log
```

See Section B5 for what to look for.

---

## B3 — Non-interactive confirmation

`install_kiosk.bat` **runs to completion with no interactive prompt on the success path.**  
Error paths display the error message and auto-close after 30 seconds — no keypress required.  
Over a remote session, a completed installer and a stalled one look the same. Use this rule:  
**If the CMD window is still open after 90 seconds on a clean machine, it has hit an error** — read the on-screen ERROR message. It will close on its own within 30 seconds.

**Alternative:** `Deploy-Application.ps1` performs 7 steps (includes a registry write) and self-elevates from a non-elevated PowerShell. It has **not** completed successfully on a corporate E.ON laptop; use `install_kiosk.bat` for all deployments.

---

## B4 — Reboot / re-login notes and observed behaviour

The `ShiftKiosk` task is configured:
- **Trigger:** AtLogOn
- **Principal:** `BUILTIN\Users` (S-1-5-32-545) — fires for every user who logs in
- **Delay:** 1 minute after logon

**The task fires when the AGENT logs in, not when your admin session reconnects.**  
If you reconnect as a separate admin account, you will not see the kiosk. The agent must log out and back in.

**Reboot is not required for the install to take effect**, but a logoff/logon cycle is the cleanest live test.

To perform a live test:
1. Ask the agent to log out of Windows (`Start → Account → Sign out`).
2. Wait for them to log back in.
3. After ~60 seconds the kiosk appears: directly in Phase2 if the server confirms an open shift for the agent, otherwise in Phase1 fullscreen.
4. Confirm via TeamViewer that the kiosk window is visible and the clock is ticking.

**"Dieser Computer ist nicht im System registriert"** — this is **not an install error**. It means the kiosk reached the server and the agent's Windows account is not in the `agents` table. Every component is working correctly at this point. Fix: add the agent's `windows_username` to the agents table via the dashboard (Import/Admin tab).

**"Letztes Ergebnis: 1" in Task Scheduler** — this may be from a task run that predates the current install (e.g., a failed attempt from the old per-user Python). Always check the **"Letzte Laufzeit"** (Last Run Time) field against the install time before treating it as a current failure. If "Letzte Laufzeit" is before the current install completed, the result is stale; do the logoff/logon test in Step 7 to get a fresh run.

**`schtasks /Change` and `Register-ScheduledTask` returning `0x80070005`** — corporate policy may refuse task modification commands even from an elevated CMD. This is expected. The working path is always to run `install_kiosk.bat` which uses `/F` to replace the task cleanly. Never attempt to modify the registered task by hand.

---

## B5 — Verification via log file

The log is the only output channel under `pythonw.exe` (no console). All startup output, errors, and events go here:

```
C:\ShiftKiosk\kiosk\kiosk.log
```

**Healthy Phase1 start (no open shift) — look for these lines; background-thread order can vary:**

```
2026-xx-xx HH:MM:SS Kiosk v2.1.1 started: <username> @ <hostname>
2026-xx-xx HH:MM:SS Phase1 started: <username> @ <hostname>
2026-xx-xx HH:MM:SS [hook] Key hook installed — Win/Alt+F4/Alt+Tab blocked (Phase1 active)
2026-xx-xx HH:MM:SS Identity resolved: <username> -> agent_id=<N>
```

All four lines within 10 seconds of each other means the app started, Tk initialized correctly, the keyboard hook is active, and the server is reachable.

**Open-shift resume — Phase2 is expected instead of Phase1:**

```text
2026-xx-xx HH:MM:SS Kiosk v2.1.1 started: <username> @ <hostname>
2026-xx-xx HH:MM:SS Startup: open shift found server-side (status=<status>, shift_start=<start>); resuming Phase2 without new ON_SHIFT
2026-xx-xx HH:MM:SS Auto-logout timer started (remaining=<seconds>s, shift_start=<start>)
2026-xx-xx HH:MM:SS Phase2 widget started: <username> @ <hostname>
```

Do not require a new check-in or a `Phase1 started` line for this path. Confirm the existing shift remains open and no duplicate ON_SHIFT event was created by startup.

**Hook lifecycle — what to look for when an agent reports Win key issues:**

At the ON_SHIFT transition the hook must be released before Phase2 starts:
```
2026-xx-xx HH:MM:SS Phase1 ON_SHIFT: closing fullscreen
2026-xx-xx HH:MM:SS [hook] Key hook released — Win key restored
2026-xx-xx HH:MM:SS Phase2 widget started: <username> @ <hostname>
```

If `[hook] Key hook released` is absent between those two lines, the hook leaked — deploy the updated `main_kiosk.py` (v2.1.1 fix). For all other Phase1 exits (SICK_LEAVE, EMERGENCY, supervisor shortcut, auto-logout) the release log appears as part of `_exit()`; check that it precedes the lock/logoff action.

**Agent symptom: "Windows key stopped working during shift"** — the hook leaked from Phase1 into Phase2. Confirm from `kiosk.log`: check the ON_SHIFT transition block above. If `[hook] Key hook released` is missing, the agent is running the old build. Push the updated `deploy/Files/main_kiosk.py` and re-run the installer.

**Acceptable variant (server unreachable at startup — offline queuing active):**

```
2026-xx-xx HH:MM:SS Kiosk v2.1.1 started: <username> @ <hostname>
2026-xx-xx HH:MM:SS Phase1 started: <username> @ <hostname>
2026-xx-xx HH:MM:SS Identity resolution error: ...
2026-xx-xx HH:MM:SS Identity lookup attempt 1 failed, retrying in 5s...
```

This means Tk is working but the tunnel is down. The kiosk still runs; events queue locally.

**Failure signatures:**

| Log line | Meaning | Fix |
|----------|---------|-----|
| `PermissionError: [Errno 13] Permission denied: 'C:\ShiftKiosk\vendor\requests\__init__.py'` | `icacls` grant silently failed during install — most likely because `"BUILTIN\Users"` was not recognized on German Windows (group is `BUILTIN\Benutzer`). The vendor files exist but are unreadable by the agent's account. | Run as admin on the agent laptop: `icacls "C:\ShiftKiosk" /grant "*S-1-5-32-545:(OI)(CI)RX" /T` — then re-run the installer so the new self-check confirms the ACE. |
| File has only `[BOOT]` line, then `ModuleNotFoundError: No module named 'requests'` | `C:\ShiftKiosk\vendor` missing or empty — crash at import time | Re-run installer (Step 3 populates vendor). Or manually: `<python_path> -m pip install requests --target "C:\ShiftKiosk\vendor" --upgrade` |
| `[BOOT] WARNING: vendor dir missing at C:\ShiftKiosk\vendor` | Vendor directory not created — installer did not complete step [2/6] | Re-run installer from elevated CMD |
| File is empty after 90 seconds (no `[BOOT]` line) | pythonw.exe itself did not start — wrong path in task action | Check task via `schtasks /Query /TN ShiftKiosk /FO LIST /V`; if Task To Run shows wrong path, re-run installer |
| `UNHANDLED EXCEPTION: ModuleNotFoundError` | Package missing (requests, urllib3) — crash after Tk init | Re-run installer; step [2/6] re-populates vendor |
| `UNHANDLED EXCEPTION: _tkinter.TclError` | TCL/TK init failure | See Section A1 below |
| `TK CALLBACK ERROR:` | Non-fatal widget error — log it and report but kiosk continues | Report to developer |
| No log file created at all | pythonw.exe is not launching the script | Check task action via `schtasks /Query` — must show `pythonw.exe` |
| Agent reports Win key dead during shift (Win+V, Win+Tab not working while Phase2 widget is visible) | Keyboard hook leaked from Phase1 into Phase2 — `[hook] Key hook released` line is missing from the ON_SHIFT transition block in `kiosk.log` | Deploy updated `main_kiosk.py` (v2.1.1 fix) via the installer. Confirm by reading the transition block (see Hook lifecycle above). |

**To tail the log in real time (run in a separate CMD window):**

```cmd
powershell -Command "Get-Content 'C:\ShiftKiosk\kiosk\kiosk.log' -Wait -Tail 20"
```

---

## B6 — Fullscreen handling over TeamViewer

Phase1 (`main_kiosk.py`) runs:
- `-fullscreen True` — covers the entire screen
- `-topmost True` — always on top
- `overrideredirect(True)` — no title bar, no taskbar button
- `protocol("WM_DELETE_WINDOW", lambda: None)` — cannot be closed normally
- A low-level keyboard hook blocks `Win`, `Alt+F4`, `Alt+Tab`

**As a result: once Phase1 is active, the agent cannot interact with the desktop. Neither can you via standard TeamViewer mouse/keyboard to the desktop.**

**To exit Phase1 without stopping the kiosk process:**

Use the supervisor exit shortcut (`Ctrl+Shift+Alt+A` — hardcoded in `main_kiosk.py`; the key also appears in `config.ini` but is not read by the code):

Via TeamViewer keyboard pass-through:
1. Click inside the TeamViewer Remote Control window to give it focus.
2. Press `Ctrl+Shift+Alt+A` (all four keys together).
3. Phase1 destroys itself and `sys.exit(0)` is called — the kiosk process exits cleanly.

**If the shortcut does not work** (e.g., TeamViewer intercepts it):
- In your own elevated CMD on the agent laptop: `taskkill /F /IM pythonw.exe`
- This kills the process immediately. The task will restart it at next logon (or manually with `schtasks /Run /TN ShiftKiosk`).

**If Phase2 widget is active** (small floating bar at bottom of screen after agent clicked "Start Shift"):
- Phase2 is NOT fullscreen. You can click around it normally.
- The keyboard hook is NOT active in Phase2 — Win, Win+V, Alt+Tab all work for the agent.
- Press `Ctrl+Shift+Alt+A` on the widget to close it.
- Or `taskkill /F /IM pythonw.exe`.

**Verifying the kiosk is running without triggering it:**

```cmd
tasklist /FI "IMAGENAME eq pythonw.exe" /FO TABLE
```

If `pythonw.exe` appears, the kiosk is running. If the screen looks like a normal desktop but pythonw.exe is listed, Phase2 widget is active (minimised / off-screen).

---

## B7 — TeamViewer session drops mid-install

If the session drops during Steps 1–3:

1. **Reconnect** — TeamViewer reconnects to the same session automatically in most cases.
2. **Determine what completed** by reading the deploy log:
   ```cmd
   type C:\ShiftKiosk\deploy_log.txt
   ```
   `install_kiosk.bat` appends a line on success:
   ```
   <date> <time> | <COMPUTERNAME> | <username> | <pythonw_path> | install_kiosk.bat | SUCCESS
   ```
   `Deploy-Application.ps1` (alternative) writes a more detailed line with per-step codes:
   ```
   2026-xx-xx HH:MM:SS | <COMPUTERNAME> | <username> | <python_path> | S1:OK|S2:OK|S3:OK|S4:OK|S5:OK|S6:OK|S7:OK | SUCCESS
   ```
   If no success line is present, the install did not complete — re-running is safe.
3. **Re-run is safe** — the installer is idempotent. Running `install_kiosk.bat` again:
   - Kills any running kiosk process before registering the task
   - Re-registers the task with `/F` (replaces, does not duplicate)
   - Runs `pip install requests --target C:\ShiftKiosk\vendor --upgrade` (upgrades if newer version available, no-ops if already current)
   - Overwrites `main_kiosk.py`, `theme.py`, and `config.ini` (fresh copy each time)
   - Does NOT overwrite `pending_queue.json` if it already exists (preserves offline-queued events)

---

## B8 — Rollback

To return a laptop to its pre-install state:

### Remove the scheduled task

```cmd
schtasks /Delete /TN "ShiftKiosk" /F
```

### Kill any running kiosk

```cmd
taskkill /F /IM pythonw.exe
```

### Remove desktop shortcut

```cmd
del /F "%PUBLIC%\Desktop\ShiftKiosk.lnk"
```

(`%PUBLIC%` resolves to `C:\Users\Public` — do not hardcode a username.)

### Remove kiosk files (optional — safe to leave)

```cmd
rd /s /q C:\ShiftKiosk\kiosk
```

This removes `main_kiosk.py`, `theme.py`, `config.ini`, `kiosk.log`, and `pending_queue.json`.

### Remove vendor packages (optional — safe to leave)

```cmd
rd /s /q C:\ShiftKiosk\vendor
```

This removes all pip-installed packages (requests, urllib3, certifi, etc.) from the machine-wide vendor directory. Has no effect on any other Python applications because packages were installed to `--target`, not to site-packages.

### Remove registry entry (optional)

```cmd
reg delete "HKLM\SOFTWARE\ShiftKiosk" /f
```

### Python itself

Do NOT uninstall Python — it may be used by other applications on the laptop. Leave it in place.

**Verification rollback is complete:**

```cmd
schtasks /Query /TN "ShiftKiosk" 2>&1
```

Expected: `ERROR: The system cannot find the file specified.`

---

## B9 — Per-laptop install record

Update this table after each laptop is done. Keep it in this file.

| Hostname | Agent name | Date | Installer | Result | Notes |
|----------|------------|------|-----------|--------|-------|
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |
|          |            |      | install_kiosk.bat | | |

---

## A1 reference — TCL/TK environment variables

The original `Deploy-Application.ps1` and `install_kiosk.bat` set `TCL_LIBRARY` and `TK_LIBRARY` via a `cmd.exe` wrapper. **These are no longer needed and have been removed.**

Evidence: running `pythonw.exe main_kiosk.py` with neither variable set produced this log on 2026-09-07:

```
2026-09-07 10:43:39 Kiosk v2.1.1 started: <username> @ <hostname>
2026-09-07 10:43:40 Phase1 started: <username> @ <hostname>
2026-09-07 10:43:40 Identity resolved: <username> -> agent_id=<N>
```

No `TclError`, no `TCL_LIBRARY` error. Python 3.12 with `Include_tcltk=1` resolves TCL/TK paths via `sys.prefix` at import time — no external env vars required. The archive `ShiftKiosk_ARCHIVE_20260729_1632/install.ps1` already demonstrated this: it launched `pythonw.exe` directly with no TCL/TK vars and was the working reference.

**If a laptop ever shows `_tkinter.TclError: Can't find a usable init.tcl` in `kiosk.log`**, the Python installation is corrupt or the TCL files are missing. Fix: reinstall Python 3.12 with `Include_tcltk=1` from the bundled installer in `deploy/Files/python-3.12.10-amd64.exe`.
