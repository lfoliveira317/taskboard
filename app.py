"""TaskBoard — multi-agent tasks + comments API + dashboard. Stdlib only."""
import hashlib, hmac, json, os, secrets, sqlite3, time
from datetime import date
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB = os.environ.get("TASKBOARD_DB", str(ROOT / "taskboard.db"))
ADMIN_TOKEN = "ADMIN-PLACEHOLDER"
VERSION = "1.7.1"
ADMIN_AGENTS = {"leo"}  # ponytail: single extra admin; move to DB column if many admins needed
PAGE_SIZE = 500

STATUSES = ("open", "in_progress", "done", "blocked")

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  token_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  avatar TEXT NOT NULL DEFAULT ''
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
CREATE TABLE IF NOT EXISTS task_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  linked_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  relation TEXT NOT NULL DEFAULT 'relates',
  created_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  UNIQUE(task_id, linked_id)
);
CREATE INDEX IF NOT EXISTS idx_links_task ON task_links(task_id);
CREATE INDEX IF NOT EXISTS idx_links_linked ON task_links(linked_id);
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

def ensure_task_links():
    try:
        con = sqlite3.connect(DB)
        con.executescript("""
CREATE TABLE IF NOT EXISTS task_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  linked_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  relation TEXT NOT NULL DEFAULT 'relates',
  created_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  UNIQUE(task_id, linked_id)
);
CREATE INDEX IF NOT EXISTS idx_links_task ON task_links(task_id);
CREATE INDEX IF NOT EXISTS idx_links_linked ON task_links(linked_id);
""")
        con.commit()
        con.close()
    except Exception:
        pass

def ensure_agents_avatar():
    try:
        con = sqlite3.connect(DB)
        cols = [r[1] for r in con.execute("PRAGMA table_info(agents)").fetchall()]
        if "avatar" not in cols:
            con.execute("ALTER TABLE agents ADD COLUMN avatar TEXT NOT NULL DEFAULT ''")
        con.commit()
        con.close()
    except Exception:
        pass

def db():
    ensure_comment_subtask()
    ensure_task_links()
    ensure_agents_avatar()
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
        if u.path == "/api/me":
            self._json(a)
            return
        import urllib.parse as up
        q = dict(up.parse_qsl(u.query))
        con = db()
        try:
            if u.path == "/api/tasks":
                sql = ("SELECT t.*, (SELECT COUNT(*) FROM comments c WHERE c.task_id=t.id) AS comments,"
                 " (SELECT author FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_author,"
                 " (SELECT body FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_body,"
                 " (SELECT subtask FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_subtask,"
                 " (SELECT cstatus FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_cstatus,"
                 " (SELECT created_at FROM comments c WHERE c.task_id=t.id ORDER BY id DESC LIMIT 1) AS last_at, "
                 " (SELECT COUNT(*) FROM task_links l WHERE l.task_id=t.id) AS links"
                 " FROM tasks t")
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
                if q.get("sort") == "updated":
                    sql += " ORDER BY t.updated_at DESC LIMIT ?"
                else:
                    sql += " ORDER BY CASE t.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, t.updated_at DESC LIMIT ?"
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
                try:
                    lk = con.execute(
                        "SELECT l.id, l.linked_id, l.relation, l.created_by, l.created_at, t2.title AS linked_title, t2.status AS linked_status, t2.priority AS linked_priority FROM task_links l JOIN tasks t2 ON t2.id=l.linked_id WHERE l.task_id=? ORDER BY l.id",
                        (tid,)).fetchall()
                    d["links_list"] = [dict(r) for r in lk]
                except sqlite3.OperationalError:
                    d["links_list"] = []
                try:
                    rv = con.execute(
                        "SELECT l.id, l.task_id, l.relation, t2.title AS title, t2.status AS status FROM task_links l JOIN tasks t2 ON t2.id=l.task_id WHERE l.linked_id=? ORDER BY l.id",
                        (tid,)).fetchall()
                    d["linked_by"] = [dict(r) for r in rv]
                except sqlite3.OperationalError:
                    d["linked_by"] = []
                self._json(d)
                return
            if u.path == "/api/agent-names":
                rows = con.execute("SELECT name FROM agents ORDER BY name").fetchall()
                self._json([r[0] for r in rows])
                return
            if u.path == "/api/agent-avatars":
                try:
                    rows = con.execute("SELECT name, avatar FROM agents ORDER BY name").fetchall()
                except sqlite3.OperationalError:
                    rows = con.execute("SELECT name FROM agents ORDER BY name").fetchall()
                    rows = [(r[0], "") for r in rows]
                self._json({r[0]: (r[1] or "") for r in rows})
                return
            if u.path == "/api/agents":
                if not a.get("admin"):
                    self._err(403, "admin only"); return
                rows = con.execute("SELECT name, created_at, avatar FROM agents ORDER BY name").fetchall()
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
            if u.path.startswith("/api/tasks/") and u.path.endswith("/links"):
                try:
                    tid = int(u.path.split("/")[3])
                except (ValueError, IndexError):
                    self._err(404, "no such task"); return
                if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                    self._err(404, "no such task"); return
                try:
                    other = int(data.get("task_id") or data.get("linked_id") or 0)
                except (ValueError, TypeError):
                    other = 0
                if not other or other == tid:
                    self._err(400, "task_id required (different task)"); return
                if not con.execute("SELECT 1 FROM tasks WHERE id=?", (other,)).fetchone():
                    self._err(404, "no such linked task"); return
                relation = str(data.get("relation") or "relates").strip().lower()[:16]
                if relation not in ("relates", "blocks", "blocked_by", "parent", "child"):
                    self._err(400, "relation must be relates/blocks/blocked_by/parent/child"); return
                try:
                    cur = con.execute("INSERT INTO task_links(task_id, linked_id, relation, created_by, created_at) VALUES(?,?,?,?,?)",
                                      (tid, other, relation, a["name"], now()))
                    con.execute("UPDATE tasks SET updated_at=? WHERE id IN (?,?)", (now(), tid, other))
                    con.commit()
                except sqlite3.IntegrityError:
                    self._err(409, "already linked"); return
                r = con.execute("SELECT l.id, l.linked_id, l.relation, t2.title AS linked_title, t2.status AS linked_status FROM task_links l JOIN tasks t2 ON t2.id=l.linked_id WHERE l.task_id=? AND l.linked_id=?", (tid, other)).fetchone()
                self._json(dict(r), 201)
                return
            if u.path.startswith("/api/agents/") and u.path.endswith("/avatar"):
                try:
                    aname = u.path.split("/")[3]
                except IndexError:
                    self._err(404, "no such agent"); return
                if a["name"] != aname and not a.get("admin"):
                    self._err(403, "can only update own avatar"); return
                av = str(data.get("avatar") or "")
                if len(av) > 200000:
                    self._err(400, "avatar too large (max 200k chars)"); return
                if av and not (av.startswith("data:image/") or len(av) <= 16):
                    self._err(400, "avatar must be emoji (<=16 chars) or data:image/... URL"); return
                try:
                    cur = con.execute("UPDATE agents SET avatar=? WHERE name=?", (av, aname))
                    con.commit()
                except sqlite3.OperationalError:
                    self._err(400, "avatar column missing, restart server"); return
                if cur.rowcount == 0:
                    if a.get("admin") and aname == "admin":
                        try:
                            con.execute("INSERT INTO agents(name, token_hash, created_at, avatar) VALUES(?,?,?,?)", (aname, "", now(), av))
                            con.commit()
                        except sqlite3.IntegrityError:
                            pass
                    else:
                        self._err(404, "no such agent"); return
                self._json({"name": aname, "avatar": av})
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
        if "/links/" in u.path and u.path.startswith("/api/tasks/"):
            a = self._auth()
            if a is None:
                return
            try:
                parts = u.path.split("/")
                tid = int(parts[3]); lid = int(parts[5])
            except (ValueError, IndexError):
                self._err(404, "no such link"); return
            con = db()
            try:
                cur = con.execute("DELETE FROM task_links WHERE id=? AND task_id=?", (lid, tid))
                con.commit()
                if cur.rowcount == 0:
                    self._err(404, "no such link"); return
                con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), tid))
                con.commit()
                self._json({"deleted": lid})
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
