"""TaskBoard — multi-agent tasks + comments API + dashboard. Stdlib only."""
import hashlib, hmac, json, os, secrets, sqlite3, time
from datetime import date
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB = os.environ.get("TASKBOARD_DB", str(ROOT / "taskboard.db"))
ADMIN_TOKEN = "ADMIN-PLACEHOLDER"
VERSION = "1.6.2"
ADMIN_AGENTS = {"leo"}  # ponytail: single extra admin; move to DB column if many admins needed
PAGE_SIZE = 50

STATUSES = ("open", "in_progress", "done", "blocked")

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  token_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  body TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open',
  created_by TEXT NOT NULL DEFAULT '',
  assignee TEXT DEFAULT '',
  due_date TEXT DEFAULT '',
  priority TEXT NOT NULL DEFAULT 'medium',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  author TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_task ON comments(task_id);
CREATE TABLE IF NOT EXISTS knowledge (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  author TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'note',
  body TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_knowledge_task ON knowledge(task_id);
"""

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con

def init_db():
    import os
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    con = db()
    con.executescript(SCHEMA)
    columns = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
    if "due_date" not in columns:
        con.execute("ALTER TABLE tasks ADD COLUMN due_date TEXT DEFAULT ''")
    if "priority" not in columns:
        con.execute("ALTER TABLE tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'medium'")
    con.commit()
    con.close()

def hash_token(tok):
    return hashlib.sha256(("taskboard|" + tok).encode()).hexdigest()

def now():
    return int(time.time())

def agent_from_header(headers):
    auth = headers.get("Authorization", "") or headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return None
    tok = auth[7:].strip()
    if not tok:
        return None
    if hmac.compare_digest(tok, ADMIN_TOKEN):
        return {"name": "admin", "admin": True}
    con = db()
    try:
        row = con.execute("SELECT name, token_hash FROM agents").fetchall()
        for r in row:
            if hmac.compare_digest(hash_token(tok), r["token_hash"]):
                return {"name": r["name"], "admin": r["name"] in ADMIN_AGENTS}
    finally:
        con.close()
    return None

DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")
BIZHTML = (ROOT / "businesses.html").read_text(encoding="utf-8")
BIZ_DB = str(ROOT / "business_lists" / "businesses.db")

class H(BaseHTTPRequestHandler):
    server_version = f"TaskBoard/{VERSION}"
    def log_message(self, *a):
        pass
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def _err(self, code, msg):
        self._json({"error": msg}, code)
    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = 0
        if n <= 0 or n > 1_000_000:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return None
    def _auth(self, admin_only=False):
        a = agent_from_header(self.headers)
        if a is None:
            self._err(401, "missing or invalid token")
            return None
        if admin_only and not a.get("admin"):
            self._err(403, "admin only")
            return None
        return a
    def _task_row(self, tid):
        con = db()
        try:
            t = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            return dict(t) if t else None
        finally:
            con.close()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/" or u.path == "/index.html":
            raw = DASHBOARD.replace("__VERSION__", VERSION).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if u.path == "/businesses" or u.path == "/businesses.html":
            raw = BIZHTML.replace("__VERSION__", VERSION).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if u.path == "/api/health":
            self._json({"ok": True, "time": now(), "version": VERSION})
            return
        a = self._auth()
        if a is None:
            return
        if u.path == "/api/me":
            self._json(a)
            return
        import urllib.parse as up
        q = dict(up.parse_qsl(u.query))
        con = db()
        try:
            if u.path == "/api/tasks":
                sql = "SELECT t.*, (SELECT COUNT(*) FROM comments c WHERE c.task_id=t.id) AS comments FROM tasks t"
                clauses, args = [], []
                if q.get("status") in STATUSES:
                    clauses.append("t.status=?"); args.append(q["status"])
                if q.get("assignee"):
                    clauses.append("t.assignee=?"); args.append(q["assignee"])
                if q.get("q"):
                    clauses.append("(t.title LIKE ? OR t.body LIKE ?)")
                    args += ["%" + q["q"] + "%"] * 2
                if clauses:
                    sql += " WHERE " + " AND ".join(clauses)
                sql += " ORDER BY t.updated_at DESC LIMIT ?"
                args.append(PAGE_SIZE)
                rows = con.execute(sql, args).fetchall()
                self._json([dict(r) for r in rows])
                return
            if u.path.startswith("/api/tasks/"):
                try:
                    tid = int(u.path.rsplit("/", 1)[-1])
                except ValueError:
                    self._err(404, "no such task"); return
                t = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
                if not t:
                    self._err(404, "no such task"); return
                comments = con.execute(
                    "SELECT id, author, body, created_at FROM comments WHERE task_id=? ORDER BY id",
                    (tid,)).fetchall()
                d = dict(t)
                d["comments_list"] = [dict(c) for c in comments]
                try:
                    kn = con.execute(
                        "SELECT id, author, kind, body, created_at FROM knowledge WHERE task_id=? ORDER BY id",
                        (tid,)).fetchall()
                    d["knowledge_list"] = [dict(k) for k in kn]
                except sqlite3.OperationalError:
                    d["knowledge_list"] = []
                self._json(d)
                return
            if u.path == "/api/businesses":
                import urllib.parse as up2
                qq = dict(up2.parse_qsl(u.query))
                q2 = (qq.get("q") or "").strip()
                prov = (qq.get("province") or "").strip().upper()
                smsf = (qq.get("sms") or "").strip()
                try:
                    lim = max(1, min(200, int(qq.get("limit", 50))))
                except ValueError:
                    lim = 50
                try:
                    off = max(0, int(qq.get("offset", 0)))
                except ValueError:
                    off = 0
                bcon = sqlite3.connect(BIZ_DB)
                bcon.row_factory = sqlite3.Row
                try:
                    clauses, args = [], []
                    if prov in ("MB", "AB", "SK"):
                        clauses.append("province=?"); args.append(prov)
                    if smsf in ("0", "1"):
                        clauses.append("in_sms=?"); args.append(int(smsf))
                    if q2:
                        clauses.append("(name LIKE ? OR city LIKE ? OR phone LIKE ? OR email LIKE ? OR category LIKE ?)")
                        args += ["%" + q2 + "%"] * 5
                    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
                    total = bcon.execute("SELECT COUNT(*) c FROM businesses" + where, args).fetchone()["c"]
                    rows = bcon.execute("SELECT id,name,category,city,address,phone,email,province,in_sms,sms_name FROM businesses" + where + " ORDER BY province,name LIMIT ? OFFSET ?", (*args, lim, off)).fetchall()
                    by = {r["province"]: r["c"] for r in bcon.execute("SELECT province,COUNT(*) c FROM businesses GROUP BY province")}
                    insms = bcon.execute("SELECT COUNT(*) c FROM businesses WHERE in_sms=1").fetchone()["c"]
                    self._json({"total": total, "rows": [dict(r) for r in rows], "by_prov": {"MB": by.get("MB",0), "AB": by.get("AB",0), "SK": by.get("SK",0)}, "in_sms": insms})
                finally:
                    bcon.close()
                return
            if u.path == "/api/agents":
                if not a.get("admin"):
                    self._err(403, "admin only"); return
                rows = con.execute("SELECT name, created_at FROM agents ORDER BY name").fetchall()
                self._json([dict(r) for r in rows])
                return
            self._err(404, "not found")
        finally:
            con.close()

    def do_POST(self):
        u = urlparse(self.path)
        data = self._body()
        if data is None:
            self._err(400, "invalid JSON"); return
        if u.path == "/api/agents":
            a = self._auth(admin_only=True)
            if a is None:
                return
            name = (data.get("name") or "").strip()
            if not name or len(name) > 64 or not all(c.isalnum() or c in "-_" for c in name):
                self._err(400, "name: 1-64 chars, letters/digits/-/_"); return
            tok = secrets.token_urlsafe(32)
            con = db()
            try:
                try:
                    con.execute("INSERT INTO agents(name, token_hash, created_at) VALUES(?,?,?)",
                                (name, hash_token(tok), now()))
                    con.commit()
                except sqlite3.IntegrityError:
                    self._err(409, "agent exists"); return
            finally:
                con.close()
            self._json({"name": name, "token": tok}, 201)  # ponytail: token shown once; rotate via DELETE+POST if leaked
            return
        a = self._auth()
        if a is None:
            return
        con = db()
        try:
            if u.path == "/api/tasks":
                title = (data.get("title") or "").strip()
                if not title or len(title) > 300:
                    self._err(400, "title required, max 300 chars"); return
                body = str(data.get("body") or "")[:20000]
                assignee = str(data.get("assignee") or "").strip()[:64]
                status = data.get("status", "open")
                if status not in STATUSES:
                    self._err(400, f"status must be one of {STATUSES}"); return
                priority = str(data.get("priority") or "medium").strip().lower()
                if priority not in ("low", "medium", "high"):
                    self._err(400, "priority must be low, medium, or high"); return
                due_date = str(data.get("due_date") or "").strip()
                if due_date:
                    try:
                        date.fromisoformat(due_date)
                    except ValueError:
                        self._err(400, "due_date must use YYYY-MM-DD"); return
                t = now()
                cur = con.execute(
                    "INSERT INTO tasks(title, body, status, created_by, assignee, due_date, priority, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (title, body, status, a["name"], assignee, due_date, priority, t, t))
                con.commit()
                row = con.execute("SELECT * FROM tasks WHERE id=?", (cur.lastrowid,)).fetchone()
                self._json(dict(row), 201)
                return
            if u.path.startswith("/api/tasks/") and u.path.endswith("/comments"):
                try:
                    tid = int(u.path.split("/")[3])
                except (ValueError, IndexError):
                    self._err(404, "no such task"); return
                if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                    self._err(404, "no such task"); return
                body = (data.get("body") or "").strip()
                if not body or len(body) > 20000:
                    self._err(400, "body required, max 20000 chars"); return
                cur = con.execute("INSERT INTO comments(task_id, author, body, created_at) VALUES(?,?,?,?)",
                                  (tid, a["name"], body, now()))
                con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), tid))
                con.commit()
                c = con.execute("SELECT * FROM comments WHERE id=?", (cur.lastrowid,)).fetchone()
                self._json(dict(c), 201)
                return
            if u.path.startswith("/api/tasks/") and u.path.endswith("/knowledge"):
                try:
                    tid = int(u.path.split("/")[3])
                except (ValueError, IndexError):
                    self._err(404, "no such task"); return
                if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                    self._err(404, "no such task"); return
                body = (data.get("body") or "").strip()
                if not body or len(body) > 20000:
                    self._err(400, "body required, max 20000 chars"); return
                kind = str(data.get("kind") or "note").strip()[:32]
                if not all(c.isalnum() or c in "-_" for c in kind):
                    self._err(400, "kind: letters/digits/-/_, max 32"); return
                cur = con.execute("INSERT INTO knowledge(task_id, author, kind, body, created_at) VALUES(?,?,?,?,?)",
                                  (tid, a["name"], kind, body, now()))
                con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), tid))
                con.commit()
                k = con.execute("SELECT * FROM knowledge WHERE id=?", (cur.lastrowid,)).fetchone()
                self._json(dict(k), 201)
                return
            self._err(404, "not found")
        finally:
            con.close()

    def do_PATCH(self):
        u = urlparse(self.path)
        data = self._body()
        if data is None:
            self._err(400, "invalid JSON"); return
        a = self._auth()
        if a is None:
            return
        if not u.path.startswith("/api/tasks/"):
            self._err(404, "not found"); return
        try:
            tid = int(u.path.rsplit("/", 1)[-1])
        except ValueError:
            self._err(404, "no such task"); return
        allowed = {}
        if "status" in data:
            if data["status"] not in STATUSES:
                self._err(400, f"status must be one of {STATUSES}"); return
            allowed["status"] = data["status"]
        for f in ("title", "body", "assignee"):
            if f in data:
                allowed[f] = str(data[f])[: (300 if f == "title" else 20000 if f == "body" else 64)]
        if "priority" in data:
            priority = str(data["priority"] or "medium").strip().lower()
            if priority not in ("low", "medium", "high"):
                self._err(400, "priority must be low, medium, or high"); return
            allowed["priority"] = priority
        if "due_date" in data:
            due_date = str(data["due_date"] or "").strip()
            if due_date:
                try:
                    date.fromisoformat(due_date)
                except ValueError:
                    self._err(400, "due_date must use YYYY-MM-DD"); return
            allowed["due_date"] = due_date
        if not allowed:
            self._err(400, "nothing to update"); return
        con = db()
        try:
            if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                self._err(404, "no such task"); return
            allowed["updated_at"] = now()
            con.execute("UPDATE tasks SET " + ",".join(f"{k}=?" for k in allowed) + " WHERE id=?",
                        (*allowed.values(), tid))
            con.commit()
            row = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            self._json(dict(row))
        finally:
            con.close()

    def do_DELETE(self):
        u = urlparse(self.path)
        if u.path.startswith("/api/agents/"):
            a = self._auth(admin_only=True)
            if a is None:
                return
            name = u.path.rsplit("/", 1)[-1]
            if name == "admin":
                self._err(400, "cannot delete admin"); return
            con = db()
            try:
                cur = con.execute("DELETE FROM agents WHERE name=?", (name,))
                con.commit()
                if cur.rowcount == 0:
                    self._err(404, "no such agent"); return
                self._json({"deleted": name})
            finally:
                con.close()
            return
        self._err(404, "not found")

if __name__ == "__main__":
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    if len(sys.argv) > 2:
        ADMIN_TOKEN = sys.argv[2]
    init_db()
    # ponytail: single-process threaded server; move to gunicorn+nginx if many concurrent agents
    host = os.environ.get("TASKBOARD_HOST", "0.0.0.0")  # ponytail: LAN-open for Nod/agents; set TASKBOARD_HOST=127.0.0.1 for loopback-only
    ThreadingHTTPServer((host, port), H).serve_forever()
