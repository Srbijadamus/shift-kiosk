# ShiftKiosk — Projektna dokumentacija

**Generisano:** 2026-06-17  
**Autor pregleda koda:** Claude Sonnet 4.6 (čitao svaki fajl pre pisanja)  
**Komentar:** Sve tvrdnje su potkrijepljene citatom fajla+linije ili oznakom `[VERIFIED 2026-06-17]`.  
Stvari koje nisam mogao potvrditi čitanjem koda označene su u sekciji 11 (NEEDS VERIFICATION).

---

## 1. Pregled sistema

ShiftKiosk je dvodelni sistem za evidenciju prisustva na smeni za tim **Infosys E.ON GSD/WIC**.

| Komponenta | Opis |
|---|---|
| **Kiosk klijent** | Python/tkinter desktop aplikacija (`main_kiosk.py` v2.1.1) koja se pokreće na svakom agentovom laptopu pri logovanju. Blokira ekran u fullscreen modu dok agent ne odabere status smene. |
| **FastAPI server** | Centralni backend (`server.py` v2.0.0) koji prima statusne događaje, čuva ih u SQL Serveru, šalje live update-e supervisoru putem WebSocketa i pruža web dashboard. |
| **Supervisor dashboard** | Web UI koji server servira na `/dashboard` — ugrađen direktno u `server.py` kao Python string; nema zasebnih `.html`/`.js` fajlova. |
| **SQL Server baza** | `localhost\SQLEXPRESS` / `ShiftKioskDB`, Windows Authentication (Trusted Connection). |
| **Dev tunel** | `https://ssr7tm2l-8000.euw.devtunnels.ms` — Microsoft devtunnels, pokreće se kao scheduled task `ShiftKioskTunnel`. |

### 1.1 Jezik interfejsa — trajno pravilo

Svaki tekst koji čovek vidi u ovom sistemu je **isključivo engleski ili nemački**, prema prekidaču DE/EN:

- **Dashboard (port 8000):** meniji, naslovi, dugmad, kolone, tabovi, brojači, filteri, dijalog-poruke, tooltip-ovi, placeholder-i, ARIA oznake, upozorenja, prazna stanja i CSV/XLSX zaglavlja.
- **Kiosk program:** svaki tekst koji agent vidi (dugmad, oznake statusa, potvrde, tajmeri, podsetnici, poruke o grešci i povratne informacije).
- **Ne prevodi se i ne preimenuje:** nazivi polja API-ja, vrednosti `agent_group` (`WIC` / `VOICE` / `VWIC` / `BO`) i interni statusni kodovi (`ON_SHIFT`, `SICK_LEAVE`, `EMERGENCY`, `OFF`, `AUTO_LOGOUT`, `PAUSE`).

Srpski, hrvatski i bosanski se ne smeju pojaviti ni na jednom korisniku vidljivom mestu, a jedan prikaz ne sme mešati jezike. Uputstva i administrativne beleške mogu biti na srpskom — to je jezik komunikacije, ne jezika aplikacije; naziv iz uputstva se nikad ne prepisuje u interfejs, nego se prevodi. Ustaljeni nazivi ostaju: `WIC`, `VWIC`, `VOICE`, `BO`, `TL`, `KID`.

Primena:

- Svi tekstovi dashboarda su u rečnicima `I18N.de` / `I18N.en` u `server/server.py`. Podrazumevani tekst uz `data-i18n` je engleski i pri učitavanju se zamenjuje iz rečnika. Novi ključ se dodaje u **oba** rečnika — nikad doslovan tekst u HTML-u.
- Svi tekstovi kioska su u rečnicima `STRINGS["de"]` / `STRINGS["en"]` u `kiosk-ng/main_kiosk.py`.
- CSV/XLSX izvozi primaju parametar `lang` i moraju imati i `en` i `de` skup zaglavlja.
- Alati samo za administratora (`tools/new_kiosk.ps1`, `tools/new_agent.ps1`, `tools/PILOT_STEPS.txt`, `tools/SPISAK.*`) nisu korisniku vidljivi i smeju ostati na srpskom; sve što se prikazuje na kiosku ili dashboardu ne sme.

---

## 2. Arhitektura i tok podataka (ASCII dijagram)

```
  Agent laptop (N laptopova)
  ┌────────────────────────────────────────┐
  │  main_kiosk.py  (v2.1.1)              │
  │  ┌──────────┐   ┌──────────────────┐  │
  │  │ Phase1   │   │ Phase2           │  │
  │  │ (full-   │──>│ (floating        │  │
  │  │  screen) │   │  widget, 520x80) │  │
  │  └──────────┘   └──────────────────┘  │
  │         │ send_status()              │
  │   http_post() → POST /api/status     │
  │   (verify=False; X-API-Key header)   │
  │   Offline: pending_queue.json        │
  │   Retry: svake 30 sekunde           │
  └────────────────────┬───────────────────┘
                       │ HTTPS via devtunnel
                       ▼
  ┌────────────────────────────────────────────────────┐
  │  CPCS69307-SSJE1  (host mašina, korisnik S69307)  │
  │                                                    │
  │  server.py  ←  ShiftKioskServer (AtLogon task)    │
  │  uvicorn 0.0.0.0:8000  reload=False               │
  │      │                                            │
  │      ├─ POST /api/status                          │
  │      │     → db_insert_status()                   │
  │      │     → WebSocket broadcast (live update)    │
  │      │     → Teams/email notifikacija (async)     │
  │      │                                            │
  │      ├─ /dashboard  (HTML/CSS/JS embedded)        │
  │      │     ← WebSocket /ws (push, 30s keepalive)  │
  │      │     ← REST polling (fallback, 60s)         │
  │      │                                            │
  │      └─ pyodbc (Windows Auth, ODBC 18 ili 17)     │
  │             │                                     │
  │             ▼                                     │
  │  SQL Server Express  (localhost\SQLEXPRESS)       │
  │  Database: ShiftKioskDB                           │
  │  Tabele: agents, status_log, wic_centers,         │
  │           manual_actions                          │
  │  Views:  vw_current_status, vw_shift_summary      │
  └────────────────────────────────────────────────────┘

  Supervisor (browser)
  ┌────────────────────────────────┐
  │  /dashboard                    │
  │  ← WebSocket /ws               │
  │  ← REST /api/attendance (60s) │
  └────────────────────────────────┘
```

---

## 3. Inventar fajlova

### C:\ShiftKiosk (izvorni kod i runtime)

| Putanja | Veličina (kiosk inventory 2026-06-17) | Namena |
|---|---|---|
| `server/server.py` | ~100 KB | Glavni server (FastAPI + dashboard HTML) |
| `server/server_config.ini` | mali | Server konfiguracija (DB, auth, notifikacije) |
| `server/server.log` | raste | Server log |
| `kiosk/main_kiosk.py` | 19.991 B | Kiosk klijent v2.1.1 |
| `kiosk/config.ini` | 226 B | Kiosk konfiguracija |
| `kiosk/pending_queue.json` | 2 B (prazno `[]`) | Offline red poruka |
| `kiosk/kiosk.log` | 12.181 B | Kiosk log |
| `kiosk/install_log.txt` | 197 B | Log instalacije kiosk klijenta |
| `scripts/seed_data.py` | srednji | Seed skripta: 68 agenata + 43 WIC centra |
| `deploy/Deploy-Application.ps1` | srednji | Stariji PowerShell deploy (korisnici bez admina) |
| `deploy/SupportFiles/install_requirements.bat` | mali | Batch skripta za pip install requests |
| `deploy/install_kiosk.bat` | mali | **Novi agent installer** — admin bat za MWP uređaje; registruje samo `\ShiftKiosk` task (ne server/tunel taskove) |
| `fix_bash_aslr.ps1` | mali | ASLR exclusion skripta — popravlja Cygwin fork problem (`0xC0000142`) na mašinama sa Mandatory ASLR (Intune/GPO) |
| `deploy/Files/main_kiosk.py` | kopija | Kiosk za deploy (Deploy-Application.ps1) |
| `deploy/Files/config.ini` | kopija | Config za deploy |
| `deploy/Files/python-3.12.10-amd64.exe` | ~25 MB | Python installer (stariji deploy) |
| `README.md` | srednji | Opšti opis projekta |
| `CHANGELOG.md` | srednji | Istorija izmena po sesijama |
| `CODE_OVERVIEW.md` | srednji | Pregled koda (može biti zastareo) |
| `requirements.txt` | mali | `fastapi, uvicorn, pyodbc, openpyxl, httpx, requests` |
| `_dbscan.py` | mali | Dev alat: skenira da li postoji SQLite fajl u projektu |
| `fix.py` | mali | One-off script za patching Deploy-Application.ps1 (primenjen) |
| `diagnostic_report.txt` | srednji | PowerShell transcript dijagnoze (2026-06-17) |
| `kiosk_inventory_report.txt` | srednji | PowerShell transcript inventara kiosk foldera (2026-06-17) |
| `deploy_log.txt` | mali | Log deploy operacija |
| `backup/2026-05-28_17-07/` | više fajlova | Backup servera i kioska od 2026-05-28 |
| `backup/2026-05-28_22-44/server.py` | kopija | Backup server.py |
| `.gitignore` | mali | Git exclusion rules |

### C:\ShiftKiosk_Deploy (deployment paket za agentove laptopove)

| Putanja | Veličina | Namena |
|---|---|---|
| `python-3.12.4.exe` | ~25.5 MB | Python 3.12.4 installer za agentove laptopove |
| `app/main_kiosk.py` | kopija | Kiosk klijent za instalaciju |
| `app/config.ini` | 226 B | Config za kiosk (tunel URL + API ključ) |
| `install.ps1` | ~4 KB | **Admin** installer (kreirano 2026-06-17) |
| `README.txt` | mali | Uputstvo za deployment |
| `wheels/requests-2.34.2-py3-none-any.whl` | | Offline pip |
| `wheels/certifi-2026.6.17-py3-none-any.whl` | | Offline pip |
| `wheels/charset_normalizer-3.4.7-cp312-cp312-win32.whl` | | Offline pip (cp312 win32) |
| `wheels/idna-3.18-py3-none-any.whl` | | Offline pip |
| `wheels/urllib3-2.7.0-py3-none-any.whl` | | Offline pip |

> **Napomena — README.txt nepodudarnost:** `README.txt` govori o verziji bez admina za obične korisnike (old install.ps1 koji je obrisan). Trenutni `install.ps1` je **admin** verzija. README.txt treba ažurirati.

---

## 4. Server (`server/server.py`)

**Verzija:** 2.0.0 (server.py linija 2 i linija 550)  
**Framework:** FastAPI sa CORS middleware (allow_origins=`*`) (linija 550–551)  
**Runtime:** `uvicorn.run("server:app", host=host, port=port, reload=False)` (linija 1580)  
**Log:** `C:/ShiftKiosk/server/server.log` (linija 20)  
**Python:** 32-bitni (`Python312-32`) — neophodan zbog 32-bitnog ODBC drajvera (`ODBC Driver 17 for SQL Server`); putanja: `C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe`

### 4.1 Baza podataka — konekcija

```python
# server.py linija 70–78
def get_conn():
    for drv in ["ODBC Driver 18 for SQL Server",
                "ODBC Driver 17 for SQL Server",
                DB_DRIVER]:               # fallback iz config
        try:
            return pyodbc.connect(
                f"DRIVER={{{drv}}};SERVER={DB_SERVER};DATABASE={DB_NAME};"
                f"Trusted_Connection=yes;TrustServerCertificate=yes;", timeout=5)
        except: ...
```

Pokušava drajvere redom: ODBC 18, ODBC 17, pa vrednost iz `server_config.ini`.  
**Nema lozinke** — koristi Windows Authentication (Trusted Connection).

### 4.2 Auth i session tokeni

```python
# server.py linija 52–65
SESSION_TTL = 28800  # 8 sati

def _issue_session_token():
    ts = str(int(time.time()))
    sig = hmac.new(API_KEY.encode(), ts.encode(), hashlib.sha256).hexdigest()
    return f"{ts}.{sig}"

def _verify_session_token(token):
    ts_str, sig = token.split(".", 1)
    if time.time() - int(ts_str) > SESSION_TTL: return False
    expected = hmac.new(API_KEY.encode(), ts_str.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)
```

`verify_api_key` dependency (linija 553–560) prihvata:
1. `X-API-Key` header jednak master ključu
2. `X-API-Key` header sa validnim session tokenom
3. `?token=` query param sa validnim session tokenom (za `window.open()` export)

Dashboard JS poziva `GET /api/session` pri učitavanju stranice i dobija session token — **master API ključ nikad ne dolazi do browsera**.

### 4.3 API rute (sve sa linijama iz server.py)

| Metoda | Putanja | Auth | Linija | Opis |
|---|---|---|---|---|
| GET | `/health` | Ne | 583 | Liveness check; vraća `{status:"ok", server_time}` |
| GET | `/api/session` | Ne | 587 | Izdaje HMAC session token (8h TTL) |
| POST | `/api/status` | Da | 591 | Prima statusni event od kiosk klijenta; broadcast WS; notifikacije |
| POST | `/api/import-agents` | Da | 618 | Upload `.xlsx` za bulk UPSERT agenata |
| GET | `/api/agents` | Ne | 628 | Lista agenata; params: `?tl=&active=` |
| GET | `/api/teams` | Ne | 632 | Lista distinktnih team leadera (bez null/praznih) |
| GET | `/api/attendance` | Ne | 636 | Live attendance; params: `?date=&tl=`; try/except → `[]` na grešci |
| POST | `/api/manual-checkin` | Da | 644 | Supervisor ručni check-in |
| POST | `/api/manual-logout` | Da | 662 | Supervisor ručni logout |
| POST | `/api/emergency/ack/{id}` | Da | 680 | Acknowledge emergency i automatski logout |
| GET | `/api/audit-log` | Da | 699 | Lista `manual_actions` sa `agents.full_name` |
| GET | `/api/history` | Da | 702 | Raw `status_log`; params: `?date=&status=` |
| GET | `/api/stats` | Da | 706 | Brojevi po statusu iz `vw_current_status` |
| GET | `/api/summary` | Da | 709 | Shift summary iz `vw_shift_summary`; param: `?date=` |
| GET | `/api/export/csv` | Da | 713 | Download `status_log` kao CSV |
| GET | `/api/export/attendance/csv` | Da | 725 | Download attendance kao CSV |
| GET | `/api/export/summary/csv` | Da | 736 | Download summary kao CSV (bilingvalni headeri) |
| GET | `/api/agents/export/csv` | Da | 758 | Download lista agenata kao CSV |
| GET | `/api/wic-centers` | Da | 784 | Lista aktivnih WIC centara |
| POST | `/api/wic-centers` | Da | 788 | Kreiranje WIC centra |
| PUT | `/api/wic-centers/{id}` | Da | 801 | Ažuriranje WIC centra |
| DELETE | `/api/wic-centers/{id}` | Da | 814 | Soft-delete WIC centra (active=0) |
| GET | `/api/wic-coverage` | Da | 822 | WIC coverage report; params: `?date=&wic_id=` |
| GET | `/api/wic-coverage/export/xlsx` | Da | 828 | Download WIC coverage kao Excel (zelena/crvena) |
| GET | `/api/agents-template` | Ne | 852 | Download prazan Excel template za import |
| WS | `/ws` | Ne | 862 | WebSocket za live push; keepalive ping svake 30s |
| GET | `/dashboard` | Ne | 1573 | Servira embedded HTML dashboard |

### 4.4 WebSocket `/ws`

Lokacija: server.py linija 862–878.

- Pri konekciji: šalje `{"type":"initial_state", "agents":[...], "stats":{...}, "teams":[...]}`
- Keepalive: `{"type":"ping"}` svake 30 sekunde
- Broadcast na status event: `{"type":"update", "agents":[...], "stats":{...}}`
- Broadcast na manual akciju: `{"type":"manual_action", ...}`
- Broadcast na emergency ack: `{"type":"emergency_acked", ...}`

### 4.5 DB migracije (`db_init()`, linija 226–275)

`db_init()` se poziva pri startu servera (linija 542–545). Vrši **idempotentne** migracije:

**Na tabeli `agents`** (IF NOT EXISTS ALTER TABLE):
- `primary_kid NVARCHAR(20)` (linija 229)
- `secondary_kid NVARCHAR(20)` (linija 230)
- `infosys_email NVARCHAR(200)` (linija 231)
- `eon_email NVARCHAR(200)` (linija 232)
- `wic_location NVARCHAR(500)` (linija 233)

**Tabela `wic_centers`** (linija 243–256): detektuje staru shemu (`open_time` kolona) → briše i kreira novu.

**Na tabeli `status_log`** (best-effort, linija 259–274):
- `server_received DATETIME DEFAULT GETDATE()`
- `emergency_acked BIT DEFAULT 0`
- `emergency_acked_by NVARCHAR(200)`
- `teams_sent BIT DEFAULT 0`
- `email_sent BIT DEFAULT 0`

### 4.6 Dashboard — tabovi i funkcionalnost

Dashboard HTML/CSS/JS je ugrađen u `server/server.py` kao Python string `DASHBOARD_HTML`, koji ruta `/dashboard` vraća bez posebnog frontend builda. **Web prikaz ažuriran 2026-09-15:** prenet je aktuelni WorkForce Pulse vizuelni sistem iz `C:\GSDDashboard\documentation\BLUEPRINT_DESIGN.md`, `Frontend\src\styles\tokens.css` i aktuelnih shell/sidebar/topbar/KPI/table komponenti. Referentni projekat je samo čitan; nije runtime zavisnost. Stare linijske reference za ovaj UI više nisu važeće.

| Tab | ID | Sadržaj |
|---|---|---|
| **Live / Anwesenheit** | `#tab-live` | Šest status KPI kartica, tabela agenata, WebSocket/polling; TL/status/ime filteri; ručni check-in/logout i emergency acknowledge |
| **Shift Summary** | `#tab-summary` | Period/TL filteri, dnevni start/end/trajanje/auto-logout i CSV export |
| **Import / Admin** | `#tab-import` | `.xlsx` upload, template download i rezultat importa; lista agenata sa TL/inactive filterima; CRUD WIC centara |
| **Audit Log** | `#tab-audit` | Read-only log `manual_actions` |
| **WIC Coverage** | `#tab-wic` | Datum + WIC centar, coverage tabela i Excel export |
| **WIC Agents** | `#tab-wicagents` | Pretraga grada/agenta, MAIN/BACKUP/REGIONAL, radno vreme i detalji prisustva |
| **WIC Attendance** | `#tab-wicreport` | Period/centar, prikaz po agentu ili centru, trajanje/pauza, CSV/XLSX |
| **Hours Report** | `#tab-worked` | Period/TL, radni dani i sati; Logout Audit KPI/filteri SELF/MANUAL/AUTO/OPEN, invalid/threshold oznake, CSV/XLSX |

**Live tab filteri** (stackuju se AND logikom):
- TL Filter — `select#tlFilter`, exact match `team_leader`
- Status — `select#statusFilter`, exact match `attendance_status`
- Agent — `input#agentFilter`, case-insensitive substring match `full_name`

**Raspored:** sidebar od 248 px (sklopljen 64 px) sa Operations/WIC/Administration grupama, topbar od 56 px sa nazivom aktivnog prikaza, satom, DE/EN, light/dark, mute i refresh kontrolama; sačuvana autorska linija; sadržaj sa naslovom, opisom, filter panelima i tabelama. Na mobilnom sidebar postaje drawer. Navigacija koristi postojeće `tab-btn-*` ID-jeve, a ne indeks u DOM redosledu.

**Counter tiles:** na Live prikazu, klik = brzi status filter. Hours Report ima zasebne Logout Audit KPI kartice. Emergency/reconnect upozorenja ostaju vidljiva nezavisno od aktivnog taba; emergency signal se ne skriva TL/status/ime filterom.

**Tema i tipografija:** space-separated RGB tokeni; neutralne primary akcije; Segoe UI Variable Text/Segoe UI i Cascadia Mono; body 14/22 px, tabela 12 px, veliki KPI brojevi; radius 4/6/8/12/16/20. Tamni `--nav-*` ostaje nezavisan od content teme. `--signal-live` nije status good boja.

**Preference:** `#btnLight` / `#btnDark` čuvaju `localStorage['kiosk_theme']` (dark podrazumevano); `#btnDE` / `#btnEN` čuvaju `dash_lang`; collapse čuva `kiosk_sidebar_collapsed`. Postojeći `?theme=`, `?tab=` i `?filter=` linkovi ostaju podržani.

**Dijalozi:** tematski native `dialog` za lokaciju, potvrdu ručnih akcija i WIC edit; Escape/cancel i upravljanje fokusom. Popover detalja agenta radi tastaturom i ostaje unutar viewporta. Import forma koristi postojeći multipart endpoint i prikazuje brojeve i greške iz API odgovora.

**Bezbedna provera UI:** `scripts\validate_dashboard.py` parsira AST i izdvaja evaluirani HTML/JS bez importa servera ili `db_init()`. `scripts\test_dashboard.cjs` koristi lokalne HTTP/WebSocket fixtures u Playwright/Edge za svih osam prikaza, DE/EN, obe teme, desktop/mobile i akcije; ne šalje stvarne attendance/admin izmene. Komande su u README. Promena izvornog stringa postaje vidljiva na serviranom `/dashboard` tek nakon odobrenog restarta postojećeg scheduled taska; offline provera nije deployment.

**JS fetch zaštita**:
```javascript
fetch('/api/attendance',...).then(r=>r.json())
  .then(d=>{if(Array.isArray(d)){allAgents=d;renderLive(d);updateCounters(d);}})
  .catch(e=>console.error('Attendance load error:',e));
```

---

## 5. Baza podataka

**Server:** `localhost\SQLEXPRESS`  
**Database:** `ShiftKioskDB`  
**Auth:** Windows Authentication (Trusted Connection)  
**Brojevi redova** [VERIFIED 2026-06-17]:

| Tabela | Redova |
|---|---|
| `agents` | 129 |
| `status_log` | 371 |
| `wic_centers` | 43 |
| `manual_actions` | nepoznato |

### 5.1 Tabela `agents`

Kolone potvrđene čitanjem koda (INSERT/UPDATE/ALTER TABLE):

| Kolona | Tip | Izvor |
|---|---|---|
| `id` | INT IDENTITY PK | inferred, SELECT id (server.py:95) |
| `first_name` | NVARCHAR | INSERT server.py:441, seed_data.py:208 |
| `last_name` | NVARCHAR | INSERT server.py:441 |
| `full_name` | COMPUTED (persisted?) | `first_name + ' ' + last_name`; nije u INSERT/UPDATE |
| `team_leader` | NVARCHAR NOT NULL | NOT NULL verifikovano greškom pri seeding |
| `employee_id` | NVARCHAR | server.py:441 |
| `windows_username` | NVARCHAR | server.py:441 |
| `location` | NVARCHAR | server.py:435-437 |
| `engagement` | NVARCHAR | server.py:435-437 |
| `active` | BIT | INSERT active=1, WHERE active=1 |
| `created_at` | DATETIME | SELECT * |
| `updated_at` | DATETIME | UPDATE SET updated_at=GETDATE() (server.py:436) |
| `primary_kid` | NVARCHAR(20) | db_init() linija 229 |
| `secondary_kid` | NVARCHAR(20) | db_init() linija 230 |
| `infosys_email` | NVARCHAR(200) | db_init() linija 231 |
| `eon_email` | NVARCHAR(200) | db_init() linija 232 |
| `wic_location` | NVARCHAR(500) | db_init() linija 233 |

### 5.2 Tabela `wic_centers`

CREATE TABLE iz `db_init()`, server.py linija 243–256 (i seed_data.py:166–179):

| Kolona | Tip |
|---|---|
| `id` | INT IDENTITY PRIMARY KEY |
| `city` | NVARCHAR(200) NOT NULL |
| `location` | NVARCHAR(500) |
| `address` | NVARCHAR(500) |
| `monday` | NVARCHAR(100) |
| `tuesday` | NVARCHAR(100) |
| `wednesday` | NVARCHAR(100) |
| `thursday` | NVARCHAR(100) |
| `friday` | NVARCHAR(100) |
| `saturday` | NVARCHAR(100) |
| `sunday` | NVARCHAR(100) |
| `active` | BIT DEFAULT 1 |
| `created_at` | DATETIME DEFAULT GETDATE() |

Vrednosti po danima: free-text stringovi poput `"09:00 - 17:00"`, `"Closed"`, `"09:30 - 12:00 / 14:00 - 16:00"`.

### 5.3 Tabela `status_log`

Kolone iz INSERT (server.py:99–103) + db_init() migracije + UPDATE (server.py:683):

| Kolona | Tip | Napomena |
|---|---|---|
| `id` | INT IDENTITY | OUTPUT INSERTED.id (linija 101) |
| `agent_username` | NVARCHAR | |
| `agent_hostname` | NVARCHAR | |
| `status` | NVARCHAR | ON_SHIFT / SICK_LEAVE / OFF / EMERGENCY / AUTO_LOGOUT |
| `note` | NVARCHAR | |
| `agent_timestamp` | DATETIME | Vreme na klijentu |
| `ip_address` | NVARCHAR | |
| `agent_id` | INT | FK → agents.id |
| `server_received` | DATETIME DEFAULT GETDATE() | db_init() linija 260 |
| `emergency_acked` | BIT DEFAULT 0 | db_init() linija 261 |
| `emergency_acked_by` | NVARCHAR(200) | db_init() linija 262 |
| `emergency_acked_at` | DATETIME | UPDATE server.py linija 683 |
| `teams_sent` | BIT DEFAULT 0 | db_init() linija 263 |
| `email_sent` | BIT DEFAULT 0 | db_init() linija 264 |
| `session_id` | NVARCHAR? | [VERIFIED 2026-06-17; tip nije u kodu] |

### 5.4 Tabela `manual_actions`

Kolone iz INSERT (server.py:654) i ORDER BY (server.py:218):

| Kolona | Tip |
|---|---|
| `id` | INT IDENTITY (inferred) |
| `agent_id` | INT |
| `action` | NVARCHAR (vrednosti: `MANUAL_CHECKIN`, `MANUAL_LOGOUT`) |
| `performed_by` | NVARCHAR |
| `note` | NVARCHAR |
| `performed_at` | DATETIME (ORDER BY server.py:218) |

### 5.5 Views (nije u kodu — CREATE se ne nalazi u repozitorijumu)

| View | Koristi se u |
|---|---|
| `vw_current_status` | `db_get_current_status()`, `db_get_stats()` |
| `vw_shift_summary` | `db_get_shift_summary()` |

> **Važno:** CREATE TABLE za `agents`, `status_log`, `manual_actions` i oba VIEW-a **nisu u repozitorijumu**. Sema je izvedena iz INSERT/UPDATE/ALTER TABLE naredbi u kodu.

---

## 6. Kiosk klijent (`kiosk/main_kiosk.py`)

**Verzija:** 2.1.1 (linija 2 i linija 500)  
**Jezik:** Python 3.x  
**BASE_DIR:** `Path(__file__).resolve().parent` — sve putanje (`config.ini`, `pending_queue.json`, `kiosk.log`) su relativne u odnosu na folder skripte, bez hardkodiranih putanja. Skriptu je moguće pokrenuti iz bilo kog foldera.  

### 6.1 Zavisnosti

```python
# main_kiosk.py linija 7–28
import configparser, ctypes, ctypes.wintypes, json, os, socket,
       subprocess, sys, threading, time
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, simpledialog
import requests  # jedina pip zavisnost
```

Jedina **pip** zavisnost je `requests` (2.34.2). Sve ostalo je stdlib (Python 3.x).

**Python:** 64-bitni, system-wide na `C:\Program Files\Python312` — nasuprot serverovom 32-bitnom `Python312-32`. Instalacija: `winget install Python.Python.3.12 --scope machine` ili offline installer `/quiet InstallAllUsers=1`.

**Offline instalacija `requests`** (jedino podržan način za agentove laptopove):
```powershell
& 'C:\Program Files\Python312\python.exe' -m pip install --no-index `
    --find-links "<paket>\Files\wheels" requests
```
Server paketi (`fastapi`, `uvicorn`, `pyodbc`, `openpyxl`, `httpx`) se **ne instaliraju** na agentove mašine.

### 6.2 Fullscreen blokada — faze i linije

**Phase1Kiosk** (klasa, linija 207):

| Mehanizam | Linija | Opis |
|---|---|---|
| `r.attributes("-fullscreen", True)` | 219 | Fullscreen modus |
| `r.attributes("-topmost", True)` | 219 | Uvek iznad svih prozora |
| `r.overrideredirect(True)` | 220 | Skriva titlebar i borders |
| `r.protocol("WM_DELETE_WINDOW", lambda: None)` | 220 | Blokira zatvaranje prozora |
| `r.focus_force()` | 221 | Forsira fokus |

**Low-level keyboard hook** (linija 148–169):
```python
WH_KEYBOARD_LL = 13  # linija 142
# Blokira: Win key (VK_LWIN/VK_RWIN), Alt+F4, Alt+Tab
# SetWindowsHookExW(WH_KEYBOARD_LL, ...) — linija 161
```

**Phase2Widget** (floating widget, linija 333):

| Mehanizam | Linija | Opis |
|---|---|---|
| `r.overrideredirect(True)` | 350 | Bez titlebar-a |
| `r.attributes("-topmost", True)` | 351 | Uvek iznad |
| `r.protocol("WM_DELETE_WINDOW", lambda: None)` | 351 | Blokira zatvaranje |
| `keep_on_top()` | 354–357 | Ponavlja se svake 3 sekunde |

Dimenzije Phase2: `520x80` (sa dugmadima), `165x80` (minimizovano, klik na sat).

### 6.3 Auto-logout timer

```python
AUTO_LOGOUT_SECONDS = 9 * 3600  # 9 sati (linija 188)
WARNING_SECONDS = 30             # 30s countdown (linija 189)
```

- Nakon 9h: žuti overlay sa countdown-om
- Na isteku: `send_status("AUTO_LOGOUT", ...)` + `lock_workstation()`

### 6.4 Supervisor izlaz

`Ctrl+Shift+Alt+A` (bind na liniji 317–318 u Phase1, 476–477 u Phase2).  
Vrednost `supervisor_exit_shortcut` u `config.ini` samo dokumentacijski — hard-coded u kodu.

### 6.5 Mutex — sprečava višestruko pokretanje

```python
# main_kiosk.py linija 496–498
mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "ShiftKioskMutex_v21")
if ctypes.windll.kernel32.GetLastError() == 183:
    log("Already running"); sys.exit(0)
```

### 6.6 Statusni eventi — šta šalje serveru

**Endpoint:** `POST /api/status` (linija 102)  
**Header:** `X-API-Key: <api_key iz config.ini>`  
**Payload:**

```json
{
  "agent_username": "os.getlogin()",
  "agent_hostname": "socket.gethostname()",
  "status": "ON_SHIFT|SICK_LEAVE|OFF|EMERGENCY|AUTO_LOGOUT",
  "note": "",
  "timestamp": "ISO format datetime",
  "client_version": "2.1.1"
}
```

**Health check:** `GET /health` (linija 114), timeout 3s.

**Offline red:** ako health check ne prođe, payload se čuva u `pending_queue.json`.  
Retry worker u pozadini: svake 30 sekundi pokušava da flush-uje red (linija 131–138).

### 6.7 Status vrednosti po fazi

| Status | Phase1 | Phase2 | Post-akcija |
|---|---|---|---|
| `ON_SHIFT` | ✓ | — | Otvara Phase2 widget |
| `SICK_LEAVE` | ✓ | ✓ | Lock workstation |
| `EMERGENCY` | ✓ | ✓ | Lock workstation |
| `OFF` | — | ✓ | Windows logoff (`shutdown.exe /l`) |
| `AUTO_LOGOUT` | auto (9h) | auto (9h) | Lock workstation |

### 6.8 Dvojezični sistem (DE / EN)

Sav vidljivi tekst kioska je pohranjen u `STRINGS` rječniku i prikazuje se isključivo putem `t(key)` helpera — nema hardkodiranih stringova u UI kodu.

```python
STRINGS = {
    "de": { "btn_on_shift": "Schicht beginnen", ... },
    "en": { "btn_on_shift": "Start Shift", ... },
}

def t(key):
    return STRINGS.get(get_lang(), STRINGS["de"]).get(key, f"[{key}]")
```

**`get_lang()` — redosljed razrješavanja:**

| Prioritet | Uslov | Rezultat |
|---|---|---|
| 1 | `[settings] language = de` ili `en` u `config.ini` | Koristi tu vrijednost direktno |
| 2 | `language = auto` ili ključ/sekcija nedostaje | Poziva `GetUserDefaultUILanguage()` (Windows API) |
| 3 | Primarna vrijednost `lang_id & 0x3FF == 0x07` | `"de"` (pokrivenost: de-DE, de-AT, de-CH) |
| 4 | Bilo koji drugi primarni ID | `"en"` |
| 5 | Bilo koji izuzetak u detekciji | `"en"` (nikad ne puca) |

**Važno:** Interni statusni kodovi servera (`ON_SHIFT`, `SICK_LEAVE`, `EMERGENCY`, `OFF`, `AUTO_LOGOUT`) su uvijek engleske vrijednosti i **nikad se ne prevode** — prevodi se samo prikazani tekst.

`AUTO_LOGOUT` nota je jednojezična: `"Auto-logout: agent did not sign out"`.

---

## 7. Config fajlovi

> **Bezbednost — git istorija:** `api_key` vrednost se nalazi u git istoriji (commit-i `0717d87`, `560ba47`, `77304d3`); repozitorijum mora ostati **privatan**.

### 7.1 `server/server_config.ini` (linija 29–45 u server.py)

```ini
[Server]
host = 0.0.0.0
port = 8000
api_key = Fb***MASKIRAN***PM        # isti ključ mora biti u kiosk/config.ini

[Database]
driver = ODBC Driver 17 for SQL Server
server = localhost\SQLEXPRESS
database = ShiftKioskDB
trusted_connection = yes

[Notifications]
teams_enabled = False
teams_webhook_url = PASTE_POWER_AUTOMATE_URL_HERE
email_enabled = False
notify_on_shift = False
notify_sick_leave = True
notify_off = False
notify_emergency = True            # prisustvo u config, proverava should_notify() u kodu

[Email]
smtp_server = smtp.office365.com
smtp_port = 587
sender_email = kiosk-notify@company.com
sender_password = APP_PASSWORD_HERE
recipient_email = supervisor@company.com
```

> `notify_emergency = True` je u config fajlu ali `should_notify()` u server.py (linija 508–510) ima hardcoded `"EMERGENCY": True` — config vrednost se **ne čita** za emergency.

### 7.2 `kiosk/config.ini` i `C:\ShiftKiosk_Deploy\app\config.ini`

Oba fajla su identična sadržaja (potvrđeno čitanjem oba):

```ini
[Company]
name = Infosys - E.ON

[Server]
url = https://ssr7tm2l-8000.euw.devtunnels.ms
api_key = Fb***MASKIRAN***PM

[Security]
supervisor_exit_shortcut = ctrl+shift+alt+a
require_confirmation = True

[settings]
language = auto
```

> `require_confirmation` se ne čita nigde u `main_kiosk.py` — samo `supervisor_exit_shortcut` je dokumentacijski.

**Vrijednosti `[settings] language`:**

| Vrijednost | Ponašanje |
|---|---|
| `de` | Uvijek njemački, bez detekcije |
| `en` | Uvijek engleski, bez detekcije |
| `auto` (default) | Automatska detekcija iz Windows UI jezika (vidi §6.8) |
| *ključ nedostaje* | Isto kao `auto` |

---

## 8. Deployment paket i `install.ps1`

### 8.1 Sadržaj `C:\ShiftKiosk_Deploy`

Prenosivi folder koji se kopira (npr. TeamViewer-om) na agentov laptop.

```
C:\ShiftKiosk_Deploy\
├── python-3.12.4.exe          (Python 3.12.4 installer, ~25.5 MB)
├── install.ps1                (Admin installer — kreiran 2026-06-17)
├── README.txt                 (Uputstvo — ZASTARELO, odnosi se na stari non-admin installer)
├── app\
│   ├── main_kiosk.py          (Kiosk klijent v2.1.1)
│   └── config.ini             (URL tunela + API ključ)
└── wheels\                    (Offline pip paketi)
    ├── requests-2.34.2-py3-none-any.whl
    ├── certifi-2026.6.17-py3-none-any.whl
    ├── charset_normalizer-3.4.7-cp312-cp312-win32.whl   (cp312 win32!)
    ├── idna-3.18-py3-none-any.whl
    └── urllib3-2.7.0-py3-none-any.whl
```

> **Upozorenje:** `charset_normalizer` wheel je kompajliran za `cp312-win32` (32-bit). Ako agent ima 64-bit Python 3.12, offline instalacija neće raditi i fallback-ovaće na online install.

### 8.2 `install.ps1` — korak po korak

Skripta se pokreće **KAO ADMINISTRATOR** na agentovom laptopu:
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

| Korak | Opis iz koda |
|---|---|
| **[0] Admin provera** | `IsInRole(Administrator)` — `throw` ako nije admin |
| **[1/5] Python 3.12.4** | Ako `C:\ShiftKiosk\python\python.exe` ne postoji: pokreće `python-3.12*.exe /quiet InstallAllUsers=1 TargetDir=C:\ShiftKiosk\python PrependPath=0 Include_pip=1` |
| **[2/5] requests (offline)** | `pip install --no-index --find-links wheels requests`; ako padne: pokušava online |
| **[3/5] Kopiranje kioska** | Kreira `C:\ShiftKiosk\kiosk`; kopira `main_kiosk.py`; kopira `config.ini` **samo ako ne postoji** (ne prepisuje) |
| **[4/5] Scheduled task** | Task: `ShiftKiosk`, AtLogon, `pythonw.exe "C:\ShiftKiosk\kiosk\main_kiosk.py"`, Principal: `S-1-5-32-545` (BUILTIN\Users), RunLevel: **Limited** |
| **[5/5] Verifikacija** | Pokreće `python -c "import requests, tkinter, ctypes; print(...)"` + proverava da task postoji |

> **Razlika od starog Deploy-Application.ps1:** stari koristio `cmd.exe` wrapper sa TCL/TK env vars i RunLevel `Highest`; novi `install.ps1` koristi direktno `pythonw.exe` i RunLevel `Limited`. Python je instaliran all-users u `C:\ShiftKiosk\python` umesto u user profil.

---

## 9. Pokretanje i restart

### 9.1 Scheduled taskovi [VERIFIED 2026-06-17]

**Host mašina (CPCS69307-SSJE1, korisnik S69307) — 3 taska:**

| Task | Pokreće | Okidač | RunAs | Napomena |
|---|---|---|---|---|
| `ShiftKioskServer` | `server.py` | AtLogon | S69307 | FastAPI server na portu 8000 |
| `ShiftKioskTunnel` | `devtunnel host shift-kiosk` | AtLogon | S69307 | Tunel: `https://ssr7tm2l-8000.euw.devtunnels.ms` |
| `ShiftKiosk` | `main_kiosk.py` | AtLogon | BUILTIN\Users | Kiosk klijent — registrovan i na host mašini |

**Agent mašine (MWP uređaji) — SAMO 1 task:**

| Task | Pokreće | Okidač | RunAs | Napomena |
|---|---|---|---|---|
| `ShiftKiosk` | `main_kiosk.py` | AtLogon (60s delay) | BUILTIN\Users | Registruje `deploy\install_kiosk.bat` |

> **VAŽNO:** `\ShiftKioskServer` i `\ShiftKioskTunnel` se **nikad ne instaliraju** na agent mašine.  
> **NIKAD ne pokretati uvicorn ručno na portu 8000** dok `ShiftKioskServer` task radi — doći će do konflikta.

### 9.2 Restart servera (primena izmena u server.py)

`ShiftKioskServer` task pokreće `C:\HealthCheck\watchdog_shiftkiosk_server.ps1` koji startuje **32-bitni Python** (`C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe`) i automatski restartuje server na izlazu (10s pauza između pokušaja, 30s inicijalni delay). **Ne pokretati `server.py` ručno** — ostavlja siroče koje drži port 8000 (tri takva siroče, svi `C:\Python39\python.exe`, uklonjena 2026-08-03).

```powershell
# Na CPCS69307-SSJE1, kao S69307:
schtasks /End /TN ShiftKioskServer
schtasks /Run /TN ShiftKioskServer
Start-Sleep -Seconds 40        # 30s watchdog delay + ~10s server boot
curl http://localhost:8000/health
```

> `reload=False` (server.py linija 1580) — izmene u `server.py` se vide **tek posle restarta taska**.

### 9.3 Pristup dashboardu

- **Lokalno (host mašina):** `http://localhost:8000/dashboard`
- **Tunel (remote/agenti):** `https://ssr7tm2l-8000.euw.devtunnels.ms/dashboard`

### 9.4 Seed skripta (jednom, po potrebi)

```powershell
cd C:\ShiftKiosk
python scripts/seed_data.py
```

UPSERT-uje 68 agenata (match po `full_name`) i 43 WIC centra (match po `city+location`).

---

## 10. Troubleshooting

| Simptom | Mogući uzrok | Rešenje |
|---|---|---|
| Dashboard prikazuje 0 redova u Live tabu | SQL greška u `db_get_attendance()` (nedostaju kolone u `status_log`) | Restaruj server — `db_init()` će dodati kolone |
| `POST /api/status` vraća 401 | API ključ u `config.ini` ne odgovara `server_config.ini` | Sinhronizuj ključeve |
| Kiosk ne šalje status (ostaje u offline redu) | Tunel nije pokrenut / URL se promenio | Proveri `ShiftKioskTunnel` task; proveri URL u `config.ini` |
| Agent ne pojavljuje se na dashboardu | `windows_username` u `agents` tabeli ne odgovara Windows loginu agenta | UPDATE agents SET windows_username=? WHERE id=? |
| `SyntaxError: Invalid or unexpected token` na `/dashboard` | Python `\n` u JS string unutar triple-quoted stringa | Popravljeno 2026-06-17: `\\n` u `confirm()` pozivima |
| Server ne starta / crash | Greška pri čitanju `server_config.ini` (nema fajla ili pogrešan key) | Proveri `C:\ShiftKiosk\server\server_config.ini` |
| Kiosk se ne pokreće pri logovanju | Task `ShiftKiosk` nije registrovan / Python nije na pravoj putanji | Pokreni `deploy\install_kiosk.bat` (ili `install.ps1`) ponovo kao admin |
| `dofork: child died unexpectedly, exit code 0xC0000142` pri pokretanju bash/git | Mandatory ASLR (`ForceRelocateImages`) iz Intune/GPO politike blokira Cygwin `fork()` | Pokrenuti `C:\ShiftKiosk\fix_bash_aslr.ps1` kao Administrator. Može se ponoviti nakon Intune sinhronizacije — pokrenuti skriptu ponovo. |
| Notifikacije se ne šalju | `teams_enabled = False` u config | Postavi `teams_enabled = True` i `teams_webhook_url` |
| `charset_normalizer` offline install pada | cp312-win32 wheel ne radi sa 64-bit Pythonom | Koristi online install (install.ps1 ima fallback) |
| `vw_current_status` greška | View ne postoji u bazi | CREATE VIEW ručno (schema nije u repozitorijumu) |

---

## 11. NEEDS VERIFICATION / UNKNOWN

### 11.1 Stavke koje treba proveriti (komande)

```powershell
# 1. Tačan broj aktivnih agenata u bazi:
# sqlcmd -S localhost\SQLEXPRESS -d ShiftKioskDB -Q "SELECT COUNT(*) FROM agents WHERE active=1"

# 2. Da li session_id kolona postoji u status_log i kog je tipa:
# sqlcmd -S localhost\SQLEXPRESS -d ShiftKioskDB -Q "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME='status_log'"

# 3. CREATE TABLE SQL za agents, status_log, manual_actions, vw_current_status, vw_shift_summary
#    (nije u kodu — izvuci iz baze):
# sqlcmd -S localhost\SQLEXPRESS -d ShiftKioskDB -Q "SELECT OBJECT_DEFINITION(OBJECT_ID('vw_current_status'))"
# sqlcmd -S localhost\SQLEXPRESS -d ShiftKioskDB -Q "SELECT OBJECT_DEFINITION(OBJECT_ID('vw_shift_summary'))"

# 4. Aktuelno stanje scheduled taskova:
# Get-ScheduledTask | Where-Object {$_.TaskName -like '*ShiftKiosk*'} | Select TaskName,State

# 5. Python verzije dostupne na serveru:
# python --version
# py -3.10 --version
# py -3.12 --version

# 6. README.txt u ShiftKiosk_Deploy je zastareo (govori o non-admin instaleru).
#    Treba ga ažurirati da opisuje novi admin install.ps1.
```

### 11.2 Korporativno (EON) okruženje — NEPOZNATO

Sledeće stavke su u EON enterprise okruženju i **nisu verifikovane** — ne izmišljati politiku:

| Stavka | Status |
|---|---|
| **AppLocker** | NEPOZNATO — može blokirati `python.exe` ili `pythonw.exe` u nestandardnim putanjama |
| **Antivirus / EDR** | NEPOZNATO — može blokirati kiosk proces koji zakačuje low-level keyboard hook (`SetWindowsHookExW`) |
| **GPO za scheduled taskove** | NEPOZNATO — može sprečiti kreiranje taskova za sve korisnike (`S-1-5-32-545`) bez admin prava domene |
| **Firewall ka `*.devtunnels.ms`** | NEPOZNATO — da li je `ssr7tm2l-8000.euw.devtunnels.ms` (port 443) dostupan sa agentovih laptopova |
| **Windows Defender SmartScreen** | NEPOZNATO — da li blokira `install.ps1` ili Python installer na agentovim laptopima |
| **SSL verifikacija** | Kiosk koristi `verify=False` (main_kiosk.py linija 103, 114) — zaobilazi SSL proveru; relevantno u korporativnoj mreži sa SSL inspection |
| **UAC / LUA** | `install.ps1` zahteva admin — da li svaki laptop ima lokalnog admina ili se koristi LAPS |

---

## Appendix: Status vrednosti (referenca)

| Internal | `attendance_status` | Prikaz |
|---|---|---|
| `ON_SHIFT` | `ACTIVE` | Active / Aktiv |
| `SICK_LEAVE` | `SICK` | Sick Leave / Krankmeldung |
| `OFF` | `DONE` | Off / Abwesend |
| `AUTO_LOGOUT` | `DONE` | Off / Abwesend |
| `EMERGENCY` | `EMERGENCY` | Emergency / Notfall |
| *(nema danas)* | `NOT_CHECKED_IN` | Not Checked In / Nicht eingecheckt |

---

*Dokument generisan čitanjem koda, ne pretpostavkama. Poslednje ažuriranje: 2026-08-03.*

---

## 12. Kiosk deployment to an agent laptop

Every item in this section caused a failure or lost time on 2026-08-03. Nothing here is theoretical.

### 12.1 Prerequisites (verify BEFORE touching the target machine)

- Agent KID must exist in `agents.windows_username` — bare KID, no domain prefix (e.g. `G23290`, not `U-DOM1\G23290`). Verified: `os.getlogin()` returns the bare KID; UAC elevation does not change it.
  Verify: `GET /api/agent-lookup?username=<KID>` with `X-API-Key` → HTTP 200 + `agent_id`.
  404 → kiosk starts, but every button click returns "not registered", and it gives **no error at startup**.
- Cloud PC: confirm Dedicated, not Pooled. On a Pooled Cloud PC the install does not survive a reset.
- The dev workstation must stay logged in. `ShiftKioskServer` and `ShiftKioskTunnel` tasks are Interactive/AtLogon under S69307. Sign-out kills both. Use **Disconnect**, never sign out. Batch logon was attempted and fails: error `2147943726` (`ERROR_LOGON_FAILURE`) — Entra account cannot batch-logon on Cloud PC. This also rules out NSSM and auto-logon.

### 12.2 Python installation

Required: Python 3.12 **system-wide** at `C:\Program Files\Python312`. Never per-user. A profile-scoped install (`InstallAllUsers=0`) lands in the elevating admin's profile (e.g. `C:\Users\LAPSADMIN\...`) and is unreadable to the logged-in agent — the scheduled task then silently does nothing.

**Preferred method:**
```powershell
winget install Python.Python.3.12 --scope machine `
    --accept-package-agreements --accept-source-agreements
```

**winget is frequently unavailable** — it is a per-user App Installer package. An elevated session running as a different account (LAPSADMIN) does not see it in PATH. Microsoft Store may be blocked by policy. Observed on CPCJ57916-T32SI: `winget` absent, `Get-AppxPackage Microsoft.DesktopAppInstaller` returned nothing.

Diagnose with:
```powershell
winget --version
where.exe winget
Get-AppxPackage Microsoft.DesktopAppInstaller
```

**Offline fallback** (always keep the installer available):
```powershell
Start-Process -Wait -FilePath "<path>\python-3.12.10-amd64.exe" `
    -ArgumentList "/quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1"
```
`/quiet` gives **no feedback and fails silently**. If nothing appears afterwards, re-run without `/quiet` and check `%TEMP%\Python*.log`.

Verify all three paths — all must exist:
```
C:\Program Files\Python312\python.exe
C:\Program Files\Python312\tcl\tcl8.6
C:\Program Files\Python312\tcl\tk8.6
```

**requests offline install** (run from an elevated console — non-elevated pip installs into the current user's profile only):
```powershell
& 'C:\Program Files\Python312\python.exe' -m pip install --no-index `
    --find-links "<pkg>\Files\wheels" requests
```

Confirm both at once:
```powershell
& 'C:\Program Files\Python312\python.exe' -c "import requests, tkinter; print(requests.__version__, 'tk OK')"
```

### 12.3 Package transfer — hard rules

- Transfer target must be `C:\Users\<KID>\Downloads` or `C:\Temp`. **Never a OneDrive Desktop folder.** Observed repeatedly: the file "transfers" successfully but the destination keeps old bytes, or a synced copy is restored later. OneDrive files carry ReparsePoint attributes; a stale copy is indistinguishable from a fresh one by name and timestamp alone.
- **Verify byte size after every transfer**, never just existence.
  `theme.py` must be **1281 B**. 968 B is the old version that reads `C:\GSDDashboard\Frontend\src\styles\tokens.css` at runtime and raises `FileNotFoundError` on any machine without GSDDashboard.
- Delete every `*_backup_*` file from the package before running anything. Clicking the wrong `.ps1` happened and silently installed with stale LAPSADMIN paths, logging `S2:FAIL` with an empty kiosk folder.
- Run `hostname` in every console before any check. The dev machine and the target have different locale (German vs English `dir` output) and different Volume Serial Numbers. Confusing the two cost real time.

### 12.4 Running the installer

Must be an **elevated PowerShell** with the policy line first:
```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force
& "<pkg>\Deploy-Application.ps1"
```

Do **not** use double-click or right-click → Run with PowerShell. Execution policy blocks the file before the script's own `Set-ExecutionPolicy` line can run. The self-elevation block opens a new window that the policy rejects, and the window closes with no message — it looks exactly like a crash.

All 7 steps must report OK. Log: `C:\ShiftKiosk\deploy_log.txt` (format: `timestamp | COMPUTERNAME | USERNAME | python path | S1..S7 | overall`). The `USERNAME` field shows which account actually elevated — use it to confirm.

### 12.5 First start

Task trigger is AtLogon with PT1M delay, principal `BUILTIN\Users` (S-1-5-32-545). AtLogon is **not retroactive**: if the agent is already logged in, the task will not fire until the next sign-in.

Correct action: agent signs out and signs back in. A restart is not required and does not help — after a restart the machine sits at the lock screen and the kiosk still waits for sign-in.

Do **not** start the kiosk manually from an elevated admin console for testing; run it in the agent's own session, otherwise the identity context differs from normal operation.

`pythonw.exe` writes nothing on failure. For diagnostics use `python.exe` with a console — that is how the `tokens.css` dependency was found.

### 12.6 Acceptance test

1. Kiosk appears fullscreen: company name, `<KID> | <HOSTNAME>`, clock, credit line
2. Colours correct, nothing hot-pink (`#FF00FF` is `theme.py`'s fallback for an unknown token name — pink on screen means a wrong token name or old `theme.py`)
3. Button click → location dialog, **not** "not registered"
4. Confirm location → button changes colour, no "server unreachable"
5. Supervisor dashboard, Live tab → agent status changes in real time
6. Close the test check-in via dashboard manual logout; otherwise it stays OPEN (the auto-logout timer lives in the kiosk process and dies with the machine)

### 12.7 Rollback — TARGET MACHINE ONLY

Verify `hostname` first. On the dev workstation, `Remove-Item C:\ShiftKiosk\kiosk -Recurse -Force` destroys the master source.

```powershell
# Filter by FULL PATH — other projects use identical file names
Get-WmiObject Win32_Process | Where-Object { $_.CommandLine -like '*C:\ShiftKiosk\kiosk\main_kiosk.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Unregister-ScheduledTask -TaskName "ShiftKiosk" -Confirm:$false
Remove-Item "C:\ShiftKiosk\kiosk" -Recurse -Force
Remove-Item "HKLM:\SOFTWARE\ShiftKiosk" -Recurse -Force
```

---

## 13. Tunnel access control (NOT in code)

This state lives on the Microsoft devtunnels service. It is in no repository file, which is why it was never documented and why an outage took hours to diagnose.

### 13.1 Required ACL state

| Level | Entry | Value |
|---|---|---|
| Tunnel-level | AAD Tenant [connect] | `b914a242-e718-443b-a47c-6b4c649d8c0a` |
| Port 8000-level | Anonymous [connect] | **REQUIRED** — the kiosk has no AAD account |

Restore anonymous access after it is lost:
```
devtunnel access create shift-kiosk -p 8000 --anonymous
```

### 13.2 Critical warning — port delete destroys ACL

`devtunnel port delete` removes the port-level ACL together with the port. Recreating the port does **not** restore anonymous access.

Symptom: HTTP 302 to AAD login on every request. The browser still works (the operator is AAD-authenticated), so it looks healthy — while every kiosk is cut off.

Measured evidence that tunnel-level AAD alone does not gate kiosk access: `gsd-dashboard-v2` and `puzzled-plane-1cfdm0z` carry the identical tunnel-level AAD entry and still answer HTTP 200 to a plain curl with no token, because their ports carry `+Anonymous [connect]`.

### 13.3 Mandatory snapshot before ANY tunnel work

```
devtunnel show <id>
devtunnel port list <id>
devtunnel access list <id>
devtunnel access list <id> -p <port>     ← the entry that was missing from all prior snapshots
```

Never use `devtunnel port delete` on a live tunnel.

### 13.4 Known open item — watchdog health probe

The tunnel watchdog's health probe follows redirects by default. A 302 to an AAD login page is read as 200 and logged as `HEALTH OK`. The probe should use `-MaximumRedirection 0` and treat any 3xx as a failure. Not yet fixed.

---

## 14. Deploy rules — self-contained files

Any file shipped to an agent laptop must be **self-contained**:
- No disk reads at runtime
- No absolute paths outside `C:\ShiftKiosk`
- Values are baked in at build time, never read from another project at runtime

**Pre-deploy gate** — must return 0 hits across `kiosk/*.py`:
```
grep -r "C:\GSDDashboard" kiosk/
grep -r "C:\\Users\\S69307" kiosk/
grep -rP "C:\\\\(?!ShiftKiosk)" kiosk/
```

Root cause on record: `theme.py` (old version, 968 B) read `C:\GSDDashboard\Frontend\src\styles\tokens.css` at import time. It passed every MD5 check, shipped, and raised `FileNotFoundError` on the first agent machine that did not have GSDDashboard installed. Current `theme.py` (1281 B) bakes all colour tokens inline.
