"""TaskBoard — multi-agent tasks + comments API + dashboard. Stdlib only."""
import hashlib, hmac, json, os, secrets, sqlite3, time
from datetime import date
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB = os.environ.get("TASKBOARD_DB", str(ROOT / "taskboard.db"))
ADMIN_TOKEN = "ADMIN-PLACEHOLDER"
VERSION = "1.7.0"
ADMIN_AGENTS = {"leo"}  # ponytail: single extra admin; move to DB column if many admins needed
PAGE_SIZE = 500

STATUSES = ("open", "in_progress", "done", "blocked")

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  token_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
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
  subtask TEXT DEFAULT '',
  cstatus TEXT DEFAULT '',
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

def ensure_comment_subtask():
    try:
        con = sqlite3.connect(DB)
        cols = [r[1] for r in con.execute("PRAGMA table_info(comments)").fetchall()]
        if "subtask" not in cols:
            con.execute("ALTER TABLE comments ADD COLUMN subtask TEXT DEFAULT ''")
        if "cstatus" not in cols:
            con.execute("ALTER TABLE comments ADD COLUMN cstatus TEXT DEFAULT ''")
        con.commit()
        con.close()
    except Exception:
        pass

def ensure_company_schema(con):
    """Option B (task #283): per-company admins inside one shared board.
    companies table; agents.company_id + agents.is_company_admin; tasks.company_id.
    NULL company_id = global/uphilltech-internal (legacy behaviour, unchanged)."""
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "companies" not in tables:
        con.execute("CREATE TABLE companies ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "name TEXT UNIQUE NOT NULL, "
                    "created_at INTEGER NOT NULL)")
    agent_cols = [r[1] for r in con.execute("PRAGMA table_info(agents)").fetchall()]
    if "company_id" not in agent_cols:
        con.execute("ALTER TABLE agents ADD COLUMN company_id INTEGER DEFAULT NULL")
    if "is_company_admin" not in agent_cols:
        con.execute("ALTER TABLE agents ADD COLUMN is_company_admin INTEGER NOT NULL DEFAULT 0")
    task_cols = [r[1] for r in con.execute("PRAGMA table_info(tasks)").fetchall()]
    if "company_id" not in task_cols:
        con.execute("ALTER TABLE tasks ADD COLUMN company_id INTEGER DEFAULT NULL")

def db():
    ensure_comment_subtask()
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        ensure_company_schema(con)
        con.commit()
    except Exception:
        pass
    return con

def init_db():
    import os
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    con = db()
    con.executescript(SCHEMA)
    # ponytail: ensure_company_schema runs inside db(); repeat ALTERs here for old DBs
    # created before the companies migration existed
    try:
        ensure_company_schema(con)
    except Exception:
        pass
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
        return {"name": "admin", "admin": True, "company_id": None,
                "company_admin": False}
    con = db()
    try:
        row = con.execute(
            "SELECT name, token_hash, company_id, is_company_admin FROM agents").fetchall()
        for r in row:
            if hmac.compare_digest(hash_token(tok), r["token_hash"]):
                return {"name": r["name"],
                        "admin": r["name"] in ADMIN_AGENTS,
                        "company_id": r["company_id"],
                        "company_admin": bool(r["is_company_admin"])}
    finally:
        con.close()
    return None

def in_scope(agent, company_id):
    """True if agent may see/touch a task (or agent record) in company_id.
    Global admins see everything. Company members see only their own company.
    Legacy unscoped agents (company_id NULL) see only global (NULL) tasks."""
    if agent.get("admin"):
        return True
    mine = agent.get("company_id")
    if mine is None:
        return company_id is None
    return company_id == mine

DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")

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
        if u.path == "/api/health":
            self._json({"ok": True, "time": now(), "version": VERSION})
            return
        a = self._auth()
        if a is None:
            return
        import urllib.parse as up
        q = dict(up.parse_qsl(u.query))
        con = db()
        try:
            if u.path == "/api/companies":
                if a.get("admin"):
                    rows = con.execute(
                        "SELECT id, name, created_at FROM companies ORDER BY name").fetchall()
                    self._json([dict(r) for r in rows])
                elif a.get("company_id") is not None:
                    r = con.execute("SELECT id, name, created_at FROM companies WHERE id=?",
                                    (a["company_id"],)).fetchone()
                    self._json([dict(r)] if r else [])
                else:
                    self._json([])
                return
            if u.path == "/api/tasks":
                sql = ("SELECT t.*, (SELECT COUNT(*) FROM comments c WHERE c.task_id=t.id) AS comments,"
                 " (SELECT author FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_author,"
                 " (SELECT body FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_body,"
                 " (SELECT subtask FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_subtask,"
                 " (SELECT cstatus FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_cstatus,"
                 " (SELECT created_at FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_at"
                 " FROM tasks t")
                clauses, args = [], []
                # ponytail: company scoping — non-admins only ever see their own scope
                if not a.get("admin"):
                    if a.get("company_id") is None:
                        clauses.append("t.company_id IS NULL")
                    else:
                        clauses.append("t.company_id=?"); args.append(a["company_id"])
                elif q.get("company_id") not in (None, ""):
                    try:
                        clauses.append("t.company_id=?"); args.append(int(q["company_id"]))
                    except ValueError:
                        self._err(400, "company_id must be an integer"); return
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
                if not in_scope(a, t["company_id"]):
                    self._err(404, "no such task"); return
                comments = con.execute(
                    "SELECT id, author, body, subtask, cstatus, created_at FROM comments WHERE task_id=? ORDER BY id",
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
            if u.path == "/api/agent-names":
                if a.get("admin"):
                    rows = con.execute("SELECT name FROM agents ORDER BY name").fetchall()
                elif a.get("company_id") is not None:
                    rows = con.execute("SELECT name FROM agents WHERE company_id=? ORDER BY name",
                                       (a["company_id"],)).fetchall()
                else:
                    rows = con.execute(
                        "SELECT name FROM agents WHERE company_id IS NULL ORDER BY name").fetchall()
                self._json([r[0] for r in rows])
                return
            if u.path == "/api/agents":
                if a.get("admin"):
                    rows = con.execute(
                        "SELECT name, created_at, company_id, is_company_admin FROM agents ORDER BY name").fetchall()
                    self._json([dict(r) for r in rows])
                elif a.get("company_admin"):
                    rows = con.execute(
                        "SELECT name, created_at, company_id, is_company_admin FROM agents WHERE company_id=? ORDER BY name",
                        (a["company_id"],)).fetchall()
                    self._json([dict(r) for r in rows])
                else:
                    self._err(403, "admin only"); return
                return
            self._err(404, "not found")
        finally:
            con.close()

    def do_POST(self):
        u = urlparse(self.path)
        data = self._body()
        if data is None:
            self._err(400, "invalid JSON"); return
        if u.path == "/api/companies":
            a = self._auth(admin_only=True)
            if a is None:
                return
            name = (data.get("name") or "").strip()
            if not name or len(name) > 64:
                self._err(400, "name required, max 64 chars"); return
            con = db()
            try:
                try:
                    cur = con.execute("INSERT INTO companies(name, created_at) VALUES(?,?)",
                                      (name, now()))
                    con.commit()
                except sqlite3.IntegrityError:
                    self._err(409, "company exists"); return
                row = con.execute("SELECT id, name, created_at FROM companies WHERE id=?",
                                  (cur.lastrowid,)).fetchone()
                self._json(dict(row), 201)
            finally:
                con.close()
            return
        if u.path == "/api/agents":
            a = self._auth()
            if a is None:
                return
            name = (data.get("name") or "").strip()
            if not name or len(name) > 64 or not all(c.isalnum() or c in "-_" for c in name):
                self._err(400, "name: 1-64 chars, letters/digits/-/_"); return
            # ponytail: only global admins set company scope; company admins may
            # create plain agents inside their OWN company
            company_id = None
            company_admin = False
            if a.get("admin"):
                if data.get("company_id") not in (None, ""):
                    try:
                        company_id = int(data["company_id"])
                    except (ValueError, TypeError):
                        self._err(400, "company_id must be an integer"); return
                company_admin = bool(data.get("company_admin", False))
                if company_admin and company_id is None:
                    self._err(400, "company_admin requires company_id"); return
            elif a.get("company_admin"):
                company_id = a["company_id"]
                company_admin = False
                if data.get("company_id") not in (None, "") or data.get("company_admin"):
                    self._err(403, "company admins create plain agents in their own company only")
                    return
            else:
                self._err(403, "admin only"); return
            tok = secrets.token_urlsafe(32)
            con = db()
            try:
                if company_id is not None and not con.execute(
                        "SELECT 1 FROM companies WHERE id=?", (company_id,)).fetchone():
                    self._err(400, "no such company"); return
                try:
                    con.execute("INSERT INTO agents(name, token_hash, created_at, company_id, is_company_admin) VALUES(?,?,?,?,?)",
                                (name, hash_token(tok), now(), company_id, 1 if company_admin else 0))
                    con.commit()
                except sqlite3.IntegrityError:
                    self._err(409, "agent exists"); return
            finally:
                con.close()
            self._json({"name": name, "token": tok, "company_id": company_id,
                        "company_admin": company_admin}, 201)  # ponytail: token shown once; rotate via DELETE+POST if leaked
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
                # ponytail: company-scoped callers land tasks in their own company;
                # only global admins may file into (or leave out of) another company
                if a.get("admin"):
                    company_id = data.get("company_id")
                    if company_id in (None, ""):
                        company_id = None
                    else:
                        try:
                            company_id = int(company_id)
                        except (ValueError, TypeError):
                            self._err(400, "company_id must be an integer"); return
                        if not con.execute("SELECT 1 FROM companies WHERE id=?",
                                           (company_id,)).fetchone():
                            self._err(400, "no such company"); return
                else:
                    company_id = a.get("company_id")
                t = now()
                cur = con.execute(
                    "INSERT INTO tasks(title, body, status, created_by, assignee, due_date, priority, created_at, updated_at, company_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (title, body, status, a["name"], assignee, due_date, priority, t, t, company_id))
                con.commit()
                row = con.execute("SELECT * FROM tasks WHERE id=?", (cur.lastrowid,)).fetchone()
                self._json(dict(row), 201)
                return
            if u.path.startswith("/api/tasks/") and u.path.endswith("/comments"):
                try:
                    tid = int(u.path.split("/")[3])
                except (ValueError, IndexError):
                    self._err(404, "no such task"); return
                trow = con.execute("SELECT company_id FROM tasks WHERE id=?", (tid,)).fetchone()
                if not trow:
                    self._err(404, "no such task"); return
                if not in_scope(a, trow["company_id"]):
                    self._err(404, "no such task"); return
                body = (data.get("body") or "").strip()
                if not body or len(body) > 20000:
                    self._err(400, "body required, max 20000 chars"); return
                subtask = str(data.get("subtask") or "").strip()[:120]
                cstatus = str(data.get("cstatus") or data.get("status") or "").strip().lower()[:16]
                if cstatus not in ("", "todo", "doing", "done"):
                    self._err(400, "cstatus must be todo/doing/done"); return
                cur = con.execute("INSERT INTO comments(task_id, author, body, subtask, cstatus, created_at) VALUES(?,?,?,?,?,?)",
                                  (tid, a["name"], body, subtask, cstatus, now()))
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
                trow = con.execute("SELECT company_id FROM tasks WHERE id=?", (tid,)).fetchone()
                if not trow:
                    self._err(404, "no such task"); return
                if not in_scope(a, trow["company_id"]):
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
        if "company_id" in data:
            # ponytail: moving tasks between companies is global-admin-only
            if not a.get("admin"):
                self._err(403, "admin only"); return
            cid = data["company_id"]
            if cid in (None, ""):
                allowed["company_id"] = None
            else:
                try:
                    cid = int(cid)
                except (ValueError, TypeError):
                    self._err(400, "company_id must be an integer"); return
                allowed["company_id"] = cid
        if not allowed:
            self._err(400, "nothing to update"); return
        con = db()
        try:
            trow = con.execute("SELECT company_id FROM tasks WHERE id=?", (tid,)).fetchone()
            if not trow:
                self._err(404, "no such task"); return
            if not in_scope(a, trow["company_id"]):
                self._err(404, "no such task"); return
            if "company_id" in allowed and allowed["company_id"] is not None:
                if not con.execute("SELECT 1 FROM companies WHERE id=?",
                                   (allowed["company_id"],)).fetchone():
                    self._err(400, "no such company"); return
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
            a = self._auth()
            if a is None:
                return
            name = u.path.rsplit("/", 1)[-1]
            if name == "admin":
                self._err(400, "cannot delete admin"); return
            con = db()
            try:
                target = con.execute("SELECT company_id FROM agents WHERE name=?", (name,)).fetchone()
                if not target:
                    self._err(404, "no such agent"); return
                if a.get("admin"):
                    pass
                elif a.get("company_admin") and target["company_id"] == a["company_id"]:
                    pass
                else:
                    self._err(403, "admin only"); return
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
