import sqlite3
from datetime import datetime, timezone


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, msg TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS sales (order_id TEXT PRIMARY KEY, amount REAL, currency TEXT, status TEXT, created_at TEXT)")
        self.db.commit()

    def get_setting(self, key, default=""):
        row = self.db.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key, value):
        self.db.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, value))
        self.db.commit()

    def add_log(self, level, msg):
        ts = datetime.now(timezone.utc).isoformat()
        self.db.execute("INSERT INTO logs(ts,level,msg) VALUES(?,?,?)", (ts, level, str(msg)[:1000]))
        self.db.commit()

    def logs(self, limit=10):
        rows = self.db.execute("SELECT ts,level,msg FROM logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [f"{ts} [{level}] {msg}" for ts, level, msg in rows]

    def stats(self):
        row = self.db.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM sales").fetchone()
        return {"count": row[0], "revenue": row[1]}
