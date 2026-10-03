# Kiosk NG rollout - 2026-10-03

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
| **CORRECTED, NOT CLEAN-MACHINE-TESTED** | Current installer/client: no requests/vendor dependency, protected code DACL/owner, UI Limited, per-user log/queue, separate NG shortcut, explicit-offset timers |
| **FOCUSED TESTS PASSED** | Offline runtime checks: UTC/offset/DST elapsed time, naive legacy wall time, writable user files/no third-party imports, one-time per-user queue migration. Installer/builder parser checks passed. No actual install/enrollment run |
| **UNEXPLAINED / NIJE UTVRDJENO** | Legacy-key `POST /api/status` at **11:47:57 UTC**, and source of observed naive `shift_start=2026-10-03 11:33:37.952512` |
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
... --out <package>\<HOSTNAME>.token.json`. Do not pre-enroll then run it again.
Manual enrollment is an alternative workflow, not an additional step.
Record hostname/device ID, never token contents.

Inputs are explicit environment variables:

```powershell
$env:SHIFTKIOSK_CONFIG = 'C:\ShiftKiosk_secure\server\server_config.test.ini'
$env:SHIFTKIOSK_PACKAGE_URL = 'http://127.0.0.1:8011'
$env:SHIFTKIOSK_PACKAGE_VERIFY_TLS = 'false'
pwsh -NoProfile -File C:\ShiftKiosk_secure\tools\build_kiosk_package.ps1 -Hostname TEST-LAPTOP -OutDir C:\KioskPackages\TEST-LAPTOP
```

This enrollment example was **not executed** for the fix. For later authorized
live packaging, select the actual reachable server URL (not laptop localhost)
and correct config. `ShiftKioskDB` requires explicit
`SHIFTKIOSK_PACKAGE_PRODUCTION=1`; otherwise only `ShiftKioskTest` is accepted.
`SHIFTKIOSK_PACKAGE_PYTHON` can override the server Python executable.
HTTPS requires `verify_tls=true`; fix certificates rather than disabling TLS.

URL, verify_tls and api_key are written into package config; keys are never
printed. Output must be a new directory outside the repository, OneDrive and
junction/symlink ancestors; ACL is Administrators/SYSTEM before secrets are
written. File listing contains paths only. Avoid transcripts/debug traces
which could capture secret variables.

**STOP** on missing prerequisite, ACL or enrollment error. Do not distribute a
partial package. If enrollment committed before file/ACL failure, inspect/revoke
the orphan in a separately authorized operation before retrying.
The builder is syntax-checked, not executed/integration-tested.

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
Clean-machine task/ACL/UI acceptance remains required.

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

## Timestamp investigation: code evidence vs observed values

`server\server.py:494-498` takes **MIN(agent_timestamp)** for ON_SHIFT of the
same day/username and returns `str(row[0])`. It does **not** read `server_received`,
convert to UTC, or synthesize a start timestamp. This is the first ON_SHIFT of
the day, not necessarily the current segment after an OFF.
`db_insert_status` stores the client timestamp unchanged; kiosk sends
`datetime.now().isoformat()` (naive local time). Manual check-in uses server
`datetime.now()`, also naive. Different machine zones can therefore produce
ambiguous wall times; code alone does not identify the zone of an existing row.

Observed facts: timer 2h19m versus about 20m; dashboard check-out 13:57 local,
check-in 11:33:37 UTC-looking; rows 1918 OFF 11:08 and 1919 ON_SHIFT 11:47 UTC,
no stated row at 11:33:37 UTC. **Source/zone of that exact start is not determined.**
Compare `agent_timestamp` (local) separately from `server_received` (UTC);
searching receipt time cannot establish absence of an event-time value.
No arbitrary +2h correction, DB rewrite or use of receipt time as event time
was applied.

The definite client bug is subtraction of a parsed naive/offset timestamp
from naive `datetime.now()`. NG now converts explicit Z/offset timestamps to
aware local times and calculates durations, reminders and auto-logout in UTC,
including DST transitions. Naive legacy strings retain **local wall-time**
interpretation, with a diagnostic log. This fixes explicit-offset handling;
it does **not** claim to fix unidentified naive UTC rows or the older client.
Full resolution of the observed value remains open without event provenance.
Dashboard `new Date(checkin_time)` and `new Date(checkout_time)` likewise treat
naive strings as local; no selective UTC conversion was found there.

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
| Hotkey | Code calls OFF and now logs accepted vs queued locally truthfully; **physical hotkey/exit test not performed** |
| Timer value provenance | **Not determined**; aware-offset conversion tested, naive historical source remains open |
| Pulse live count | **Not determined**; not an expected virtual-location exclusion in the global metric |
| Operations | Profile tool: pwsh -NoProfile -File with absolute path; wait ~20s after authorized server restart before verify_live; avoid pasted multiline if/else fragments; no OneDrive tokens; observation log for activity |

Focused results for this revision: **5 new offline tests passed** in
`tests\test_ng_runtime.py` (initial runtime pair, then only the newly added
queue/manifest/diagnostic selectors); parser/ACL-constructor checks for installer
and parser check for builder; standard-library self-check passed (no GUI/network);
Pulse's new
`KioskProxyResponseTests` (1 passed, HTTP handler stub at test URL 8011, no
connection/database). Existing proven scenarios/full suites were not rerun.
No clean-machine install, server/broker launch, live port/tunnel, SQL,
deployment, restart, profile change or push occurred.
