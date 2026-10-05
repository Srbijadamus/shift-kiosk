# Kiosk NG rollout: zamena starog kioska jednom komandom

Stara istorija pilota (Prepare/Audit/Retire, laptop testovi, evidencija):
`documentation/history/KIOSK_NG_ROLLOUT_history_2026-10-05.md`. Taj tok je ukinut.

## Postupak (po računaru)

1. **Napravi paket** (cloud PC): dvoklik na prečicu **„Novi kiosk paket"** na Desktop-u
   (pokreće `C:\ShiftKiosk_secure\tools\NOVI_KIOSK.bat`), potvrdi UAC, upiši **jedno** ime
   računara (na cilju: `hostname`) i Enter. Za drugi računar pokreni ponovo.

   Alat redom:
   - proverava ime (1–15 znakova, A–Z, 0–9, crtica; ne samo cifre; ne server) i odbija sa
     jasnom porukom, bez ikakve izmene: neispravno ime, više imena, postojeći paket
     `C:\ShiftKiosk\PAKETI\<HOST>` ili računar koji već ima aktivan uređaj na serveru,
   - pravi svež backup (`C:\ProgramData\PulseDataProtection\<vreme>`),
   - upisuje uređaj i pravi paket `C:\ShiftKiosk\PAKETI\<HOST>` (isti builder i iste zaštite),
   - proverava token u paketu i dopisuje red u `SPISAK.txt`/`SPISAK.csv` (grupa N),
   - ispisuje odredište i komandu i otvara folder u Explorer-u.

   Paket ima ACL samo za SYSTEM, Administrators i operatera i sadrži:
   - `install_kiosk.bat`: jedina komanda,
   - `<HOST>.token.json`: device token za taj računar,
   - `cleanup.json`: ime računara i SHA-256 otisak legacy ključa; sam ključ nije u paketu,
   - `kiosk-ng\`, `Files\python-3.12.10-amd64.exe` i `PILOT_STEPS.txt`.

   Nijedan fajl paketa ne sadrži legacy ključ; u `config.ini` je `legacy_fallback = false` i
   nema `api_key`. Dupli uređaj nije moguć: server odbija upis ako za to ime već postoji
   aktivan uređaj (provera i upis su jedna atomska naredba).

2. **Prebaci ceo folder** (TeamViewer) na ciljni računar kao `C:\<HOST>`, bez OneDrive-a i
   bez folder-u-folderu.
3. **Pokreni na cilju** (administratorski Windows PowerShell 5.1):

   ```powershell
   & "C:\<HOST>\install_kiosk.bat"
   ```

4. Ako je izlaz 0, obriši `C:\<HOST>`. Agent pokreće prečicu `ShiftKioskNG` ili se
   odjavi pa prijavi.

## Šta komanda radi

1. Proverava administratorska prava i popravlja ACL paketa.
2. Instalira Python 3.12 samo ako ga nema.
3. `kiosk-ng\install_kiosk_ng.ps1` instalira ili ažurira NG:
   - fajlovi u `C:\ShiftKioskNG` (korisnici imaju samo čitanje),
   - token sa ACL-om samo za SYSTEM i Administrators,
   - broker kao SYSTEM task, a UI task pri prijavi (Limited),
   - prečica na javnom Desktop-u,
   - broker mora da odgovori sa device tokenom.

   Posle uspeha se kopija tokena iz paketa briše. Ako ovaj korak ne uspe, staro se ne dira (izlaz 1).
4. `kiosk-ng\remove_old_kiosk.ps1` uklanja stari kiosk 2.1.1. Ključ prepoznaje samo po
   SHA-256 otisku i nikad ga ne ispisuje. Uklanja:
   - stare python procese i task `\ShiftKiosk`, kao i svaki task koji pokreće stari klijent
     (COM-handler akcije bez `Execute` se čitaju bezbedno),
   - neposlate događaje iz `C:\ShiftKiosk\kiosk\pending_queue.json`, koje prvo predaje NG-u
     (u postojeći red korisnika ili u `C:\ShiftKioskNG\pending_queue.json` za migraciju
     pri prvom startu),
   - prečice i `.bat`/`.cmd`/`.vbs`/`.ps1` iz Desktop/Start/Startup foldera (javnih,
     korisničkih i OneDrive Desktop),
   - Run/RunOnce/Policies Run iz HKLM, WOW6432Node i hive-a svakog korisnika (i neučitanog),
     plus promenljive okruženja sa ključem,
   - `C:\ShiftKiosk*` i `C:\ProgramData\ShiftKiosk*` (osim `ShiftKioskNG`). Ako je paket
     unutar starog foldera, ostaje samo paket,
   - u javnim folderima, `C:\$Recycle.Bin`, `C:\Temp`, `C:\Install(s)` i kod svakog korisnika
     (Desktop, Downloads, Documents, Temp, AppData\ShiftKiosk*, OneDrive*): stare kopije
     klijenta (`main_kiosk.py` bez NG oznake) i svaki fajl ili ZIP sa legacy ključem
     (UTF-8 ili UTF-16).

   Na kraju ispisuje tabelu obrisanog, šta nije moglo da se pregleda (OneDrive fajl samo u
   oblaku, 7z/rar) i šta nije uspelo. Isto upisuje u
   `C:\ProgramData\ShiftKioskNG\replace_report.json`.

Izlaz: **0** = gotovo; **1** = NG nije instaliran, a stari kiosk je netaknut; **2** = NG radi,
ali neka stavka nije obrisana (lista NEUSPELO, ponovi komandu posle zatvaranja programa
koji drži fajl).

**Čist računar ili već obrisan stari kiosk:** NG se instalira normalno, a ispis kaže
`(nista - na ovom racunaru nema starog kioska ni kopija legacy kljuca)`. Nema grešaka ni upozorenja.

**Ponovno pokretanje** je bezbedno. Token iz paketa je posle prve instalacije obrisan, pa
komanda radi u režimu ažuriranja: zadržava instalirani `C:\ShiftKioskNG\device.token.json`,
osvežava kod i zadatke, a čišćenje ne nalazi ništa. Otvoren NG UI se pri ažuriranju zatvara;
agent ga ponovo pokrene prečicom. Stanje smene čuva server.

Skripta za čišćenje odbija rad na serveru i razvojnom računaru (`C:\ShiftKiosk\server`,
`.git`, `C:\ShiftKiosk_secure`) i na računaru čije se ime ne poklapa sa paketom.

## Ažuriranje već instaliranog NG-a (bez novog upisa)

```powershell
& C:\ShiftKiosk_secure\tools\build_kiosk_package.ps1 -Hostname <HOST> -Production -NoEnroll
```

Postojeći paket se osvežava i zadržava svoj token. Ako paket ne postoji, nastaje paket
samo za ažuriranje (bez tokena), koji radi samo tamo gde je NG već instaliran. Na cilju
se pokreće ista komanda.

## Uklanjanje NG-a / povlačenje uređaja

- Na cilju: `C:\ShiftKioskNG\uninstall_kiosk_ng.bat` (administratorski).
- Na serveru: `admin_cli.py --config C:\ShiftKiosk\server\server_config.ini
  --i-mean-production device revoke --device-id <id>` (`device list` za ID).

## Auto-odjava posle 11 h (BQT8Y): uzrok i ispravka

Dokaz iz ShiftKioskDB (UTC u `sec_observation_log`; lokalno vreme CEST):
- ON_SHIFT 03.10 21:53:59 lokalno. AUTO_LOGOUT tog dana nije stigao, a agent je OFF
  poslao ručno 04.10 19:50:46.
- Brokerov `/health` (svakih 30 s, oko 119 zahteva na sat) potpuno je ćutao od 04.10 00:16:07 do
  15:59:22 UTC (15 h 43 min). Server je u istom periodu obradio 6084 druga zahteva, dakle
  tišina je bila na računaru.
- OFF nije prethodio poziv `/api/shift-status` (koji svaki start UI-ja šalje), pa je
  isti UI proces iz 03.10 preživeo. Računar je bio u sleep/hibernate, a ne bez mreže.
  Bez mreže bi tajmer okinuo.
- `threading.Timer` čeka monotono vreme koje na Windows 8+ ne teče tokom sleep-a. Proces
  je radio 4 h 22 min + 1 h 51 min, što je manje od 11 h, pa tajmer nikad nije istekao.
- Kada računar ostane budan, radi tačno: 05.10 AUTO_LOGOUT posle 11 h 00 min 30 s.

Ispravka (`kiosk-ng/main_kiosk.py`, `_WallClockDeadline`): rok = početak smene + 11 h po
satu, a provera ide na svakih 15 s. Posle buđenja iza roka upozorenje i AUTO_LOGOUT idu u
roku od ≤15 s, sa trenutnim vremenom. Protokol i napomene su nepromenjeni. Test je
`tests/test_ng_runtime.py::test_auto_logout_deadline_uses_wall_clock_across_host_suspend`.
Ispravka važi na računaru tek kada se na njemu pokrene paket sa ovom verzijom.

Poznato ograničenje: `/api/shift-status` gleda samo današnje događaje servera.