import os, sqlite3
root = r"C:\ShiftKiosk"
found = False
for dp,_,fs in os.walk(root):
    for f in fs:
        p = os.path.join(dp,f)
        try:
            with open(p,"rb") as fh:
                if fh.read(16) != b"SQLite format 3\x00":
                    continue
        except Exception:
            continue
        found = True
        print("\n### DB:", p)
        try:
            c = sqlite3.connect(p); cur = c.cursor()
            for (t,) in cur.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                print(" TABLE:", t)
                for col in cur.execute(f"PRAGMA table_info({t})"):
                    print("     ", col[1], col[2])
                print("      ROWS:", cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
            c.close()
        except Exception as e:
            print(" ERR:", e)
if not found:
    print("NEMA SQLite fajla nigde u C:\\ShiftKiosk")
