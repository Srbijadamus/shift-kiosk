# Kiosk NG rollout - 2026-10-03

**Status and evidence supplied by the operator, not rechecked for this update.**
This is an operator procedure for later authorized rollout, not authorization
to touch live databases, ports, profiles or scheduled tasks now.
The package builder was syntax-checked only: **it was not run or integration-tested**.
Client logic in `main_kiosk.py`, `broker.py` and `ngtransport.py` is unchanged.

Server/Pulse authority:
`C:\GSDDashboard_secure\documentation\KIOSK_HARDENING_DEPLOY_NOTE.md` and
`C:\GSDDashboard_secure\documentation\LIVE_DEPLOY_RUNBOOK.md`.
Live server is **dan1**; migrations 001/002 applied, code backup
`C:\ShiftKiosk_backup_20261002_221207`, database backups `C:\SQLBackup\`.
Pulse proxy fix is secure-copy-only, not deployed. Prepare/deploy Pulse with
proxy + service token, then supervisor accounts/recovery, then dan2/dan3.
Do not advance server profiles just to install an NG laptop.

## Evidence ledger: do not conflate these states

| Classification | Evidence/status |
|---|---|
| **PROVEN / DOKAZANO** | Clean install on **DESKTOP-1302198**; cycle **ON_SHIFT -> PAUSE -> ON_SHIFT -> OFF** reported in `status_log`, IDs **1920..1922**, `client_version=3.0.0-ng`, `device_id=iNf8-aq1u50U-KGH`; `sec_observation_log`: `device_token`, HTTP **200** |
| **ACTIVE** | `iNf8-aq1u50U-KGH` |
| **REVOKED** | `AmSirLHoiQHsOsuY`, `VLOYZdA1vDIm3IIm` |
| **BAT EDITED, NOT CLEAN-MACHINE-TESTED** | New writable `kiosk.log` and Public Desktop shortcut additions in `install_kiosk.bat` |
| **UNEXPLAINED** | One `POST /api/status` at **11:47:57 UTC** used `legacy_key`; UI log was unwritable, cause unknown |
| **NOT TESTED** | `Ctrl+Shift+Alt+A` hotkey |

The supplied 1920..1922 range is recorded as received; it is not an invented
four-row trace. The later BAT revision and this new builder do not inherit a
clean-machine proof from the earlier working package.

## 1. Prepare enrollment and build a per-machine package

The working source package was `C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM\`.
Its wrapper BAT is preserved in `kiosk-ng\deploy\install_kiosk.bat`, without
token or Python binary in git. The builder copies these client files only:

```text
install_kiosk.bat
Files\python-3.12.10-amd64.exe
kiosk-ng\broker.py
kiosk-ng\main_kiosk.py
kiosk-ng\ngtransport.py
kiosk-ng\theme.py
kiosk-ng\config.ini
kiosk-ng\install_kiosk_ng.bat
kiosk-ng\uninstall_kiosk_ng.bat
kiosk-ng\collect_laptop_facts.ps1
<HOSTNAME>.token.json
```

No `broker.log`, `kiosk.log`, `device.token.json`, `broker_queue.json`,
`__pycache__` or other runtime state is copied. Python binary source:
**`C:\ShiftKiosk\deploy\Files\python-3.12.10-amd64.exe`**.
This is distinct from the working package's `Files` copy.

**Enrollment is performed once by the builder**, via `admin_cli.py device enroll
--hostname ... --out <package>\<HOSTNAME>.token.json`. Do not pre-enroll and then
run the builder: that creates two devices. For manual enrollment instead, use
the admin CLI with an explicit config and approved database, save the file in a
restricted non-synced directory, and do not run this enrollment builder again.
Record hostname/device ID, never token contents.

Builder parameters are `-Hostname` and `-OutDir`; operational settings come from
explicit environment variables. Safe test example, **not executed for this task**:

```powershell
$env:SHIFTKIOSK_CONFIG = 'C:\ShiftKiosk_secure\server\server_config.test.ini'
$env:SHIFTKIOSK_PACKAGE_URL = 'http://127.0.0.1:8011'
$env:SHIFTKIOSK_PACKAGE_VERIFY_TLS = 'false'
pwsh -NoProfile -File C:\ShiftKiosk_secure\tools\build_kiosk_package.ps1 -Hostname TEST-LAPTOP -OutDir C:\KioskPackages\TEST-LAPTOP
```

For a later approved live build, choose the actual reachable server URL (never
a laptop's localhost), its matching config/key and TLS policy.
Set `SHIFTKIOSK_PACKAGE_PRODUCTION=1` explicitly for `ShiftKioskDB`; the builder
otherwise refuses it. Only `ShiftKioskTest` or explicitly approved `ShiftKioskDB`
is accepted. Optional `SHIFTKIOSK_PACKAGE_PYTHON` overrides the documented
server Python executable. HTTPS requires `verify_tls=true`; do not disable
certificate validation to hide certificate problems.

The builder reads `api_key` from the selected config, writes URL/TLS/key to the
package's client config without printing the key, restricts package ACLs to
Administrators/SYSTEM before writing secrets, and lists only file paths and
acceptance checks. It refuses an existing OutDir, repository output, OneDrive
paths/environment roots and junction/symlink ancestors. Use a new local
non-synced directory. Do not run with transcripts/debug tracing that capture
secret variables, and never commit generated packages.

**STOP:** missing prerequisites, ACL or enrollment error. Do not distribute a
partial package. Enrollment can have committed before a token-file failure;
inspect device records and revoke an orphan under an authorized operation before
retrying. The builder does not silently delete packages or roll back DB writes.

## 2. Transfer and install through elevated cmd

1. Securely transfer the per-host package to the kiosk's **Downloads**, not
   OneDrive/Desktop. Confirm the hostname matches `%COMPUTERNAME%`; the BAT looks
   for exactly `<COMPUTERNAME>.token.json`.
2. Open **cmd.exe as administrator**, using **LAPSADMIN** through the corporate
   elevation flow. No administrator PowerShell window is required.
3. Change to the package directory and run `install_kiosk.bat`. The wrapper
   installs Python **3.12.10** from `Files` with
   `/quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1`, installs `requests`
   into machine-wide Python (and the legacy vendor folder), then invokes
   `kiosk-ng\install_kiosk_ng.bat` with the token.
4. Check every step, not just DONE: Python/requests import, NG file copy, token
   ACL, `ShiftKioskNG-Broker` (SYSTEM/startup), `ShiftKioskNG-UI` (Users/logon),
   broker self-check, UI log access and shortcut target. A broker warning may
   leave the client on legacy fallback; it is not proof of device-token use.
5. The later wrapper creates `C:\ShiftKioskNG\kiosk.log`, grants Users **M only
   on that file**, and creates `C:\Users\Public\Desktop\ShiftKiosk.lnk` pointing
   to NG `main_kiosk.py`. These additions remain **untested on a clean machine**.
   Do not widen write permission on the code directory to fix logging.

Installed `C:\ShiftKioskNG\device.token.json` must remain SYSTEM/Administrators
only; Users get RX on the client directory. Check the separate vendor/RunLevel
risk before broad rollout. Do not treat the wrapper as audited or proven merely
because it was copied into git.

## 3. Acceptance and token cleanup

Under a separately authorized observation procedure, sign in as the normal
agent and exercise **ON_SHIFT, PAUSE, ON_SHIFT, OFF**. Check correct UI/name and
broker identity. In `status_log`, correlate hostname, username, timestamps,
statuses, `client_version=3.0.0-ng` and the newly issued `device_id`.
In `sec_observation_log`, require matching requests with
`credential_type=device_token` and status **200**.
This document deliberately provides no SQL to execute.

`device list` does **not** populate `last_seen`; a blank value is not evidence
of inactivity. Use `sec_observation_log`. Investigate any legacy-key event,
offline queue/reconnect behavior and broker warnings; fallback can mask failure.
Hotkey, reboot/logon, logging and shortcut checks remain required acceptance
items, not previously proven results.

After successful installation the wrapper attempts to delete its transport
token copy. **Verify deletion**, then remove remaining transfer/server package
token copies under the approved retention procedure. Keep the installed
restricted `device.token.json`; deleting it disables device-token operation.
Config still contains the legacy fallback key: treat the entire package as
sensitive even after deleting the transport token.

Revoke obsolete device IDs only after the new one passes acceptance. Do not
revoke `iNf8-aq1u50U-KGH` on the proven laptop by mistake. Device revocation alone
does not block a laptop while the shared legacy key remains available.

## 4. Replacing the old kiosk (describe only; no automatic cleanup)

The NG installer is side-by-side. If the old **ShiftKiosk** scheduled task still
exists, **both clients start on every logon**.

After NG acceptance, record/export the old task and original shortcut target for
rollback. In an approved admin session, disable/end and then remove only the old
**ShiftKiosk** task. Identify the old process by its full command line pointing
to **`C:\ShiftKiosk\kiosk\main_kiosk.py`**, then stop that specific PID; do not
kill all Python processes or the NG UI/broker.
Remove a shortcut only if it still targets the old client. The wrapper uses the
same public shortcut name, so do not delete the newly created NG shortcut.
Log off/on and confirm only NG starts.

Do not delete `C:\ShiftKiosk\vendor` as part of retirement: the current installer
still installs there and dependency behavior needs a separate correction.
Do not remove server directories or shared Python prerequisites.

## 5. Rollback

From the retained package in elevated cmd run `kiosk-ng\uninstall_kiosk_ng.bat`.
It removes the two NG tasks and NG client directory; it does not revoke the
server enrollment or restore an old task deliberately removed in step 4.
Restore/re-enable the saved old **ShiftKiosk** task and old shortcut if replacing
an existing kiosk; on a clean new kiosk there may be no old client to restore.
Remove/retarget the NG public shortcut because the NG uninstaller does not
manage the wrapper-added shortcut. Verify logon behavior before declaring
recovery complete. Revoke a retired NG device separately when approved.
Python and vendor files remain; uninstall is not restoration of all prerequisites.

## Known defects, causes, workarounds and open items

| Item | Cause and status | Workaround / required follow-up |
|---|---|---|
| **a. requests import failure** | `main_kiosk.py:40` resolves `Path(__file__).parent.parent / "vendor"`: old layout gives `C:\ShiftKiosk\vendor`, NG layout gives missing **`C:\vendor`**. Earlier success depended on old `install_requirements.bat` installing requests into Python. Clean install raised `ModuleNotFoundError`. | Wrapper installs requests machine-wide; client logic unchanged. Correct dependency layout in a separate change. |
| **b. Missing UI log** | NG folder gives Users RX; normal-user UI cannot write `C:\ShiftKioskNG\kiosk.log` and silently uses devnull. | Later BAT creates the file and grants Users M on **that file only**. **Not clean-machine-tested.** |
| **c. Missing shortcut** | NG installer does not create the old public `ShiftKiosk.lnk`. | Later wrapper adds it. **Not clean-machine-tested.** Preserve/verify its target during replacement. |
| **d. SECURITY FINDING** | `C:\ShiftKiosk\vendor` inherits Authenticated Users M; NG UI task uses Users with **RunLevel Highest**. User-writable code presents a theoretical code-substitution risk; effective elevation/import path is not established by the laptop cycle. | Pending: use vendor below NG with Users RX or remove vendor dependency with machine-wide requests; verify/reduce UI RunLevel as appropriate. **Not fixed by this task.** |
| **e. Wrong timer** | Server `shift_start` is UTC (e.g. 11:33), UI interprets it as local: 2h19m instead of about 20m. Also affects old client. | Known bug only; no timer fix. Use server timestamps for acceptance, correct timezone conversion later. |
| **f. Legacy POST / hotkey** | **11:47:57 UTC** POST used legacy_key, cause **unexplained**; no writable kiosk.log then. `Ctrl+Shift+Alt+A` **not tested**. | Collect writable UI/broker logs and correlate credentials during later tests; do not assert a cause or hotkey success. |
| **g. Double startup** | Old ShiftKiosk task remains beside NG tasks. | Explicitly retire old task, old process by PID/path and old-target shortcut after acceptance; see step 4. |
| **h. BAT revision status** | Wrapper with b/c additions is **not tested on a clean computer**. | Repeat clean-machine installation and verify log/shortcut before mass rollout; original laptop evidence does not cover it. |
| **i. Operations** | Windows PowerShell `-File` profile invocation failed; server needs startup time; pasted multiline if/else fails; Desktop is OneDrive; device list last_seen is blank. | Use `pwsh -NoProfile -File <absolute path>` for profiles, wait ~20s before verify_live, paste blocks without else, transfer via Downloads outside OneDrive, use observation log for activity. |

The preserved BAT also uses pip `--trusted-host` options and inherits existing
installer error-handling behavior. No installer logic/security audit or runtime
test is claimed by the parser-only package task. Stop on warnings, inspect
actual installed files/tasks/ACLs and keep these open items visible.

**Additional static blocker in the copied BAT:** lines such as
`if errorlevel 1 set "MSG=..." & goto :fail` do not group the `goto` with the
condition; cmd treats the command after `&` separately. This can enter `:fail`
even when the preceding check succeeds. The requested source was copied
unchanged; its present revision must have conditional control flow corrected
in a separately tracked BAT change before clean-machine acceptance or broad
distribution. This does not contradict the operator's earlier working-package
evidence; the current log/shortcut revision has no clean-machine proof.
