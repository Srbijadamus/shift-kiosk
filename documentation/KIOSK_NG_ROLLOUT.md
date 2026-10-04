# Kiosk NG rollout - 2026-10-03

## AUTO_LOGOUT investigation - 2026-10-04

Read-only ShiftKioskDB SELECTs found 59 AUTO_LOGOUT events, all with
`client_version IS NULL`; none were tagged 2.1.1 or 3.0.0-ng.
This does not identify their exact installed binary versions. For Onder
Arslan (agent 268, O9045, DESKTOP-BO1O1SI), event 1844 is ON_SHIFT at
2026-10-02 10:28:01.872445 and event 1900 is AUTO_LOGOUT at
21:28:34.223661, note `Auto-logout: agent did not sign out`.
The interval is 11h 00m 32.351216s, consistent with the client 11h timer
plus a 30-second warning and execution/delivery overhead, not exactly 11h.

Both legacy `kiosk\main_kiosk.py` and NG `kiosk-ng\main_kiosk.py` contain
the 11h timer, start it from Phase2 initialization, schedule the warning,
and send AUTO_LOGOUT through their ordinary status transport.
NG has not omitted the timer; the broker relays/queues requests but is not
an independent shift-deadline scheduler. The server status endpoint inserts
the status received from the client; the inspected server code has no
11h AUTO_LOGOUT producer. This does not rule out unrelated external jobs
outside the inspected repository.

S69307/CPCS69307-BQT8Y event 1949 is ON_SHIFT at 2026-10-03
21:53:59.490884 (3.0.0-ng). No AUTO_LOGOUT followed it.
Event 1953 is ordinary OFF at 2026-10-04 19:50:46.821114 and
1954 is another ON_SHIFT at 19:53:19.075493, both NG on that host.
The old open shift therefore had no AUTO_LOGOUT but was subsequently
explicitly closed. Nominal warning/send times were 08:53:59/08:54:29
on 2026-10-04 while an uninterrupted UI process remained running.

The precise reason the installed UI did not emit/deliver AUTO_LOGOUT is
**nije utvrdjeno**. Database rows cannot prove process continuity, sleep,
Tk callback execution, installed-file revision or queued delivery.
No installed NG file or user log was available at the checked local standard
paths. Do not label a process stop or Tk callback failure as established.
The repository installer sets unlimited task execution time. The timer is
in-memory/UI-dependent, not a durable SYSTEM-service timer.
Additionally the server's shift-status resume query looks only at today's
events: a restart after midnight cannot restore the previous day's shift
through that query. This is an existing legacy-compatible limitation;
no proof of such a restart was available here.

Operator evidence needed on CPCS69307-BQT8Y: the affected user's
`%LOCALAPPDATA%\ShiftKioskNG\kiosk.log` (timer-start/cancel, warning/errors,
process start and queued AUTO_LOGOUT lines), installed `main_kiosk.py`
revision and Task Scheduler history around 08:54 on 2026-10-04.
Do not export config.ini, device.token.json, cookies or credential-bearing logs.
Without that evidence no client-code patch, enrollment or reinstall is
justified. A new token-bearing package is not needed merely to diagnose this.
No runtime changes, database writes, deployment, restart or live HTTP requests
were performed; legacy source and the 60 installed legacy kiosks are untouched.

## Attendance identity fix - 2026-10-03 21:23 investigation

### Live SELECT evidence - duplicate row at 22:05

Read-only SELECTs on ShiftKioskDB on 2026-10-03 established:
`agents` contains exactly one matching agent, id **258**, S69307,
Stojnic Nebojsa, employee_id 9074466, active=1.
Daily status events all use username S69307 and agent_id 258: row **1906**
is first ON_SHIFT at 11:33:37.952512 on DESKTOP-1302198; **1948** is OFF
at 21:51:36.442974 on that laptop; **1949** is ON_SHIFT at
21:53:59.490884 on CPCS69307-BQT8Y. Thus ACTIVE after the laptop OFF is a
real later check-in from the cloud PC, not evidence of a failed OFF.

The actual `vw_shift_summary` definition groups by username, **hostname**, day.
Its two S69307 rows for 2026-10-03 were DESKTOP-1302198 (449 minutes,
closed 21:51:36) and CPCS69307-BQT8Y (open, -104 minutes when read).
The attendance join used only username/day. Executing both the pre-103617c
SELECT and the 103617c SELECT against these real rows returned **two**
identical ACTIVE attendance identities/status_log_id 1949, differing only in
minutes_on_shift. This proves summary-join multiplication, not two agents
or the alias case fixed by 103617c.

The additional secure fix groups the summary by username/day and sums its
existing per-host durations before joining. The response remains agent-based,
not one row per device; no status events, view definitions or databases are
changed. The offline regression now contains two summary host rows and requires
one attendance row and their summed duration. Negative open-host duration is
already present in the live view; this duplicate-row fix does not alter the
view's time basis or clamp/obscure that separate issue.

Operator: promote the current secure `server\server.py` containing **both**
103617c and this follow-up during an authorized server maintenance window,
using the existing controlled deployment procedure, then refresh Anwesenheit.
Expect one Stojnic row and Im Dienst=1 while event 1949 remains latest.
Do not delete/deactivate agent 258 or erase legitimate status history.
If the cloud check-in was only a test, end it with ordinary OFF on
CPCS69307-BQT8Y; the laptop OFF does not close a later cloud check-in.
No deploy/restart or database writes were performed in this investigation.

The dashboard takes `attendance_status` from `db_get_attendance`; ACTIVE uses
elapsed time to now, DONE uses `vw_shift_summary.duration_minutes`.
Previously the latest-event query ranked per username and then joined by
username **or agent ID**. With aliases for one agent it returned conflicting
ACTIVE/DONE rows, and check-in/checkout aggregates could multiply them further.
The query now resolves daily events to each agent before ranking and grouping,
returning one current event and one first-on/last-off aggregate per agent.
First daily local ON_SHIFT, client timestamp ordering, summary duration and
the attendance response shape are unchanged; no kiosk-write protocol changes.

One offline in-memory regression (`tests\test_attendance_identity.py`) covers
legacy username-only ON_SHIFT followed by alias+agent-ID OFF, then reopen and
another alias OFF. It proves one DONE row after OFF and legitimate ACTIVE after
reopening. It does not establish which events produced the observed live row:
that cause remains **nije utvrdjeno** without the actual feed/event chronology.
Historical checkout plus ACTIVE is not by itself an error after a newer ON_SHIFT.
Do not freeze an actually reopened shift merely because checkout is populated.

The Pulse zero count is not explained by virtual-support location or no roster:
its global set includes every ACTIVE/DONE employee ID in the proxy feed.
Failed-feed counts were misleadingly zero; the secure Pulse source now shows
the existing offline warning instead. Proxy deployment/configuration and the
actual live browser response remain to be verified by the operator under a
separately authorized maintenance window; see Pulse `LIVE_DEPLOY_RUNBOOK.md`.
No live requests, SQL, deployment, restart, enrollment, profile, key or tunnel
changes were made here. This server fix must be promoted separately; it is not
part of the laptop package and does not require reinstalling the 60 old kiosks.

## CURRENT: ONE HOST / ONE FOLDER / ONE BATCH

This workflow supersedes the manual cleanup/build/ACL steps in the historical
**ČISTA INSTALACIJA**, **KORACI OPERATERA** and **HOTFIX NA LAPTOPU** sections below.
Those sections retain evidence and rollback context, not the current installer
procedure. No package/enrollment/install was executed for this workflow change.

1. **Cloud PC, elevated pwsh 7**, one command (replace hostname for another kiosk):

```powershell
pwsh -NoProfile -File 'C:\ShiftKiosk_secure\tools\build_kiosk_package.ps1' -Hostname DESKTOP-1302198 -Production
```

Output is **exclusively `C:\ShiftKiosk\PAKETI\DESKTOP-1302198`**.
Builder deletes that exact existing host folder and recreates it; never creates
transfer/retained/hotfix/backup folders. It refuses reparse points and different
OutDir. It copies the **current secure working tree**, including commit
**3c1045e** pipe retry/logging; no old ZIP/package is used. `-Production` selects
the unchanged live config, known tunnel and TLS=true, and explicitly consents
to one enrollment; builder is not run here. No token exists outside the new
package in this workflow. Previously created token files are **not** removed
by this builder. Replacement enrolls another device; it does not revoke any
old device. Stop on enrollment error; never rerun blindly after partial success.
Source/config/token ACLs allow only SYSTEM/Admin and the building Windows user
(read for TeamViewer), not all Users.

2. **TeamViewer file transfer / ordinary S69307**, copy the whole host folder to
**`C:\Users\S69307\Downloads\DESKTOP-1302198`**, never OneDrive; do not merge an
older local folder.

3. **Laptop admin cmd / LAPSADMIN**, one command:

```cmd
call "C:\Users\S69307\Downloads\DESKTOP-1302198\install_kiosk.bat"
```

The entry BAT takes ownership/repairs the transferred package before loading
its PowerShell helper: each DACL replaced with SYSTEM/Admin full control,
no recursive `icacls /T` grants/removals and no transient all-Users token grant.
Links/junctions stop installation. All helpers use built-in **Windows PowerShell
5.1**, no laptop pwsh. Bundled Python 3.12.10 supplies machine-wide Python/Tk
at the explicit path; missing components trigger installer repair/configuration.
NG tasks and exact NG PIDs stop before replacement; existing log/queues/user
data are retained, not deleted blindly. Code owner/DACL is repaired even for
old explicit grants, Users RX only; installed token SYSTEM/Admin only.
After broker local device-token readiness, old **ShiftKiosk** task on this
laptop is stopped/disabled, its exact PID stopped and public old shortcut removed;
old files/interpreter/data remain for rollback, not an active second installation.
Other kiosks and the server are never altered by laptop installation.
Transport token is deleted from the transferred folder on success. A separate
cloud copy still exists until removed by the operator after acceptance: deletion
on the laptop cannot remotely delete the cloud package's token.

**Separate retirement command**, cloud pwsh 7, only after successful new-client
cycle/observation acceptance; never part of installation/build:

```powershell
& 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe' 'C:\ShiftKiosk_secure\tools\admin_cli.py' --config 'C:\ShiftKiosk\server\server_config.ini' --i-mean-production device revoke --device-id TsJLW-4YaebanYP5
```

For a different host replace the **verified superseded device ID**, not the
hostname and never the new token ID; no automatic all-device revocation.
The most recently working device on DESKTOP-1302198 is **TsJLW-4YaebanYP5** per
later evidence; whether iNf8 is already revoked **nije utvrđeno**.

**Limits / not yet proven:** real clean-laptop/TeamViewer ACL repair execution
has not been tested for this revision. If Windows refuses to read/execute the
entry BAT itself, its repair code cannot run; unrestricted success from an
unreadable entry file is impossible. Python reboot-required/locked-file/invalid
certificate/network conditions stop explicitly, not claimed as first-attempt
success. Standard old desktop/Startup shortcuts and machine/loaded-user Run entries
matching the exact old script are removed automatically; unloaded user hives
and nonstandard launchers remain **nije utvrđeno**, not guessed/deleted.
Normal S69307 UI starts at logon/NG shortcut,
not under LAPSADMIN; device-token acceptance still requires the cycle evidence.
Validation for this revision: syntax checks and one narrow offline temporary-ACL
check **passed** using Windows PowerShell 5.1: empty child/file DACLs repaired,
dummy content readable, only SYSTEM/Admin permitted, temporary fixture removed.
No live enrollment/server/network/installation/full test suite. **No persistent
output folder was created**; C:\ShiftKiosk\PAKETI\<host> is created only when the
operator runs the builder.

**Canonical source for NG installation, client findings and evidence status.**
Canonical server/Pulse state and rollout order:
`C:\GSDDashboard_secure\documentation\KIOSK_HARDENING_DEPLOY_NOTE.md` and
`LIVE_DEPLOY_RUNBOOK.md`. Older audits/install notes are historical, not parallel
current instructions.

Operator facts are recorded without rechecking live systems. Live kiosk is
**dan1**, migrations 001/002 applied; Pulse proxy changes are **not deployed**.
Code backup: `C:\ShiftKiosk_backup_20261002_221207`.
Database backup directory:
**`C:\Program Files\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQL\Backup\`**.
No server code/profile or six-endpoint response format changes were made by
this client fix. Old v2.1.1 kiosks retain their legacy key and installation.

## Evidence ledger

| Classification | Evidence/status |
|---|---|
| **PROVEN / DOKAZANO** | Operator's clean install on **DESKTOP-1302198**; **ON_SHIFT -> PAUSE -> ON_SHIFT -> OFF**, supplied `status_log` IDs **1920..1922**, `client_version=3.0.0-ng`, `device_id=iNf8-aq1u50U-KGH`; observation log `device_token`, HTTP **200** |
| **ACTIVE** | `iNf8-aq1u50U-KGH` |
| **REVOKED** | `AmSirLHoiQHsOsuY`, `VLOYZdA1vDIm3IIm` |
| **INSTALLED, ACCEPTANCE FAILED 20:00** | Latest clean laptop run supplied by operator: OFF device-token, ON_SHIFT/PAUSE/ON_SHIFT direct legacy, OFF device-token again; hotfix acceptance pending |
| **FOCUSED TESTS PASSED (prior revisions)** | Offline runtime checks: writable user files/no third-party imports, one-time per-user queue migration, manifest and transport logging. No laptop install from this revision. Latest enrollment/package execution is recorded separately in STATUS |
| **ENROLLED / PACKAGED 2026-10-03 17:32:56 +02:00** | TsJLW-4YaebanYP5, DESKTOP-1302198; one authorized ShiftKioskDB enrollment and existing-token production/TLS assembly complete. No acceptance/revocation executed |
| **PROVEN TIMER SOURCE** | Operator-supplied live row 1906: S69307 ON_SHIFT at **11:33:37.952512 local**, received **09:33:35 UTC**, v2.1.1; row 1907 OFF **11:36:21 local**. MIN(agent_timestamp) still returns that first start after later OFF/ON cycles |
| **UNEXPLAINED / NIJE UTVRDJENO** | Legacy-key `POST /api/status` at **11:47:57 UTC**; intention of first-start-of-day shift definition (**namera nepoznata**) |
| **NOT TESTED** | Physical clean-machine acceptance of this revision and `Ctrl+Shift+Alt+A` |

The supplied 1920..1922 range is recorded as received, not expanded to an
invented four-row trace. Original package:
`C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM\`. Its basic installation flow passed the
operator's checks. The later log/shortcut additions and this revised installer
do not inherit that clean-machine proof.
## 1. Build and enroll once for the target hostname

`tools\build_kiosk_package.ps1 -Hostname ... -OutDir ...` assembles:

```text
install_kiosk.bat
Files\python-3.12.10-amd64.exe
kiosk-ng\broker.py
kiosk-ng\main_kiosk.py
kiosk-ng\ngtransport.py
kiosk-ng\kiosk_runtime.py
kiosk-ng\kiosk_selfcheck.py
kiosk-ng\theme.py
kiosk-ng\config.ini
kiosk-ng\install_kiosk_ng.bat
kiosk-ng\install_kiosk_ng.ps1
kiosk-ng\uninstall_kiosk_ng.bat
kiosk-ng\collect_laptop_facts.ps1
<HOSTNAME>.token.json
```

Client sources are an allow-list: no logs, queues, device token, `__pycache__`,
vendor or other runtime state is copied. Python installer source is
`C:\ShiftKiosk\deploy\Files\python-3.12.10-amd64.exe`; the binary and generated
tokens/packages must never be committed.

The builder enrolls **one** device with `admin_cli.py device enroll --hostname
... --out <package>\<HOSTNAME>.token.json` by default. Do not pre-enroll then
run the default mode again. For explicit operator enrollment, pass **-TokenPath**
to reuse that credential: assembly then performs **no enrollment/database access**.
Record hostname/device ID, never token contents.

Inputs are explicit environment variables:

```powershell
$env:SHIFTKIOSK_CONFIG = 'C:\ShiftKiosk_secure\server\server_config.test.ini'
$env:SHIFTKIOSK_PACKAGE_URL = 'http://127.0.0.1:8011'
$env:SHIFTKIOSK_PACKAGE_VERIFY_TLS = 'false'
pwsh -NoProfile -File C:\ShiftKiosk_secure\tools\build_kiosk_package.ps1 -Hostname $env:COMPUTERNAME -OutDir C:\KioskPackages\LOCAL-TEST
```

This enrollment example was **not executed** for the fix. For later authorized
live packaging, select the actual reachable server URL (not laptop localhost)
and correct config. `ShiftKioskDB` requires explicit
`SHIFTKIOSK_PACKAGE_PRODUCTION=1`; otherwise only `ShiftKioskTest` is accepted.
`SHIFTKIOSK_PACKAGE_PYTHON` can override the server Python executable.
HTTPS requires `verify_tls=true`; fix certificates rather than disabling TLS.
Loopback is accepted only for a package addressed to the builder's own machine.
Using this example's URL for a different laptop was a real packaging hole:
localhost on that laptop is not the cloud PC. The builder now rejects it.
The optional test procedure below uses a reachable cloud-PC address; the main
(b-live) procedure uses the operator-proven production tunnel with TLS.

URL, verify_tls and api_key are written into package config; keys are never
printed. Output must be a new directory outside the repository, OneDrive and
junction/symlink ancestors; ACL is Administrators/SYSTEM before secrets are
written. File listing contains paths only. Avoid transcripts/debug traces
which could capture secret variables.

**STOP** on missing prerequisite, ACL or enrollment error. Do not distribute a
partial package. If enrollment committed before file/ACL failure, inspect/revoke
the orphan in a separately authorized operation before retrying.
The existing-token production assembly path was executed once for
**TsJLW-4YaebanYP5**, following explicit enrollment: see STATUS.
The default builder-enroll path was not run in this delivery. Packaging proves
file assembly/configuration, **not** clean-laptop UI/ACL/TLS runtime acceptance.

## 2. Transfer to Downloads and install through admin cmd

1. Transfer securely to a non-synced **Downloads** directory, not Desktop or
   OneDrive. Hostname must match `%COMPUTERNAME%`.
2. Open elevated **cmd.exe** using the corporate **LAPSADMIN** flow; no
   administrator PowerShell window is required. Run `install_kiosk.bat`.
3. The wrapper installs Python **3.12.10** from `Files` if needed with
   `/quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1`, waits for completion
   and checks Python/Tk. A reboot-required result stops installation for a
   controlled rerun. **No pip, requests or shared vendor is needed**: NG network
   transport and broker use the standard library.
4. `install_kiosk_ng.bat` calls the packaged PowerShell installer. It validates
   token/hostname and source files, stops only existing NG tasks, copies files,
   replaces code ACLs/owner (including old explicit grants), and restricts
   installed `device.token.json` to SYSTEM/Administrators.
5. Tasks: `ShiftKioskNG-Broker` **SYSTEM/Highest** at startup,
   `ShiftKioskNG-UI` **Users/Limited** at logon after one minute. Python uses
   `-E -s` to ignore Python environment/user site overrides.
   Shortcut: **Public Desktop\ShiftKioskNG.lnk**. Old task and shortcut are
   unchanged; the NG mutex is separate from the legacy client.
6. The installer uses the packaged `kiosk_selfcheck.py` (no fragile inline
   Python quote passing from Windows PowerShell), polls broker readiness and requires device-token mode before
   declaring success; this is local readiness, not proof that the server accepts
   the token. It deletes the transport token only after success.
   It rejects the installed token as input to avoid deleting the working
   credential when rerunning the installer; use a separate transport copy.

UI log and fallback queue are created by the **signed-in agent** under
**`%LOCALAPPDATA%\ShiftKioskNG\kiosk.log`** and `pending_queue.json`, not the
protected code directory or the LAPSADMIN profile. This supports log rotation
without granting Users write/delete on code. Broker log/queue remain in
`C:\ShiftKioskNG` and are SYSTEM-writable. A boot-log failure is surfaced,
not silently redirected to devnull.
If an earlier NG install had `pending_queue.json` in the code directory, the UI
copies only its own username's events once into a new user queue and retains
the old file. Migration errors are logged; do not remove old evidence before
resolving them. A preexisting user queue is never overwritten.

Users cannot write code/config or the device token. No change touches
`C:\ShiftKiosk\vendor` or old prerequisites. The old vendor remains a legacy
installation risk, but is not imported or modified by NG.
Clean-machine task/ACL/UI acceptance remains required. Python's install target
is now explicit (`TargetDir=C:\Program Files\Python312`), not a remembered/default
installer location. Installed-token-as-input is rejected before modifying tasks.

## ČISTA INSTALACIJA NA TEST LAPTOPU DESKTOP-1302198

### STATUS — 2026-10-03

**Cloud-PC (b-live) EXECUTED:** one production enrollment at
**2026-10-03 17:32:56 +02:00**, new **device_id=TsJLW-4YaebanYP5**.
Package built with the same token, production consent, tunnel URL and
**verify_tls=true** at **`C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM`**.
Old package retained as
`C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM.retained-20261003-173254`.
Receipt: `C:\ProgramData\ShiftKioskLiveRollout-1302198\receipt.json`.
**Do not rerun enroll or (b-live): it is already complete.**
Package inventory: **14 allow-listed files**, names/sizes inspected, no
broker.log, device.token.json, queues, vendor, cache or other-device token.
**Superseded by operator's 20:00 clean-laptop run:** installation completed,
but cycle acceptance **FAILED** on three direct legacy POSTs. Do not redo
enrollment/cleanup/build: use **HOTFIX NA LAPTOPU** below. Transport cleanup,
old-device retirement/recovery disposal remain gated on successful acceptance.
**Not proven:** hotfix cycle, full Limited UI/log/queue/ACL acceptance and physical
hotkey. No tunnel contact, live SQL verification,
old-device revocation, deploy, restart or profile change was executed here.
The older manually supplied 2026-10-03 live cycle is not proof of this package.

Package file inventory inspected on the cloud PC (relative names, bytes):

| File | Bytes |
|---|---:|
| DESKTOP-1302198.token.json | 139 |
| Files\python-3.12.10-amd64.exe | 26964224 |
| install_kiosk.bat | 1750 |
| kiosk-ng\broker.py | 19657 |
| kiosk-ng\collect_laptop_facts.ps1 | 6578 |
| kiosk-ng\config.ini | 683 |
| kiosk-ng\install_kiosk_ng.bat | 252 |
| kiosk-ng\install_kiosk_ng.ps1 | 7736 |
| kiosk-ng\kiosk_runtime.py | 958 |
| kiosk-ng\kiosk_selfcheck.py | 646 |
| kiosk-ng\main_kiosk.py | 65681 |
| kiosk-ng\ngtransport.py | 9317 |
| kiosk-ng\theme.py | 2902 |
| kiosk-ng\uninstall_kiosk_ng.bat | 3058 |

Copied client helpers match secure sources; config URL/TLS and unchanged
fallback key compared in memory without displaying secrets. Only the token
bound to the new device/hostname is packaged; installed `device.token.json`
is created later by the installer. No network or SQL was used for this inventory.

**Main flow: (b-live)**, the production **dan1** server and the tunnel/TLS path
manually proven on **2026-10-03**. This does not claim that the latest installer
revision has passed clean-machine acceptance. **Optional flow: (b)**, isolated
**ShiftKioskTest / 8011**, which does **not** prove tunnel, TLS or live-server behavior.
For optional (b), cloud-PC name, network route and test-agent availability are not established
by repository files (**nije utvrđeno**); commands derive the actual cloud name
and explicitly stop if it is unreachable, rather than invent an IP/tunnel.
Do not run this procedure on any of the 60 operational kiosks.

Commands in each block are separate, complete console lines: paste **one line
at a time**, in the stated shell/session. No pasted multiline if/else or param
blocks. **On any error, STOP; never paste the next destructive line.**
Laptop has **no pwsh** (operator verified): paste laptop lines into
**Administrator: Windows PowerShell**, **Windows PowerShell 5.1 / LAPSADMIN**.
Cloud-PC lines use **pwsh 7**. LAPSADMIN cannot uninstall another user's
per-user Python merely by reading its own HKCU; the guard stops on that case.
Removal under the original owner is **nije utvrđeno**, not silently simulated.
No uninstall product GUID or Python cache path is guessed.

### (a) Laptop: archive rollback material, then remove old installations

Open **Administrator: Windows PowerShell** on DESKTOP-1302198 as **LAPSADMIN**.
All following lines are **Windows PowerShell 5.1**, same elevated session:

```powershell
$ErrorActionPreference = 'Stop'
function Assert-TestLaptop { if ($env:COMPUTERNAME -ine 'DESKTOP-1302198') { throw 'Wrong computer: cleanup/rollback is forbidden.' }; if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator required.' } }
Assert-TestLaptop
$Recovery = 'C:\ProgramData\ShiftKioskRecovery-1302198'; if (Test-Path -LiteralPath $Recovery) { throw 'Recovery already exists: retain it; do not overwrite or delete it.' }
foreach ($p in @('C:\ShiftKiosk', 'C:\ShiftKioskNG')) { if ((Test-Path -LiteralPath "$p\.git") -or (Test-Path -LiteralPath "$p\server")) { throw 'Server/repository found: this is not an installed-client cleanup.' }; if (Test-Path -LiteralPath $p) { if (@(Get-Item -LiteralPath $p; Get-ChildItem -LiteralPath $p -Recurse -Force).Where({ $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count) { throw 'Reparse point found: stop.' } } }
$Profiles = @(Get-CimInstance Win32_UserProfile | Where-Object { -not $_.Special -and (Test-Path -LiteralPath $_.LocalPath) }); $OtherPython = @($Profiles | Where-Object { $_.LocalPath -ine $env:USERPROFILE } | ForEach-Object { Get-ChildItem -LiteralPath (Join-Path $_.LocalPath 'AppData\Local\Programs\Python') -Filter 'Python312*' -Directory -ErrorAction SilentlyContinue }); if ($OtherPython.Count) { throw 'Another account has Python 3.12: stop; original owner must uninstall it, not LAPSADMIN.' }
$UninstallRoots = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'); $PythonBundles = @($UninstallRoots | ForEach-Object { Get-ItemProperty -Path "$_\*" -ErrorAction SilentlyContinue } | Where-Object { $_.DisplayName -match '^Python 3\.12\.\d+ \((32|64)-bit\)$' }); foreach ($b in $PythonBundles) { if (-not $b.QuietUninstallString -or -not $b.BundleCachePath -or -not (Test-Path -LiteralPath $b.BundleCachePath -PathType Leaf)) { throw 'Original Python cached installer/uninstall command missing: no safe rollback, stop.' } }
$PythonDirs = @(@('C:\Program Files\Python312', 'C:\Program Files (x86)\Python312-32', "$env:LOCALAPPDATA\Programs\Python\Python312", "$env:LOCALAPPDATA\Programs\Python\Python312-32") | Where-Object { Test-Path -LiteralPath $_ }); if ($PythonDirs.Count -and -not $PythonBundles.Count) { throw 'Unregistered Python 3.12: stop, do not delete manually.' }; foreach ($p in $PythonDirs) { if (@(Get-Item -LiteralPath $p; Get-ChildItem -LiteralPath $p -Recurse -Force).Where({ $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count) { throw 'Python contains a reparse point: stop.' } }
$Tasks = @(Get-ScheduledTask | Where-Object { $_.TaskName -in @('ShiftKiosk', 'ShiftKioskNG-Broker', 'ShiftKioskNG-UI') }); if (@($Tasks | Where-Object { $_.Principal.LogonType -eq 'Password' }).Count) { throw 'Password task needs separately saved credentials before cleanup: stop.' }
Assert-TestLaptop; New-Item -ItemType Directory -Path $Recovery | Out-Null; & icacls $Recovery /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' '*S-1-5-18:(OI)(CI)(F)' | Out-Null; if ($LASTEXITCODE) { throw 'Cannot protect recovery directory: stop.' }
New-Item -ItemType Directory -Path "$Recovery\Tasks", "$Recovery\Shortcuts", "$Recovery\PythonInstallers", "$Recovery\PythonFiles" | Out-Null; ConvertTo-Json -InputObject @($Tasks | Select-Object TaskName, TaskPath) | Set-Content -LiteralPath "$Recovery\tasks.json"; foreach ($t in $Tasks) { Export-ScheduledTask -InputObject $t | Set-Content -LiteralPath "$Recovery\Tasks\$($t.TaskName).xml" -Encoding Unicode }
Assert-TestLaptop; foreach ($t in $Tasks) { Stop-ScheduledTask -InputObject $t }; Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('python.exe', 'pythonw.exe') -and $_.CommandLine -match '(?i)(?:^|["\s])C:\\ShiftKiosk(?:NG\\(?:broker|main_kiosk)\.py|\\kiosk\\main_kiosk\.py)(?:$|["\s])' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
$OriginalFolders = @(@('C:\ShiftKiosk', 'C:\ShiftKioskNG') | Where-Object { Test-Path -LiteralPath $_ }); ConvertTo-Json -InputObject $OriginalFolders | Set-Content -LiteralPath "$Recovery\folders.json"; foreach ($p in $OriginalFolders) { Copy-Item -LiteralPath $p -Destination $Recovery -Recurse -Force }
$OriginalAcls = @($OriginalFolders | ForEach-Object { Get-Item -LiteralPath $_; Get-ChildItem -LiteralPath $_ -Recurse -Force } | ForEach-Object { [pscustomobject]@{ Path = $_.FullName; Directory = $_.PSIsContainer; Sddl = (Get-Acl -LiteralPath $_.FullName).Sddl } }); ConvertTo-Json -InputObject $OriginalAcls | Set-Content -LiteralPath "$Recovery\acls.json"
$PythonRestore = @(); for ($i = 0; $i -lt $PythonBundles.Count; $i++) { $b = $PythonBundles[$i]; $scope = [int]($b.PSPath -like '*HKEY_LOCAL_MACHINE*'); $exe = "$Recovery\PythonInstallers\$i.exe"; Copy-Item -LiteralPath $b.BundleCachePath -Destination $exe; $PythonRestore += [pscustomobject]@{ Installer = $exe; AllUsers = $scope; Uninstall = $b.QuietUninstallString } }; ConvertTo-Json -InputObject $PythonRestore | Set-Content -LiteralPath "$Recovery\python.json"
$PythonFiles = @(); for ($i = 0; $i -lt $PythonDirs.Count; $i++) { $p = $PythonDirs[$i]; $saved = "$Recovery\PythonFiles\$i"; Copy-Item -LiteralPath $p -Destination $saved -Recurse -Force; $PythonFiles += [pscustomobject]@{ Original = $p; Saved = $saved } }; ConvertTo-Json -InputObject $PythonFiles | Set-Content -LiteralPath "$Recovery\python-files.json"
$Shell = New-Object -ComObject WScript.Shell; $ShortcutDirs = @("$env:PUBLIC\Desktop") + @($Profiles | ForEach-Object { Join-Path $_.LocalPath 'Desktop'; Join-Path $_.LocalPath 'AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup'; Get-ChildItem -LiteralPath $_.LocalPath -Filter 'OneDrive*' -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'Desktop' } }); $Shortcuts = @($ShortcutDirs | Select-Object -Unique | ForEach-Object { Get-ChildItem -LiteralPath $_ -Filter '*.lnk' -File -ErrorAction SilentlyContinue } | Where-Object { $s = $Shell.CreateShortcut($_.FullName); ($s.TargetPath + ' ' + $s.Arguments) -match '(?i)C:\\ShiftKiosk(?:NG\\main_kiosk\.py|\\kiosk\\main_kiosk\.py)(?:$|["\s])' })
$ShortcutRestore = @(); for ($i = 0; $i -lt $Shortcuts.Count; $i++) { $saved = "$Recovery\Shortcuts\$i.lnk"; Copy-Item -LiteralPath $Shortcuts[$i].FullName -Destination $saved; $ShortcutRestore += [pscustomobject]@{ Original = $Shortcuts[$i].FullName; Saved = $saved } }; ConvertTo-Json -InputObject $ShortcutRestore | Set-Content -LiteralPath "$Recovery\shortcuts.json"
$RunKeys = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run') + @(Get-ChildItem Registry::HKEY_USERS | Where-Object { $_.PSChildName -match '^S-1-5-21-[\d-]+$' } | ForEach-Object { 'Registry::' + $_.Name + '\Software\Microsoft\Windows\CurrentVersion\Run' }); $RunEntries = @(); foreach ($path in $RunKeys) { if (Test-Path -LiteralPath $path) { $key = Get-Item -LiteralPath $path; foreach ($name in $key.GetValueNames()) { $value = $key.GetValue($name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames); if ([Environment]::ExpandEnvironmentVariables([string]$value) -match '(?i)C:\\ShiftKiosk(?:NG\\main_kiosk\.py|\\kiosk\\main_kiosk\.py)(?:$|["\s])') { $RunEntries += [pscustomobject]@{ Path = $path; Name = $name; Value = $value; Kind = [string]$key.GetValueKind($name) } } } } }; ConvertTo-Json -InputObject $RunEntries | Set-Content -LiteralPath "$Recovery\run.json"
Assert-TestLaptop; foreach ($t in $Tasks) { Stop-ScheduledTask -InputObject $t; Unregister-ScheduledTask -InputObject $t -Confirm:$false }
Assert-TestLaptop; Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('python.exe', 'pythonw.exe') -and $_.CommandLine -match '(?i)(?:^|["\s])C:\\ShiftKiosk(?:NG\\(?:broker|main_kiosk)\.py|\\kiosk\\main_kiosk\.py)(?:$|["\s])' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Assert-TestLaptop; foreach ($s in $Shortcuts) { Remove-Item -LiteralPath $s.FullName -Force }; foreach ($r in $RunEntries) { Remove-ItemProperty -LiteralPath $r.Path -Name $r.Name }
Assert-TestLaptop; $PythonReboot = $false; foreach ($b in $PythonBundles) { $p = Start-Process -FilePath $env:ComSpec -ArgumentList ('/d /s /c "' + $b.QuietUninstallString + '"') -Wait -PassThru; if ($p.ExitCode -notin @(0, 3010)) { throw "Python uninstall failed: $($p.ExitCode). Stop." }; if ($p.ExitCode -eq 3010) { $PythonReboot = $true } }; if ($PythonReboot) { throw 'All uninstallers finished; reboot before the remaining cleanup lines.' }
Assert-TestLaptop; foreach ($p in $PythonDirs) { if (Test-Path -LiteralPath (Join-Path $p 'python.exe')) { throw 'Python still installed: stop before deleting residual files.' }; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force } }
Assert-TestLaptop; if (Test-Path -LiteralPath 'C:\ShiftKioskNG') { Remove-Item -LiteralPath 'C:\ShiftKioskNG' -Recurse -Force }; if (Test-Path -LiteralPath 'C:\ShiftKiosk') { Remove-Item -LiteralPath 'C:\ShiftKiosk' -Recurse -Force }
Get-ScheduledTask | Where-Object { $_.TaskName -in @('ShiftKiosk', 'ShiftKioskNG-Broker', 'ShiftKioskNG-UI') }; Get-Item -LiteralPath 'C:\ShiftKiosk', 'C:\ShiftKioskNG', 'C:\Program Files\Python312' -ErrorAction SilentlyContinue
```

The final line must return nothing. Preserve the **protected** recovery directory:
it contains old credentials and the original Python/site-packages/task/shortcut
state, so rollback does not depend on manually reinstalling requests.
The Run check covers machine and **loaded** user hives; unloaded user hives and
nonstandard shortcut/interpreter locations cannot be established from source.
Do not claim a complete wipe if another account/location is found; stop and
inventory it under its owning account. Do not load/edit unrelated user hives.
LocalAppData logs/queues are retained as evidence, not used to supply code,
requests or permissions to the new installation.
If uninstall returned 3010, reboot first. In a new admin Windows PowerShell 5.1, paste the
guard definition from (a), then the following line; continue with the two guarded
residual-directory removal lines and final check above, not with archive creation:

```powershell
Assert-TestLaptop; $Recovery = 'C:\ProgramData\ShiftKioskRecovery-1302198'; $PythonDirs = @(Get-Content -LiteralPath "$Recovery\python-files.json" -Raw | ConvertFrom-Json | ForEach-Object { $_.Original }); if (@($PythonDirs | Where-Object { $_ -notin @('C:\Program Files\Python312', 'C:\Program Files (x86)\Python312-32', "$env:LOCALAPPDATA\Programs\Python\Python312", "$env:LOCALAPPDATA\Programs\Python\Python312-32") }).Count) { throw 'Unexpected Python cleanup path.' }
```

### (b) OPTIONAL Cloud PC: test configuration, one enrollment, package

Use elevated **cmd**, then `pwsh -NoProfile`. These are later operator commands,
not operations performed for this delivery. No live config is read/changed:
This option needs a cloud-PC **test server on 8011**; startup is shown below
from `server.py` and its `SHIFTKIOSK_CONFIG` selection. Reachability from the
laptop is **nije utvrđeno**. It does not exercise tunnel/TLS/the live server.

```powershell
$ErrorActionPreference = 'Stop'; if ($env:COMPUTERNAME -ieq 'DESKTOP-1302198') { throw 'This block belongs on the cloud PC.' }
$env:SHIFTKIOSK_PACKAGE_PYTHON = 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe'; if (-not (Test-Path -LiteralPath $env:SHIFTKIOSK_PACKAGE_PYTHON)) { throw 'Known cloud Python is missing: stop.' }
$CloudName = [Net.Dns]::GetHostEntry($env:COMPUTERNAME).HostName; $env:SHIFTKIOSK_PACKAGE_URL = 'http://' + $CloudName + ':8011'; $env:SHIFTKIOSK_PACKAGE_VERIFY_TLS = 'false'; Remove-Item Env:\SHIFTKIOSK_PACKAGE_PRODUCTION -ErrorAction SilentlyContinue
$CloudWork = 'C:\ProgramData\ShiftKioskTestRollout'; if (-not (Test-Path -LiteralPath $CloudWork)) { New-Item -ItemType Directory -Path $CloudWork | Out-Null }; & icacls $CloudWork /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' '*S-1-5-18:(OI)(CI)(F)' | Out-Null; if ($LASTEXITCODE) { throw 'Cannot protect test rollout files.' }
$env:SHIFTKIOSK_CONFIG = "$CloudWork\server_config.test.ini"; $text = Get-Content -LiteralPath 'C:\ShiftKiosk_secure\server\server_config.test.ini' -Raw; if ($text -notmatch '(?m)^database\s*=\s*ShiftKioskTest\s*$') { throw 'Not the test database.' }; $text = $text -replace '(?m)^host\s*=\s*127\.0\.0\.1\s*$', 'host = 0.0.0.0'; Set-Content -LiteralPath $env:SHIFTKIOSK_CONFIG -Value $text -Encoding utf8
$Out = 'C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM'; if (Test-Path -LiteralPath $Out) { $Archive = $Out + '.retained-' + (Get-Date -Format 'yyyyMMdd-HHmmss'); Move-Item -LiteralPath $Out -Destination $Archive }; $Since = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss')
pwsh -NoProfile -File 'C:\ShiftKiosk_secure\tools\build_kiosk_package.ps1' -Hostname DESKTOP-1302198 -OutDir 'C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM'
if ($LASTEXITCODE -ne 0) { throw 'Package build failed: stop; inspect enrollment before retry.' }; $DeviceId = (Get-Content -LiteralPath "$Out\DESKTOP-1302198.token.json" -Raw | ConvertFrom-Json).device_id; if ($DeviceId -notmatch '^[A-Za-z0-9_-]+$') { throw 'Invalid device ID.' }; @{ device_id = $DeviceId; since = $Since; url = $env:SHIFTKIOSK_PACKAGE_URL } | ConvertTo-Json | Set-Content -LiteralPath "$CloudWork\receipt.json"; Write-Host "Test URL: $env:SHIFTKIOSK_PACKAGE_URL; device_id: $DeviceId"
```

Do **not** run a separate `device enroll`: the builder just performed it once,
against ShiftKioskTest. Prior package archives remain secrets/admin-only and
are not the new package. Missing bundled Python at
`C:\ShiftKiosk\deploy\Files\python-3.12.10-amd64.exe` stops before enrollment.

The test instance must be reachable at this URL on **8011**. If no authorized
test instance is running, the following foreground command uses only the test
config in this same pwsh session (leave it open; Ctrl+C later stops only this
test process). If 8011 is occupied, **STOP**, do not kill/restart its owner:

```powershell
if (Get-NetTCPConnection -LocalPort 8011 -State Listen -ErrorAction SilentlyContinue) { throw '8011 occupied: identify/approve its test instance separately.' }; Set-Location -LiteralPath 'C:\ShiftKiosk_secure'; & $env:SHIFTKIOSK_PACKAGE_PYTHON 'C:\ShiftKiosk_secure\server\server.py'
```

No firewall/VPN configuration or test-agent creation is inferred here. Approved
network access and an existing agent in ShiftKioskTest are prerequisites.
Do not weaken a firewall, use a tunnel, or point the package to 8000/5000.

### (b-live) MAIN Cloud PC: explicit production enrollment, tunnel/TLS package

**Already executed once: see STATUS; commands retained for audit, NOT for
rerunning enrollment.** Server stays on **dan1**; no restart/profile change.
Manually proven 2026-10-03: `https://ssr7tm2l-8000.euw.devtunnels.ms`,
**verify_tls=true**, version **3.0.0-ng**, `device_token` observations.
Clean-laptop acceptance of the new installer remains outstanding.
Use an elevated **pwsh 7** cloud-PC session, not the laptop console.

The builder does **not** reject this tunnel URL. Its deliberate production
gate is **`SHIFTKIOSK_PACKAGE_PRODUCTION=1`**, based on database **ShiftKioskDB**
in the selected config, not the URL. `admin_cli.py` independently requires
**`--i-mean-production`**. The explicit enroll below is the **only** enroll:
builder **`-TokenPath`** assembles using that existing token without another
database operation. Without `-TokenPath` the builder would enroll a second device.

```powershell
$ErrorActionPreference = 'Stop'; if ($env:COMPUTERNAME -ieq 'DESKTOP-1302198') { throw 'Use the cloud PC, not the laptop.' }
$Python = 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe'; $LiveConfig = 'C:\ShiftKiosk\server\server_config.ini'; foreach ($p in @($Python, $LiveConfig, 'C:\ShiftKiosk\deploy\Files\python-3.12.10-amd64.exe')) { if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { throw 'Live packaging prerequisite missing: stop.' } }
$LiveWork = 'C:\ProgramData\ShiftKioskLiveRollout-1302198'; if (Test-Path -LiteralPath $LiveWork) { throw 'Existing enrollment workspace: inspect receipt, do not enroll twice.' }; New-Item -ItemType Directory -Path $LiveWork | Out-Null; & icacls $LiveWork /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' '*S-1-5-18:(OI)(CI)(F)' | Out-Null; if ($LASTEXITCODE) { throw 'Cannot protect credential workspace.' }
$Out = 'C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM'; if (Test-Path -LiteralPath $Out) { Move-Item -LiteralPath $Out -Destination ($Out + '.retained-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }; $Since = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss'); $EnrollToken = "$LiveWork\DESKTOP-1302198.token.json"
& $Python 'C:\ShiftKiosk_secure\tools\admin_cli.py' --config 'C:\ShiftKiosk\server\server_config.ini' --i-mean-production device enroll --hostname DESKTOP-1302198 --out $EnrollToken
if ($LASTEXITCODE -ne 0) { throw 'Enrollment failed: inspect device record before retry; do not enroll again blindly.' }; $DeviceId = (Get-Content -LiteralPath $EnrollToken -Raw | ConvertFrom-Json).device_id; if ($DeviceId -notmatch '^[A-Za-z0-9_-]+$') { throw 'Invalid device ID.' }; @{ device_id = $DeviceId; since = $Since; url = 'https://ssr7tm2l-8000.euw.devtunnels.ms'; database = 'ShiftKioskDB' } | ConvertTo-Json | Set-Content -LiteralPath "$LiveWork\receipt.json" -Encoding utf8
$env:SHIFTKIOSK_CONFIG = $LiveConfig; $env:SHIFTKIOSK_PACKAGE_PYTHON = $Python; $env:SHIFTKIOSK_PACKAGE_URL = 'https://ssr7tm2l-8000.euw.devtunnels.ms'; $env:SHIFTKIOSK_PACKAGE_VERIFY_TLS = 'true'; $env:SHIFTKIOSK_PACKAGE_PRODUCTION = '1'
pwsh -NoProfile -File 'C:\ShiftKiosk_secure\tools\build_kiosk_package.ps1' -Hostname DESKTOP-1302198 -OutDir 'C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM' -TokenPath 'C:\ProgramData\ShiftKioskLiveRollout-1302198\DESKTOP-1302198.token.json'
if ($LASTEXITCODE -ne 0) { throw 'Assembly failed: retain original token/receipt for diagnosis, do not re-enroll.' }; Remove-Item Env:\SHIFTKIOSK_PACKAGE_PRODUCTION; Write-Host "Package ready; device_id=$DeviceId"
```

`--out` saves the token without displaying it. The builder reads **api_key**
from `[Server]` in `C:\ShiftKiosk\server\server_config.ini`, writes only the
packaged client config, and prints **neither key nor token**. Never display
config/token contents or run a transcript/debug trace. The database associated
with a token cannot be inferred from token JSON: the explicit enroll/config
and retained receipt establish which flow issued it.
Transfer/install via **(c)/(d)**; use **(e-live)**, not test log verification.
Never change the fallback legacy key or revoke all devices: 60 old kiosks remain.

### (c) Transfer to the laptop's Downloads

**Responsible session: laptop ordinary user S69307 / TeamViewer transfer.**
Using **TeamViewer**, copy the **whole new folder**
`C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM` into
**`C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM`**.
Do not merge an old folder; if this exact target exists, stop and retain the
old copy separately through TeamViewer before transfer.
Then switch responsibility to **laptop admin Windows PowerShell 5.1 / LAPSADMIN**.
Its `$env:USERPROFILE` is LAPSADMIN, **not S69307**: do not derive the package
path from that environment variable.
On the laptop, in its same guarded admin **Windows PowerShell 5.1** session:

```powershell
Assert-TestLaptop; $Package = 'C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM'; if (-not (Test-Path -LiteralPath "$Package\DESKTOP-1302198.token.json") -or -not (Test-Path -LiteralPath "$Package\Files\python-3.12.10-amd64.exe")) { throw 'Incomplete S69307 Downloads package.' }; if ($Package -match '(?i)OneDrive') { throw 'Synced path forbidden.' }; $ancestor = Get-Item -LiteralPath $Package; while ($ancestor) { if ($ancestor.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Package path traverses a junction/link: stop.' }; $ancestor = $ancestor.Parent }; if (@(Get-ChildItem -LiteralPath $Package -Recurse -Force).Where({ $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count) { throw 'Package contains a junction/link: stop.' }; & icacls $Package /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' '*S-1-5-18:(OI)(CI)(F)' /T | Out-Null; if ($LASTEXITCODE) { throw 'Cannot protect transferred package.' }
$ClientConfig = Get-Content -LiteralPath "$Package\kiosk-ng\config.ini"; $Url = [Uri](($ClientConfig | Select-String '^\s*url\s*=').Line -replace '^\s*url\s*=\s*', ''); $Tls = (($ClientConfig | Select-String '^\s*verify_tls\s*=').Line -replace '^\s*verify_tls\s*=\s*', '').Trim(); if ($Url.IsLoopback) { throw 'Laptop loopback forbidden.' }
```

Paste **only ONE** of these endpoint guards in the laptop **5.1** session.
For main **(b-live)**:

```powershell
if ($Url.AbsoluteUri.TrimEnd('/') -ne 'https://ssr7tm2l-8000.euw.devtunnels.ms' -or $Tls -ine 'true') { throw 'Wrong live URL/TLS setting.' }; if (-not (Test-NetConnection -ComputerName $Url.Host -Port 443 -InformationLevel Quiet)) { throw 'Tunnel HTTPS unreachable: stop.' }
```

For optional **(b)**:

```powershell
if ($Url.Scheme -ne 'http' -or $Url.Port -ne 8011 -or $Url.Host -like '*.devtunnels.ms' -or $Tls -ine 'false') { throw 'Expected isolated test server on 8011.' }; if (-not (Test-NetConnection -ComputerName $Url.Host -Port 8011 -InformationLevel Quiet)) { throw 'Test server unreachable: stop.' }
```

TCP connectivity is not certificate/authentication proof; acceptance requires
the real UI requests and correlated logs. Never bypass certificate validation.
HTTP applies only to the isolated optional test network.
The package remains sensitive because of the fallback key.

### (d) Install from elevated cmd, then accept as the normal user

From laptop admin **Windows PowerShell 5.1 / LAPSADMIN**, launch admin cmd
(inherits elevation); no pwsh or Windows Terminal is needed:

```powershell
Assert-TestLaptop; Start-Process -FilePath $env:ComSpec -ArgumentList '/d /k'
```

**Responsible session: laptop admin cmd / LAPSADMIN.**
Use the explicit **S69307 Downloads** path despite running as LAPSADMIN:

```cmd
if /I not "%COMPUTERNAME%"=="DESKTOP-1302198" exit /b 1
cd /d "C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM"
if not exist "C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM\install_kiosk.bat" exit /b 1
call "C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM\install_kiosk.bat"
echo Installer exit code: %ERRORLEVEL%
```

Require exit code zero; on reboot-required result reboot and rerun the installer
from this folder. It bundles Python/Tk, needs no pip/requests/vendor, creates its
own NG shortcut, code ACL and token ACL. Broker readiness alone is not server
acceptance. **Responsible session switches to laptop ordinary user S69307**:
log off/on as **S69307**, not LAPSADMIN, and
use the NG shortcut if needed. For (b-live) use the authorized existing agent;
for (b), the existing test identity. Confirm `%LOCALAPPDATA%\ShiftKioskNG\kiosk.log`
is created, UI task is Limited, broker SYSTEM, code/config Users RX and token
SYSTEM/Admin-only. Use **ON_SHIFT -> PAUSE -> ON_SHIFT -> OFF** only for that
chosen identity/database. Physical shortcut/hotkey and this revision's installation
are not marked proven until the laptop run records its results.

### (e) Cloud PC: read-only test-log verification

**Optional (b) only**, not acceptance of (b-live).

In a **second cloud-PC pwsh** session (not the foreground server console):

```powershell
$ErrorActionPreference = 'Stop'; $Receipt = Get-Content -LiteralPath 'C:\ProgramData\ShiftKioskTestRollout\receipt.json' -Raw | ConvertFrom-Json; $DeviceId = $Receipt.device_id; $Since = $Receipt.since; if ($DeviceId -notmatch '^[A-Za-z0-9_-]+$' -or $Since -notmatch '^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$') { throw 'Invalid receipt.' }
sqlcmd -S 'localhost\SQLEXPRESS' -d ShiftKioskTest -E -b -Q "IF DB_NAME() <> 'ShiftKioskTest' THROW 50000, 'Wrong database', 1; SELECT id, agent_username, agent_hostname, status, agent_timestamp, server_received, client_version, device_id FROM dbo.status_log WHERE device_id='$DeviceId' AND agent_hostname='DESKTOP-1302198' AND client_version='3.0.0-ng' ORDER BY id;"
if ($LASTEXITCODE) { throw 'status_log query failed: stop.' }
sqlcmd -S 'localhost\SQLEXPRESS' -d ShiftKioskTest -E -b -Q "IF DB_NAME() <> 'ShiftKioskTest' THROW 50000, 'Wrong database', 1; SELECT id, ts, hostname, agent_username, credential_type, client_version, device_id, method, path, status_code, decision FROM dbo.sec_observation_log WHERE hostname='DESKTOP-1302198' AND ts>='$Since' ORDER BY id;"
if ($LASTEXITCODE) { throw 'Observation query failed: stop.' }
```

Require the intended cycle/agent/new device ID and version **3.0.0-ng** in
status_log, and matching POST `/api/status` **device_token / 200 / allow** in
sec_observation_log. Inspect **all** hostname observations, not just device-token
successes: legacy_key fallback is **not acceptance**. Allow the buffered audit
flush to complete before concluding there is no observation. Do not use
`device list.last_seen` as proof; no live database query is required.

### (e-live) MAIN Cloud PC: verify production observations, then retire old device

**Responsible session: cloud pwsh 7**, operator-only **read** commands after
the laptop S69307 cycle. These reads are not authorized/executed by this delivery.
The actual SQL instance is taken from the live config, not guessed.
These commands are documented, **not executed for this delivery**:

```powershell
$ErrorActionPreference = 'Stop'; $Receipt = Get-Content -LiteralPath 'C:\ProgramData\ShiftKioskLiveRollout-1302198\receipt.json' -Raw | ConvertFrom-Json; $DeviceId = $Receipt.device_id; $Since = $Receipt.since; if ($DeviceId -notmatch '^[A-Za-z0-9_-]+$' -or $Since -notmatch '^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$' -or $Receipt.database -ne 'ShiftKioskDB') { throw 'Invalid live receipt.' }
$Ini = Get-Content -LiteralPath 'C:\ShiftKiosk\server\server_config.ini' -Raw; $DbBlock = [regex]::Match($Ini, '(?ms)^\s*\[Database\]\s*\r?\n(.*?)(?=^\s*\[|\z)').Groups[1].Value; $SqlServer = [regex]::Match($DbBlock, '(?m)^\s*server\s*=\s*([^\r\n]+)').Groups[1].Value.Trim(); $Database = [regex]::Match($DbBlock, '(?m)^\s*database\s*=\s*([^\r\n]+)').Groups[1].Value.Trim(); if (-not $SqlServer -or $Database -ne 'ShiftKioskDB') { throw 'Unexpected live database config.' }
sqlcmd -S $SqlServer -d ShiftKioskDB -E -b -Q "IF DB_NAME() <> 'ShiftKioskDB' THROW 50000, 'Wrong database', 1; IF NOT EXISTS (SELECT 1 FROM dbo.status_log WHERE device_id='$DeviceId' AND agent_hostname='DESKTOP-1302198' AND agent_username='S69307' AND client_version='3.0.0-ng') THROW 50001, 'New device/version evidence absent', 1; SELECT id, agent_username, agent_hostname, status, agent_timestamp, server_received, client_version, device_id FROM dbo.status_log WHERE device_id='$DeviceId' AND agent_hostname='DESKTOP-1302198' AND client_version='3.0.0-ng' ORDER BY id;"
if ($LASTEXITCODE) { throw 'Live status_log read failed: stop.' }
sqlcmd -S $SqlServer -d ShiftKioskDB -E -b -Q "IF DB_NAME() <> 'ShiftKioskDB' THROW 50000, 'Wrong database', 1; IF NOT EXISTS (SELECT 1 FROM dbo.sec_observation_log WHERE hostname='DESKTOP-1302198' AND device_id='$DeviceId' AND agent_username='S69307' AND client_version='3.0.0-ng' AND credential_type='device_token' AND method='POST' AND path='/api/status' AND status_code=200 AND ts>='$Since') THROW 50002, 'Device-token HTTP 200 evidence absent', 1; SELECT id, ts, hostname, agent_username, credential_type, client_version, device_id, method, path, status_code, decision FROM dbo.sec_observation_log WHERE hostname='DESKTOP-1302198' AND ts>='$Since' ORDER BY id;"
if ($LASTEXITCODE) { throw 'Live observation read failed: stop.' }
```

Require version **3.0.0-ng**, the **new device_id** and intended agent/status
cycle in status_log, matching `device_token / 200 / allow` POST `/api/status`
in sec_observation_log. Inspect legacy_key observations too: fallback is not
success. Audit flushing is buffered; `last_seen` is not proof.
Windows integrated SQL read access is required; if denied, authorization under
the operator's account is **nije utvrđeno**; do not improvise credentials.

After both queries succeed, inspect the returned intended S69307 status cycle
and absence of fallback during that cycle. **Only after acceptance PASS**,
the same **cloud pwsh 7** operator deletes the two new transport copies, retains
the receipt, and retires **only** the superseded device. No automatic success is
claimed by listing rows; incomplete cycle/legacy fallback means STOP.
For this laptop the prior active ID recorded on 2026-10-03 is
**iNf8-aq1u50U-KGH**; confirm it is the old laptop device, not the new receipt ID.
In the same cloud-PC **pwsh 7** session, after that operator confirmation:

```powershell
$p = 'C:\ProgramData\ShiftKioskLiveRollout-1302198\DESKTOP-1302198.token.json'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }; $p = 'C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM\DESKTOP-1302198.token.json'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
$OldDeviceId = 'iNf8-aq1u50U-KGH'; if ($OldDeviceId -eq $DeviceId) { throw 'Do not revoke the accepted new device.' }; & 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe' 'C:\ShiftKiosk_secure\tools\admin_cli.py' --config 'C:\ShiftKiosk\server\server_config.ini' --i-mean-production device revoke --device-id $OldDeviceId
if ($LASTEXITCODE) { throw 'Old-device retirement failed.' }
```

Revocation does not shut down a legacy-key kiosk or stop a scheduled task.
Retire the old **laptop** task separately; cleanup (a) already removes it here.
Do not apply this laptop cleanup to the 60 operating legacy kiosks.
Then responsibility switches to **laptop admin Windows PowerShell 5.1 / LAPSADMIN**:
perform (f)'s laptop transport cleanup and **Recovery disposal** below,
deleting `C:\ProgramData\ShiftKioskRecovery-1302198` only after acceptance/sign-off.
It contains old key/token and must not be retained after the test is closed.

### (f) Delete transport tokens, not the installed credential

Installer success already removes the laptop transport token. In elevated
laptop **Windows PowerShell 5.1 / LAPSADMIN**, keep installed
`C:\ShiftKioskNG\device.token.json`:

```powershell
Assert-TestLaptop; $p = 'C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM\DESKTOP-1302198.token.json'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
```

Cloud-PC **pwsh**, only after acceptance:

```powershell
$p = 'C:\ShiftKiosk\KIOSK NOVI SA ZASTITOM\DESKTOP-1302198.token.json'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
```

For **(b-live)** also delete the explicit enrollment transport file in cloud
**pwsh 7** (retain its nonsecret receipt):

```powershell
$p = 'C:\ProgramData\ShiftKioskLiveRollout-1302198\DESKTOP-1302198.token.json'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
```

Delete any **specifically identified** additional transport copy through its
approved transfer tool; no broad token search/deletion. Retain the guarded
recovery and receipt until rollback is no longer needed; config still makes
the package sensitive. A later reinstall needs a separate transport copy.
**No token file may remain in OneDrive, including synced Desktop, even AFTER
installation.** Remove any individually identified accidental copy and its
sync/recycle-bin residue under the approved corporate procedure; that procedure
is **nije utvrđeno** here. Never use OneDrive to transport the token in the first place.

### (g) Rollback: restore what cleanup removed, not just uninstall NG

The side-by-side uninstaller alone cannot restore a wiped old client/Python.
Use laptop **Administrator: Windows PowerShell 5.1 / LAPSADMIN**; redefine the guard (same
single-line function from (a)) and set `$Recovery` to the same fixed path:

```powershell
$ErrorActionPreference = 'Stop'; function Assert-TestLaptop { if ($env:COMPUTERNAME -ine 'DESKTOP-1302198') { throw 'Wrong computer.' }; if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator required.' } }; Assert-TestLaptop; $Recovery = 'C:\ProgramData\ShiftKioskRecovery-1302198'; if (-not (Test-Path -LiteralPath "$Recovery\tasks.json")) { throw 'No rollback archive: stop.' }
Assert-TestLaptop; if (Test-Path -LiteralPath 'C:\ShiftKioskNG\uninstall_kiosk_ng.bat') { Set-Location -LiteralPath $env:TEMP; & $env:ComSpec /d /c 'C:\ShiftKioskNG\uninstall_kiosk_ng.bat'; if ($LASTEXITCODE) { throw 'NG uninstall failed.' } }; if (Test-Path -LiteralPath 'C:\ShiftKioskNG') { throw 'NG remains: stop before restore.' }
Assert-TestLaptop; foreach ($b in @(Get-Content -LiteralPath "$Recovery\python.json" -Raw | ConvertFrom-Json)) { $p = Start-Process -FilePath $b.Installer -ArgumentList "/quiet InstallAllUsers=$($b.AllUsers)" -Wait -PassThru; if ($p.ExitCode -notin @(0, 3010)) { throw "Original Python reinstall failed: $($p.ExitCode)" }; if ($p.ExitCode -eq 3010) { throw 'Reboot required before restoring tasks.' } }
Assert-TestLaptop; foreach ($p in @(Get-Content -LiteralPath "$Recovery\python-files.json" -Raw | ConvertFrom-Json)) { if (-not (Test-Path -LiteralPath (Join-Path $p.Original 'python.exe'))) { throw 'Original interpreter path not restored: stop; do not guess task paths.' }; Copy-Item -Path (Join-Path $p.Saved '*') -Destination $p.Original -Recurse -Force }
Assert-TestLaptop; foreach ($p in @(Get-Content -LiteralPath "$Recovery\folders.json" -Raw | ConvertFrom-Json)) { if ($p -notin @('C:\ShiftKiosk', 'C:\ShiftKioskNG') -or (Test-Path -LiteralPath $p)) { throw 'Unexpected/existing restore target.' }; New-Item -ItemType Directory -Path $p | Out-Null; & icacls $p /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' '*S-1-5-18:(OI)(CI)(F)' | Out-Null; if ($LASTEXITCODE) { throw 'Cannot protect restored credentials before copying.' }; Copy-Item -Path (Join-Path (Join-Path $Recovery (Split-Path $p -Leaf)) '*') -Destination $p -Recurse -Force }
Assert-TestLaptop; if (Test-Path -LiteralPath 'C:\ShiftKioskNG\device.token.json') { & icacls 'C:\ShiftKioskNG\device.token.json' /inheritance:r /grant:r '*S-1-5-32-544:(F)' '*S-1-5-18:(F)' | Out-Null; if ($LASTEXITCODE) { throw 'Restored token ACL failed.' } }
Assert-TestLaptop; foreach ($a in @(Get-Content -LiteralPath "$Recovery\acls.json" -Raw | ConvertFrom-Json)) { if ($a.Path -eq 'C:\ShiftKiosk' -or $a.Path.StartsWith('C:\ShiftKiosk\', [StringComparison]::OrdinalIgnoreCase)) { $acl = New-Object Security.AccessControl.FileSecurity; if ($a.Directory) { $acl = New-Object Security.AccessControl.DirectorySecurity }; $acl.SetSecurityDescriptorSddlForm($a.Sddl); Set-Acl -LiteralPath $a.Path -AclObject $acl } }
Assert-TestLaptop; $Installer = 'C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM\kiosk-ng\install_kiosk_ng.ps1'; $tokens = $null; $errors = $null; $ast = [Management.Automation.Language.Parser]::ParseFile($Installer, [ref]$tokens, [ref]$errors); if ($errors.Count) { throw 'Cannot read ACL helper.' }; $f = $ast.Find({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] -and $args[0].Name -eq 'Set-CodeAcl' }, $true); if (-not $f) { throw 'ACL helper missing.' }; . ([scriptblock]::Create($f.Extent.Text)); if (Test-Path -LiteralPath 'C:\ShiftKioskNG') { Set-CodeAcl 'C:\ShiftKioskNG' $true; foreach ($item in Get-ChildItem -LiteralPath 'C:\ShiftKioskNG' -Recurse -Force) { if ($item.Name -ne 'device.token.json') { Set-CodeAcl $item.FullName $item.PSIsContainer } } }
Assert-TestLaptop; foreach ($s in @(Get-Content -LiteralPath "$Recovery\shortcuts.json" -Raw | ConvertFrom-Json)) { Copy-Item -LiteralPath $s.Saved -Destination $s.Original -Force }; foreach ($r in @(Get-Content -LiteralPath "$Recovery\run.json" -Raw | ConvertFrom-Json)) { New-ItemProperty -LiteralPath $r.Path -Name $r.Name -Value $r.Value -PropertyType $r.Kind -Force | Out-Null }
Assert-TestLaptop; foreach ($t in @(Get-Content -LiteralPath "$Recovery\tasks.json" -Raw | ConvertFrom-Json)) { Register-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Xml (Get-Content -LiteralPath "$Recovery\Tasks\$($t.TaskName).xml" -Raw) -Force | Out-Null }
```

Stop on missing original interpreter path/credentials. Verify original task
actions and logoff/logon behavior before starting restored clients. Do not
start both old and NG UI tasks as steady state. This file-based rollback and
the cleanup are **not laptop-tested**; restored historical RunLevel/vendor
permissions are not represented as newly hardened.
For optional **(b)**, on the cloud PC retire **only this newly enrolled test device**, using the
retained receipt and test config (not the previously active production device):

```powershell
$r = Get-Content -LiteralPath 'C:\ProgramData\ShiftKioskTestRollout\receipt.json' -Raw | ConvertFrom-Json; & 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe' 'C:\ShiftKiosk_secure\tools\admin_cli.py' --config 'C:\ProgramData\ShiftKioskTestRollout\server_config.test.ini' device revoke --device-id $r.device_id
if ($LASTEXITCODE) { throw 'Test-device revocation failed.' }
```

For **(b-live) rollback**, cloud-PC **pwsh 7**, retire only the NEW receipt
device after restoring the old installation; do not confuse with (e-live)'s old ID:

```powershell
$r = Get-Content -LiteralPath 'C:\ProgramData\ShiftKioskLiveRollout-1302198\receipt.json' -Raw | ConvertFrom-Json; & 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe' 'C:\ShiftKiosk_secure\tools\admin_cli.py' --config 'C:\ShiftKiosk\server\server_config.ini' --i-mean-production device revoke --device-id $r.device_id
if ($LASTEXITCODE) { throw 'New live-device rollback revocation failed.' }
```

If the old device was already revoked, restoring its token does **not** reactivate
it; legacy fallback is not renewed device-token proof. Recovery of its
device-token acceptance is **nije utvrđeno** by these rollback commands.

### Recovery disposal and Windows PowerShell 5.1 compatibility

`C:\ProgramData\ShiftKioskRecovery-1302198` contains **old credentials: legacy
key AND device token**, plus Python/task/shortcut backups. Keep admin/SYSTEM ACLs
only while testing/rollback is needed. **Delete it after the test is finished
and acceptance or rollback is signed off**. In laptop admin **Windows PowerShell 5.1**,
redefine `Assert-TestLaptop` from (a) if this is a new session, then:

```powershell
Assert-TestLaptop; $Recovery = 'C:\ProgramData\ShiftKioskRecovery-1302198'; if (Test-Path -LiteralPath $Recovery) { if (@(Get-Item -LiteralPath $Recovery; Get-ChildItem -LiteralPath $Recovery -Recurse -Force).Where({ $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count) { throw 'Unexpected recovery reparse point: stop.' }; Remove-Item -LiteralPath 'C:\ProgramData\ShiftKioskRecovery-1302198' -Recurse -Force }
```

All laptop lines in (a), (c), (d), (f), (g) and disposal are 5.1-compatible:
`.Where()` exists since PowerShell 4; `ConvertTo-Json -InputObject`, `Get-Content
-Raw`, `$ErrorActionPreference='Stop'`, `Start-Process -ArgumentList` and
`Set-Content -Encoding Unicode` exist in 5.1. No laptop line uses `utf8NoBOM`,
`ConvertTo-Json -AsArray`, pwsh, or PowerShell 7-only syntax. UTF-16LE task XML
is read by `Get-Content -Raw`; JSON metadata is written/read in the same 5.1
environment. Native command exit codes need explicit `$LASTEXITCODE` checks;
`$ErrorActionPreference` alone does not handle them. Full laptop execution
remains untested; the requested validation is **syntax-only**, not acceptance.

### KORACI OPERATERA

1. Cloud pwsh 7: (b-live) već izvršen, TsJLW-4YaebanYP5; ne ponavljaj enroll.
2. Laptop admin Windows PowerShell 5.1 / LAPSADMIN: hostname, recovery, čišćenje (a).
3. Laptop običan korisnik S69307: TeamViewer prenos u C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM.
4. Laptop admin Windows PowerShell 5.1 / LAPSADMIN: provera putanje, ACL, URL/TLS (c).
5. Laptop admin cmd / LAPSADMIN: instalater iz C:\Users\S69307\Downloads\KIOSK NOVI SA ZASTITOM (d).
6. Laptop običan korisnik S69307: UI/log i ON_SHIFT/PAUSE/ON_SHIFT/OFF.
7. Laptop admin Windows PowerShell 5.1 / LAPSADMIN: provera Limited UI, SYSTEM brokera i ACL.
8. Cloud pwsh 7: novi device_id/3.0.0-ng u status_log i device_token u sec_observation_log (e-live).
9. Cloud pwsh 7: posle PASS obriši transport tokene i opozovi samo iNf8-aq1u50U-KGH.
10. Laptop admin Windows PowerShell 5.1 / LAPSADMIN: ukloni transport token; po zatvaranju testa obriši recovery.
11. Laptop admin Windows PowerShell 5.1 / LAPSADMIN: ako neuspešno, rollback (g) pre brisanja recovery.
12. Cloud pwsh 7: pri rollback-u opozovi samo novi uređaj prema (g).

## HOTFIX NA LAPTOPU

**Prepared, not laptop-applied:** cloud folder contains exactly two matching
secure-source files with normal inherited ACLs. One mocked local regression
passed (busy -> missing gap -> device; persistent missing -> legacy at 3s;
next call immediately device; connected empty response -> no legacy replay).
Hotfix instructions parsed in Windows PowerShell 5.1 and pwsh 7; no live request,
SQL, task/broker/server restart, enroll, token/config/package/recovery modification
or full suite executed by this task.

### Cause and supplied evidence (2026-10-03 20:00)

Confirmed code defect in pre-hotfix `ngtransport.py:100-110`: one
`FileNotFoundError` immediately selects legacy and sets a **30-second shared
negative cache**; all calls during that period skip opening the pipe. Busy
exhaustion also sets that cache. The log **does not prove the pipe was absent
for 17 seconds**: no check occurs for cached calls.
The supplied sequence is consistent with that exact defect: missing reported
20:00:40, three legacy POSTs 20:00:40/50/57, device route again 20:01:14.

`broker.py` creates **one** synchronous pipe instance per `_serve_one`, despite
`PIPE_UNLIMITED_INSTANCES`; it processes upstream/read/write/FlushFileBuffers,
disconnects/closes, and only then recreates the listener. There can be busy
periods and a short no-instance window. Opening/closing without a request makes
ReadFile return no data/broken pipe; the instance is closed and recreated.
No separate pipe-presence probe is used by the UI. UI startup identity is a
background thread (`main_kiosk.py:460,861`); the retry worker also calls health
(`main_kiosk.py:738-747`), while foreground GETs and POSTs execute. Thus concurrent
pipe attempts are possible; their precise interleaving at 20:00:40 **nije utvrđeno**.
The broker PID stayed alive per operator evidence; this is not a proven crash.
Exact triggering Win32 error/OS timing **nije utvrđeno** (old log omitted it).
The older row **1919 / 11:47:57 UTC** may fit the same failure mode, but its
route/trigger **nije utvrđeno**; it is not retroactively resolved.

Hotfix: acquire the real connection with CreateFileW (retain Win32 busy vs
missing codes; no open/close probe), retry busy/missing every 150ms for **at most
3 seconds** using monotonic time, **no negative cache**. Each new call probes
by connecting again. Legacy remains when acquisition cannot succeed in that
window; NG client_version stays 3.0.0-ng. After a connection error following
write, log delivery unknown and use the existing UI queue, not an immediate
duplicate legacy POST. Read/write/upstream handling retains existing synchronous
behavior; the 3-second bound applies to **connection acquisition**, not a new
response timeout. A broker genuinely stuck/busy longer than the bound can still
trigger the continuity fallback; no claim guarantees device-token delivery
under arbitrary upstream stalls. Broker's existing 401/403 credential fallback
is unchanged to avoid locking out deployed clients.
UI logs distinguish **pipe busy/retry**, **pipe missing**, **broker error**;
broker logs processed request timestamp (logging formatter), allow-listed
path, HTTP/outcome/route/queue state and duration, never request body/key/token.
Broker concurrency/protocol/identity binding and six server endpoints unchanged.

Operator facts: kiosk.log OFF device 20:00:30; missing/legacy-direct 20:00:40,
20:00:50, 20:00:57; OFF device 20:01:14. status_log **1924/1928 OFF** device
**TsJLW-4YaebanYP5**, **1925 ON_SHIFT / 1926 PAUSE / 1927 ON_SHIFT** device NULL,
version 3.0.0-ng; observation legacy POST IDs **9806/9812/9817**.
Preceding broker GETs all device-token 200; continuous broker PID from 19:59:13,
313-byte start-only log and empty broker queue. These facts were supplied,
not queried/reproduced live by this task.

### 1. TeamViewer transfer — laptop ordinary user S69307

Cloud hotfix folder **`C:\ShiftKiosk\KIOSK_HOTFIX_20261003`** contains only
**broker.py / ngtransport.py**, with ordinary inherited ACLs, no config/token.
Copy with **TeamViewer** to
**`C:\Users\S69307\Downloads\KIOSK_HOTFIX_20261003`**; never OneDrive.
No old package/ZIP/token/recovery was modified to prepare this folder.

### 2. Apply — laptop admin Windows PowerShell 5.1 / LAPSADMIN

One line at a time, same session, STOP on any error. This restarts only the
laptop NG tasks/processes, **not** any server. These commands are instructions,
not executed on the laptop by this task. Keep backup until acceptance/rollback;
do not run the clean-install cleanup or recovery disposal before acceptance.

```powershell
$ErrorActionPreference = 'Stop'; function Assert-TestLaptop { if ($env:COMPUTERNAME -ine 'DESKTOP-1302198') { throw 'Wrong computer.' }; if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator required.' } }; Assert-TestLaptop
$Source = 'C:\Users\S69307\Downloads\KIOSK_HOTFIX_20261003'; $Target = 'C:\ShiftKioskNG'; $Backup = 'C:\ProgramData\ShiftKioskRecovery-1302198\hotfix-backup'; $Files = @('broker.py', 'ngtransport.py'); if (Test-Path -LiteralPath $Backup) { throw 'Backup already exists: stop, do not overwrite.' }; if (@(Compare-Object $Files @(Get-ChildItem -LiteralPath $Source -Force -File | Select-Object -ExpandProperty Name)).Count -or @(Get-ChildItem -LiteralPath $Source -Force -Directory).Count) { throw 'Hotfix must contain exactly broker.py and ngtransport.py.' }; foreach ($f in $Files) { if (-not (Test-Path -LiteralPath (Join-Path $Target $f) -PathType Leaf)) { throw 'Existing NG file missing.' } }
Assert-TestLaptop; foreach ($p in @($Source, $Target, 'C:\ProgramData\ShiftKioskRecovery-1302198')) { if (Test-Path -LiteralPath $p) { $a = Get-Item -LiteralPath $p; while ($a) { if ($a.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Junction/link forbidden.' }; $a = $a.Parent }; if (@(Get-ChildItem -LiteralPath $p -Recurse -Force).Where({ $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count) { throw 'Reparse point found: stop.' } } }; if ($Source -match '(?i)OneDrive') { throw 'OneDrive forbidden.' }
Assert-TestLaptop; foreach ($name in @('ShiftKioskNG-Broker', 'ShiftKioskNG-UI')) { $task = Get-ScheduledTask -TaskName $name; Stop-ScheduledTask -InputObject $task }; Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('python.exe', 'pythonw.exe') -and $_.CommandLine -match '(?i)(?:^|["\s])C:\\ShiftKioskNG\\(?:broker|main_kiosk)\.py(?:$|["\s])' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Assert-TestLaptop; New-Item -ItemType Directory -Path $Backup -Force | Out-Null; & icacls $Backup /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' '*S-1-5-18:(OI)(CI)(F)' | Out-Null; if ($LASTEXITCODE) { throw 'Backup ACL failed.' }; foreach ($f in $Files) { Copy-Item -LiteralPath (Join-Path $Target $f) -Destination (Join-Path $Backup $f) }; $SavedAcls = @($Files | ForEach-Object { @{ Name = $_; Sddl = (Get-Acl -LiteralPath (Join-Path $Target $_)).Sddl } }); ConvertTo-Json -InputObject $SavedAcls | Set-Content -LiteralPath (Join-Path $Backup 'acls.json') -Encoding Unicode
Assert-TestLaptop; foreach ($f in $Files) { $p = Join-Path $Target $f; Copy-Item -LiteralPath (Join-Path $Source $f) -Destination $p -Force; $acl = New-Object Security.AccessControl.FileSecurity; $acl.SetAccessRuleProtection($true, $false); $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544'))); foreach ($sid in @('S-1-5-18', 'S-1-5-32-544')) { $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier($sid)), [Security.AccessControl.FileSystemRights]::FullControl, [Security.AccessControl.AccessControlType]::Allow))) }; $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-545')), [Security.AccessControl.FileSystemRights]::ReadAndExecute, [Security.AccessControl.AccessControlType]::Allow))); Set-Acl -LiteralPath $p -AclObject $acl; if ((Get-FileHash -LiteralPath $p).Hash -ne (Get-FileHash -LiteralPath (Join-Path $Source $f)).Hash) { throw 'Hotfix copy hash mismatch.' } }
Assert-TestLaptop; Start-ScheduledTask -TaskName 'ShiftKioskNG-Broker'; Start-Sleep -Seconds 3; $Broker = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('python.exe', 'pythonw.exe') -and $_.CommandLine -match '(?i)(?:^|["\s])C:\\ShiftKioskNG\\broker\.py(?:$|["\s])' }); if ($Broker.Count -ne 1) { throw 'Expected one running broker.py: stop.' }; $Broker | Select-Object ProcessId, CreationDate; & 'C:\Program Files\Python312\python.exe' -E -s 'C:\ShiftKioskNG\kiosk_selfcheck.py' --broker; if ($LASTEXITCODE) { throw 'Broker pipe/device-token-mode check failed.' }
```

Only the two filenames are copied/ACL'd; **device.token.json and config.ini
remain untouched**. Parent code ACL remains as installed (Users RX).
Do not start the UI task from the LAPSADMIN session: it may bind the wrong user.
Rollback if needed: in this same guarded 5.1 session stop the NG tasks/processes
using the stop line above, then restore the two backed-up files and original ACLs:

```powershell
Assert-TestLaptop; foreach ($entry in @(Get-Content -LiteralPath (Join-Path $Backup 'acls.json') -Raw -Encoding Unicode | ConvertFrom-Json)) { if ($entry.Name -notin @('broker.py', 'ngtransport.py')) { throw 'Invalid backup manifest.' }; $p = Join-Path 'C:\ShiftKioskNG' $entry.Name; Copy-Item -LiteralPath (Join-Path $Backup $entry.Name) -Destination $p -Force; $acl = New-Object Security.AccessControl.FileSecurity; $acl.SetSecurityDescriptorSddlForm($entry.Sddl); Set-Acl -LiteralPath $p -AclObject $acl }; Start-ScheduledTask -TaskName 'ShiftKioskNG-Broker'
```

### 3. Cycle — laptop ordinary user S69307

Log off/on as **S69307**, or use Public Desktop **ShiftKioskNG** shortcut.
Record start/end of the new cycle, including UTC interval for server verification
(run these in **S69307 Windows PowerShell 5.1**, before/after the cycle):

```powershell
if ($env:COMPUTERNAME -ine 'DESKTOP-1302198' -or $env:USERNAME -ine 'S69307') { throw 'Use S69307 on the test laptop.' }; [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss')
```

Perform **ON_SHIFT -> PAUSE -> ON_SHIFT -> OFF** once; require four
`status via=device http=200` UI messages and corresponding broker path/outcome/
duration logs. No legacy-direct or queued-only success is acceptance.
Save the UTC bounds/rows; no new timer/shift-start semantics are implied.

### 4. Server acceptance — cloud pwsh 7 operator, later authorized read only

**Not executed by this task (SQL prohibited).** The command below selects the
SQL instance from config without displaying keys. Queries cover the **hotfix cycle**,
not the earlier enrollment interval. Prompted bounds must be those actually
recorded on the laptop; none are guessed.

```powershell
$ErrorActionPreference = 'Stop'; $CycleStart = Read-Host 'Recorded cycle start UTC yyyy-MM-ddTHH:mm:ss'; $CycleEnd = Read-Host 'Recorded cycle end UTC yyyy-MM-ddTHH:mm:ss'; foreach ($v in @($CycleStart, $CycleEnd)) { if ($v -notmatch '^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$') { throw 'Invalid cycle UTC bound.' } }; if ([DateTime]$CycleEnd -le [DateTime]$CycleStart) { throw 'Invalid cycle interval.' }
$Ini = Get-Content -LiteralPath 'C:\ShiftKiosk\server\server_config.ini' -Raw; $DbBlock = [regex]::Match($Ini, '(?ms)^\s*\[Database\]\s*\r?\n(.*?)(?=^\s*\[|\z)').Groups[1].Value; $SqlServer = [regex]::Match($DbBlock, '(?m)^\s*server\s*=\s*([^\r\n]+)').Groups[1].Value.Trim(); $Database = [regex]::Match($DbBlock, '(?m)^\s*database\s*=\s*([^\r\n]+)').Groups[1].Value.Trim(); if (-not $SqlServer -or $Database -ne 'ShiftKioskDB') { throw 'Unexpected database config.' }
sqlcmd -S $SqlServer -d ShiftKioskDB -E -b -Q "IF DB_NAME() <> 'ShiftKioskDB' THROW 50000, 'Wrong database', 1; SELECT id, status, client_version, device_id, agent_timestamp, server_received FROM dbo.status_log WHERE agent_hostname='DESKTOP-1302198' AND agent_username='S69307' AND server_received BETWEEN '$CycleStart' AND '$CycleEnd' ORDER BY id;"
if ($LASTEXITCODE) { throw 'Cycle status read failed.' }
sqlcmd -S $SqlServer -d ShiftKioskDB -E -b -Q "IF DB_NAME() <> 'ShiftKioskDB' THROW 50000, 'Wrong database', 1; SELECT id, ts, credential_type, device_id, client_version, path, status_code FROM dbo.sec_observation_log WHERE hostname='DESKTOP-1302198' AND ts BETWEEN '$CycleStart' AND '$CycleEnd' ORDER BY id; IF EXISTS (SELECT 1 FROM dbo.sec_observation_log WHERE hostname='DESKTOP-1302198' AND credential_type='legacy_key' AND ts BETWEEN '$CycleStart' AND '$CycleEnd') THROW 50001, 'Legacy fallback during hotfix cycle', 1;"
if ($LASTEXITCODE) { throw 'Cycle credential acceptance failed.' }
```

Require exactly the four ordered statuses **ON_SHIFT, PAUSE, ON_SHIFT, OFF**,
all **device_id=TsJLW-4YaebanYP5**, **client_version=3.0.0-ng** in status_log.
Correlate four successful POST `/api/status` observations with **device_token**,
same device/version, HTTP **200**, and **ZERO legacy_key** observations for this
laptop throughout the interval. Wait for buffered audit flush. Missing rows,
extra/queued events or mismatched interval mean acceptance **not proven**, STOP;
do not retire old devices or erase recovery before resolving.
Historical server_received UTC meaning is operator-supplied; if actual row clock
differs, correlate IDs/event timestamps explicitly rather than widening blindly.

## 3. Acceptance and token cleanup

On a later authorized laptop run, verify normal-user logon, log creation,
shortcut and broker identity. Exercise ON_SHIFT/PAUSE/ON_SHIFT/OFF only for a
test identity. Correlate hostname, username, statuses, timestamps,
`client_version=3.0.0-ng` and new device ID in `status_log`; require matching
`sec_observation_log` `credential_type=device_token`, HTTP 200.
No live tests or SQL were executed for this update.

Use observation log for activity: `device list` does not populate `last_seen`.
Investigate legacy fallback instead of accepting it as a device-token success.
The transport logger is now connected to the UI log; direct fallback records
NG client_version rather than the old hardcoded 2.1.1.
Status sends now record broker-reported credential route/HTTP/queue state or
legacy-direct/no-broker-response without logging any key/token. This improves
future diagnosis, not retroactive attribution of the 11:47:57 event.

Verify removal of transport token copies after installation, including server
package copies. Keep installed `C:\ShiftKioskNG\device.token.json` with its
restricted ACL. Config still contains the legacy fallback key, so the whole
package remains sensitive after transport token deletion.
Revoke obsolete devices after acceptance, not the new active one.

## 4. Replace the old client explicitly

NG remains side-by-side. While the old **ShiftKiosk** task remains, both tasks
attempt startup on logon; do not use duplicate clients as steady-state operation.
After NG acceptance, save/export the old task/shortcut for rollback. In an
approved admin session, disable/end/remove only the old **ShiftKiosk** task.
Identify its old process by exact command line
`C:\ShiftKiosk\kiosk\main_kiosk.py` and stop that **PID**, not every Python
process. Remove a shortcut only if it targets the old client; keep
`ShiftKioskNG.lnk`. Check logoff/logon starts only NG.

Do not remove old server directories, shared Python or legacy vendor while
other old components depend on them. Device revocation alone does not retire
an old client: the shared legacy key still works.

## 5. Rollback

Run the retained package's `kiosk-ng\uninstall_kiosk_ng.bat` in elevated cmd.
It removes NG tasks/processes/code and the NG-target shortcut. It preserves
old ShiftKiosk task/files and user logs/queues for diagnosis. It does not revoke
the enrollment or restore an old task deliberately removed during replacement.
Restore the saved old task/shortcut separately where required. On a clean new
kiosk there may be no old client to return to. Revoke retired NG devices only
under an approved operation. Python remains installed.
Code changes can be reverted with their git commit; that does not undo a
future installed package until the prior client is reinstalled.

## Timer and dashboard: first start of the day, not a timezone defect

`server\server.py:494-498` takes **MIN(agent_timestamp)** for ON_SHIFT of the
same day/username and returns `str(row[0])`. It does **not** read `server_received`,
convert to UTC, or synthesize a start timestamp. This is the first ON_SHIFT of
the day, not necessarily the current segment after an OFF.
`db_insert_status` stores the client timestamp unchanged; kiosk sends
`datetime.now().isoformat()` (local wall time). The operator's read-only live
evidence resolves the previously missing source: row **1906**, username
**S69307**, ON_SHIFT, `agent_timestamp=2026-10-03 11:33:37.9525120` **LOCAL**,
`server_received=09:33:35 UTC`, `client_version=2.1.1`. Row **1907** is OFF at
**11:36:21 local**. These facts were supplied, not queried again for this update.

Thus the observed server-resumed kiosk timer and dashboard Check-in
**11:33:37 / Im Dienst 2h47m** are based on the first ON_SHIFT of the day,
even after OFF and a later ON_SHIFT.
`db_get_attendance` similarly selects the day's MIN(agent_timestamp) for
checkin_time and MAX for checkout_time; the dashboard computes current elapsed
wall time from that check-in. This display is not necessarily worked duration
or duration of the current contiguous segment. It is **not a UTC timestamp
mistakenly read as local**. **Namera nepoznata**: source shows the first-day-start
definition, but does not establish whether product intent is cumulative day
presence or a fresh segment per OFF/ON cycle.
Code-path distinction: NG's fresh in-process ON_SHIFT captures local `now`
(`main_kiosk.py:1052,1077`), while startup resume uses the server start
(`main_kiosk.py:1451`). The observed resumed duration is not proof that every
fresh NG process segment always starts from MIN; both existing paths are retained.

Server behavior, API shape, old client and shift-start definition are unchanged.
The speculative offset/DST timer change and its test were removed; the current
endpoint sends local naive strings and no demonstrated client problem requires
that conversion. NG uses the original `datetime.fromisoformat` and local
subtraction. `kiosk_runtime.py` remains **only** for required per-user writable
files and one-time own-user queue migration, not time conversion.

## Pulse WIC 0 versus kiosk Im Dienst 1

`WicAttendance.tsx:821-827` globally counts IDs with ACTIVE **or DONE**, without
a HOME_OFFICE exclusion. A virtual-support ACTIVE row with an employee ID
must contribute. Only the **per-location** `kioskActiveAt` list uses physical
location matching. Kiosk `server.py:2929-2932` Im Dienst counts ACTIVE rows
only. Counts can differ for DONE/filters/snapshots, but virtual support alone
does **not** explain 0 versus 1 for the same unfiltered feed.

The live discrepancy's cause is **not determined** without its response/config
snapshot; Pulse is not yet running the prepared proxy build. No speculative
location/count rewrite was made. One definite backend bug was fixed:
the prepared proxy used to turn a network failure into **200 []**, and log
identifier-stripped feeds yet return 200. It now returns **503/504** on
outage/timeout and **502** on malformed or identifier-less rows, preserving
valid feeds including HOME_OFFICE. The existing frontend handles non-200 as
an error; this is not a claim that the observed live 0 was caused by that code.

## Remaining known items

| Item | Status / cause / next acceptance |
|---|---|
| requests/vendor | **Corrected in code** by removing unused requests/urllib3 imports and all vendor-path insertion; no pip needed |
| UI log/queue ACL | **Corrected in code** with per-user runtime files; clean-machine test pending |
| Shortcut and RunLevel | **Corrected in installer**: separate NG shortcut, UI Limited, replaced protected code DACL/owner; clean-machine test pending |
| Legacy POST 11:47:57 UTC | **Unexplained**. Code has two fallbacks: broker absent/unreachable -> direct legacy, device 401/403 -> broker legacy; these possibilities do not establish which occurred |
| Three legacy POSTs 20:00:40/50/57 | Pre-hotfix immediate missing fallback + shared 30s negative cache proven in code; triggering pipe timing **nije utvrđeno**. Hotfix retries busy/missing up to 3s and never caches absence; one mocked local regression passed. Laptop acceptance pending |
| Hotkey | Code calls OFF and now logs accepted vs queued locally truthfully; **physical hotkey/exit test not performed** |
| Timer definition | Source proven by row 1906 and MIN(agent_timestamp); local first ON_SHIFT of day, no reset after OFF/ON. **Namera nepoznata**, intentionally no server change |
| Pulse live count | **Not determined**; not an expected virtual-location exclusion in the global metric |
| Operations | Profile tool: pwsh -NoProfile -File with absolute path; wait ~20s after authorized server restart before verify_live; avoid pasted multiline if/else fragments; no OneDrive tokens; observation log for activity |

Historical focused results before the operator clarified the timer: **5 new offline tests passed** in
`tests\test_ng_runtime.py` (initial runtime pair, then only the newly added
queue/manifest/diagnostic selectors); parser/ACL-constructor checks for installer
and parser check for builder; standard-library self-check passed (no GUI/network);
Pulse's new
`KioskProxyResponseTests` (1 passed, HTTP handler stub at test URL 8011, no
connection/database). Existing proven scenarios/full suites were not rerun.
No clean-machine install, server/broker launch, live port/tunnel, SQL,
deployment, restart, profile change or push occurred.
The speculative offset/DST test has since been removed with its implementation;
its prior pass is not evidence for the observed timer. Proven installation and
transport scenarios are not rerun for this documentation correction.
Previous timer correction: one mocked local-naive shift-status regression and one
offline PowerShell endpoint guard test passed; current PowerShell sources and
documented pwsh command blocks parsed. No clean-laptop, enrollment, SQL, network
or server run was performed. The installed-token input guard is checked offline.
Previous live-flow documentation update: every standalone PowerShell command line and
the builder parsed using **Windows PowerShell 5.1.26100.9444**, without execution.
Only syntax was checked; no tests, enrollment, SQL, TLS/tunnel contact, server
operation or deployment occurred. The explicit-token assembly path remains
unexecuted; the 2026-10-03 manual proof applies to the supplied production flow.
Latest execution supersedes that historical unexecuted status: exactly **one**
authorized live `admin_cli device enroll`, then builder **-TokenPath** assembly,
completed for **TsJLW-4YaebanYP5**; inventory/configuration inspected with secrets
withheld. Current command checks are syntax-only in Windows PowerShell 5.1
and pwsh 7; no tests or acceptance SQL queries were run. Existing old device
**iNf8-aq1u50U-KGH** remains untouched until the operator's successful acceptance.
