"""TaskBoard — multi-agent tasks + comments API + dashboard. Stdlib only."""
import calendar, hashlib, hmac, json, os, re, secrets, sqlite3, threading, time
from datetime import date
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB = os.environ.get("TASKBOARD_DB", str(ROOT / "taskboard.db"))
ADMIN_TOKEN = "ADMIN-PLACEHOLDER"
VERSION = "1.7.6"
ADMIN_AGENTS = {"leo", "leo-phone"}  # agent tokens with admin privileges (leo + leo-phone)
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
  workflow_id INTEGER,
  workflow_step_id INTEGER,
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
CREATE TABLE IF NOT EXISTS agent_limits (
  agent TEXT PRIMARY KEY,
  token_limit INTEGER NOT NULL DEFAULT 0,
  warn_pct INTEGER NOT NULL DEFAULT 80,
  period TEXT NOT NULL DEFAULT 'all',
  enabled INTEGER NOT NULL DEFAULT 1,
  note TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS token_usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  agent TEXT NOT NULL,
  model TEXT NOT NULL DEFAULT '',
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_tokens INTEGER NOT NULL DEFAULT 0,
  reasoning_tokens INTEGER NOT NULL DEFAULT 0,
  total_tokens INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_token_usage_agent ON token_usage(agent, created_at);
CREATE TABLE IF NOT EXISTS workflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  goal TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  created_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  position INTEGER NOT NULL DEFAULT 0,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  agent TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  task_id INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wf_steps_wf ON workflow_steps(workflow_id, position);
CREATE TABLE IF NOT EXISTS oracle_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL DEFAULT 'analyze',
  question TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  summary TEXT NOT NULL DEFAULT '',
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  total_tokens INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  created_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_oracle_runs_kind ON oracle_runs(kind, id);
CREATE TABLE IF NOT EXISTS oracle_alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  level TEXT NOT NULL DEFAULT 'info',
  agent TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'token',
  message TEXT NOT NULL DEFAULT '',
  dedupe_key TEXT UNIQUE,
  acknowledged INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oracle_proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER,
  dedupe_key TEXT UNIQUE,
  action TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  why TEXT NOT NULL DEFAULT '',
  priority TEXT NOT NULL DEFAULT 'medium',
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending',
  created_by TEXT NOT NULL DEFAULT 'oracle',
  created_at INTEGER NOT NULL,
  applied_at INTEGER,
  applied_by TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_oracle_proposals_status ON oracle_proposals(status, id DESC);
CREATE TABLE IF NOT EXISTS tb_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS activity_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'event',
  action TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  task_id INTEGER,
  workflow_id INTEGER,
  agent TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_log_id ON activity_log(id DESC);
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

ORACLE_TABLES = """
CREATE TABLE IF NOT EXISTS agent_limits (
  agent TEXT PRIMARY KEY,
  token_limit INTEGER NOT NULL DEFAULT 0,
  warn_pct INTEGER NOT NULL DEFAULT 80,
  period TEXT NOT NULL DEFAULT 'all',
  enabled INTEGER NOT NULL DEFAULT 1,
  note TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS token_usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  agent TEXT NOT NULL,
  model TEXT NOT NULL DEFAULT '',
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_tokens INTEGER NOT NULL DEFAULT 0,
  reasoning_tokens INTEGER NOT NULL DEFAULT 0,
  total_tokens INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_token_usage_agent ON token_usage(agent, created_at);
CREATE TABLE IF NOT EXISTS workflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  goal TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  created_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  position INTEGER NOT NULL DEFAULT 0,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  agent TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  task_id INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wf_steps_wf ON workflow_steps(workflow_id, position);
CREATE TABLE IF NOT EXISTS oracle_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL DEFAULT 'analyze',
  question TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  summary TEXT NOT NULL DEFAULT '',
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  total_tokens INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  created_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_oracle_runs_kind ON oracle_runs(kind, id);
CREATE TABLE IF NOT EXISTS oracle_alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  level TEXT NOT NULL DEFAULT 'info',
  agent TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'token',
  message TEXT NOT NULL DEFAULT '',
  dedupe_key TEXT UNIQUE,
  acknowledged INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oracle_proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER,
  dedupe_key TEXT UNIQUE,
  action TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  why TEXT NOT NULL DEFAULT '',
  priority TEXT NOT NULL DEFAULT 'medium',
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending',
  created_by TEXT NOT NULL DEFAULT 'oracle',
  created_at INTEGER NOT NULL,
  applied_at INTEGER,
  applied_by TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_oracle_proposals_status ON oracle_proposals(status, id DESC);
CREATE TABLE IF NOT EXISTS tb_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS activity_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'event',
  action TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  task_id INTEGER,
  workflow_id INTEGER,
  agent TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_log_id ON activity_log(id DESC);
"""

def ensure_oracle_schema():
    try:
        con = sqlite3.connect(DB, timeout=10)
        con.executescript(ORACLE_TABLES)
        cols = [r[1] for r in con.execute("PRAGMA table_info(tasks)").fetchall()]
        if cols:
            if "workflow_id" not in cols:
                con.execute("ALTER TABLE tasks ADD COLUMN workflow_id INTEGER")
            if "workflow_step_id" not in cols:
                con.execute("ALTER TABLE tasks ADD COLUMN workflow_step_id INTEGER")
        con.commit()
        con.close()
    except Exception:
        pass

def db():
    ensure_comment_subtask()
    ensure_task_links()
    ensure_agents_avatar()
    ensure_oracle_schema()
    con = sqlite3.connect(DB, timeout=10)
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
        row = con.execute(
            "SELECT a.name, a.token_hash, COALESCE(l.enabled, 1) AS enabled "
            "FROM agents a LEFT JOIN agent_limits l ON l.agent = a.name").fetchall()
        for r in row:
            if hmac.compare_digest(hash_token(tok), r["token_hash"]):
                return {"name": r["name"], "admin": r["name"] in ADMIN_AGENTS,
                        "paused": not bool(r["enabled"])}
    finally:
        con.close()
    return None


# ---------------------------------------------------------------------------
# Oracle brain, workflow orchestration, and agent token control (v1.7.3)
# ---------------------------------------------------------------------------
try:
    import llm_go
except Exception:
    llm_go = None

def _int(v, default=0, lo=0, hi=10**15):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))

def get_setting(key, default=""):
    con = db()
    try:
        row = con.execute("SELECT value FROM tb_settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default
    except sqlite3.OperationalError:
        return default
    finally:
        con.close()

def set_setting(key, value):
    con = db()
    try:
        con.execute("INSERT INTO tb_settings(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        con.commit()
    finally:
        con.close()

def log_event(actor, kind, action, summary, detail="", task_id=None, workflow_id=None, agent=None):
    try:
        con = db()
        try:
            cur = con.execute(
                "INSERT INTO activity_log(actor,kind,action,summary,detail,task_id,workflow_id,agent,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (str(actor or "system")[:64], str(kind or "event")[:24], str(action or "")[:32],
                 str(summary or "")[:400], str(detail or "")[:1000], task_id, workflow_id,
                 str(agent or "")[:64], now()))
            con.commit()
            rid = cur.lastrowid or 0
            if rid and rid % 500 == 0:
                con.execute("DELETE FROM activity_log WHERE id < ?", (rid - 3000,))
                con.commit()
        finally:
            con.close()
    except Exception:
        pass

def period_start(period):
    t = now()
    if period == "daily":
        return t - (t % 86400)
    if period == "weekly":
        day_start = t - (t % 86400)
        return day_start - (time.gmtime(t).tm_wday % 7) * 86400
    if period == "monthly":
        tm = time.gmtime(t)
        return calendar.timegm((tm.tm_year, tm.tm_mon, 1, 0, 0, 0))
    return 0

def _agent_status(enabled, limit, warn_pct, used):
    if not enabled:
        return "paused"
    if limit <= 0:
        return "unlimited"
    pct = used * 100.0 / limit
    if pct >= 100:
        return "exhausted"
    if pct >= 95:
        return "critical"
    if pct >= max(1, min(99, warn_pct)):
        return "warning"
    return "ok"

def sync_token_alerts(agents):
    con = db()
    pending_logs = []
    try:
        for a in agents:
            name = a["name"]
            st = a["status"]
            if st in ("warning", "critical", "exhausted") and a.get("enabled", True):
                key = "token:%s:%s" % (name, st)
                level = "critical" if st in ("critical", "exhausted") else "warning"
                msg = "%s is %s: %s / %s tokens used (%s%% of %s budget, %s left)." % (
                    name, st, format(a["used"], ","), format(a["token_limit"], ","),
                    a["pct"], a["period"], format(a["remaining"], ","))
                ex = con.execute("SELECT id, acknowledged FROM oracle_alerts WHERE dedupe_key=?", (key,)).fetchone()
                if not ex:
                    con.execute("INSERT OR IGNORE INTO oracle_alerts(level, agent, kind, message, dedupe_key, acknowledged, created_at) "
                                "VALUES(?,?,?,?,?,0,?)", (level, name, "token", msg, key, now()))
                    pending_logs.append((msg, level, name))
                elif ex["acknowledged"]:
                    con.execute("UPDATE oracle_alerts SET acknowledged=0, message=?, level=?, created_at=? WHERE id=?",
                                (msg, level, now(), ex["id"]))
                    pending_logs.append((msg, level, name))
                con.execute("UPDATE oracle_alerts SET acknowledged=1 WHERE kind='token' AND agent=? "
                            "AND acknowledged=0 AND dedupe_key<>?", (name, key))
            elif st in ("ok", "unlimited", "paused"):
                con.execute("UPDATE oracle_alerts SET acknowledged=1 WHERE kind='token' AND agent=? AND acknowledged=0", (name,))
        con.commit()
        alerts = [dict(r) for r in con.execute(
            "SELECT * FROM oracle_alerts WHERE acknowledged=0 ORDER BY id DESC LIMIT 50").fetchall()]
    finally:
        con.close()
    for msg, level, name in pending_logs:
        log_event("oracle", "token", "alert", msg, "level=" + level, agent=name)
    return alerts

def token_summary(sync_alerts=True):
    con = db()
    try:
        agents = [dict(r) for r in con.execute("SELECT name FROM agents ORDER BY name").fetchall()]
        limits = {r["agent"]: dict(r) for r in con.execute("SELECT * FROM agent_limits").fetchall()}
        used_names = {r["agent"] for r in con.execute("SELECT DISTINCT agent FROM token_usage").fetchall()}
        names = sorted({a["name"] for a in agents} | used_names | set(limits.keys()))
        out_agents = []
        t = now()
        for name in names:
            lim = limits.get(name, {})
            limit = _int(lim.get("token_limit", 0), 0, 0, 10**15)
            warn_pct = _int(lim.get("warn_pct", 80), 80, 0, 100)
            period = lim.get("period") or "all"
            if period not in ("all", "daily", "weekly", "monthly"):
                period = "all"
            enabled = bool(_int(lim.get("enabled", 1), 1, 0, 1))
            start = period_start(period)
            row = con.execute(
                "SELECT COALESCE(SUM(total_tokens),0) AS used, COALESCE(SUM(input_tokens),0) AS inp,"
                " COALESCE(SUM(output_tokens),0) AS outp, COALESCE(SUM(cache_tokens),0) AS cache,"
                " COALESCE(SUM(reasoning_tokens),0) AS reasoning, COUNT(*) AS calls,"
                " COALESCE(MAX(created_at),0) AS last_used_at FROM token_usage "
                "WHERE agent=? AND created_at>=?", (name, start)).fetchone()
            used = _int(row["used"], 0, 0, 10**15)
            burn = _int(con.execute("SELECT COALESCE(SUM(total_tokens),0) FROM token_usage WHERE agent=? AND created_at>=?",
                                    (name, t - 3600)).fetchone()[0], 0, 0, 10**15)
            last24 = _int(con.execute("SELECT COALESCE(SUM(total_tokens),0) FROM token_usage WHERE agent=? AND created_at>=?",
                                      (name, t - 86400)).fetchone()[0], 0, 0, 10**15)
            status = _agent_status(enabled, limit, warn_pct, used)
            pct = round(used * 100.0 / limit, 1) if limit > 0 else None
            remaining = (limit - used) if limit > 0 else None
            if remaining is not None and remaining < 0:
                remaining = 0
            by_model = [dict(r) for r in con.execute(
                "SELECT model, COALESCE(SUM(total_tokens),0) AS tokens, COUNT(*) AS calls FROM token_usage "
                "WHERE agent=? AND created_at>=? GROUP BY model ORDER BY tokens DESC LIMIT 6",
                (name, start)).fetchall()]
            out_agents.append({
                "name": name, "enabled": enabled, "is_agent": any(a["name"] == name for a in agents),
                "token_limit": limit, "warn_pct": warn_pct, "period": period, "note": lim.get("note", ""),
                "used": used, "input": _int(row["inp"]), "output": _int(row["outp"]),
                "cache": _int(row["cache"]), "reasoning": _int(row["reasoning"]),
                "calls": _int(row["calls"]), "last_used_at": _int(row["last_used_at"]),
                "burn_1h": burn, "last_24h": last24, "pct": pct, "remaining": remaining,
                "status": status, "by_model": by_model,
                "eta_minutes": (round(remaining / (burn / 60.0)) if (remaining is not None and burn > 0) else None),
            })
        totals = {
            "agents": len(out_agents),
            "used": sum(a["used"] for a in out_agents),
            "limit": sum(a["token_limit"] for a in out_agents),
            "burn_1h": sum(a["burn_1h"] for a in out_agents),
            "last_24h": sum(a["last_24h"] for a in out_agents),
            "calls": sum(a["calls"] for a in out_agents),
        }
        totals["remaining"] = max(0, totals["limit"] - totals["used"]) if totals["limit"] > 0 else None
        alerts = [dict(r) for r in con.execute(
            "SELECT * FROM oracle_alerts WHERE acknowledged=0 ORDER BY id DESC LIMIT 50").fetchall()]
    finally:
        con.close()
    if sync_alerts:
        alerts = sync_token_alerts(out_agents)
    return {"time": now(), "agents": out_agents, "totals": totals, "alerts": alerts}

def record_usage(agent, data, source="api"):
    agent = str(agent or "").strip()[:64]
    if not agent:
        raise ValueError("agent required")
    model = str(data.get("model") or "")[:80]
    inp = _int(data.get("input_tokens", data.get("prompt_tokens", 0)), 0, 0, 10**15)
    outp = _int(data.get("output_tokens", data.get("completion_tokens", 0)), 0, 0, 10**15)
    cache = _int(data.get("cache_tokens", data.get("cache_read_tokens", 0)), 0, 0, 10**15)
    reasoning = _int(data.get("reasoning_tokens", 0), 0, 0, 10**15)
    total = _int(data.get("total_tokens", 0), 0, 0, 10**15) or (inp + outp)
    if total <= 0:
        raise ValueError("token counts required (input/output or total)")
    src = str(data.get("source") or source)[:64]
    note = str(data.get("note") or "")[:500]
    con = db()
    try:
        cur = con.execute(
            "INSERT INTO token_usage(agent,model,input_tokens,output_tokens,cache_tokens,reasoning_tokens,"
            "total_tokens,source,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (agent, model, inp, outp, cache, reasoning, total, src, note, now()))
        con.commit()
        row = dict(con.execute("SELECT * FROM token_usage WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()
    if not src.startswith("oracle"):
        log_event(agent, "token", "usage",
                  "%s used %s tokens%s" % (agent, format(total, ","), (" on " + model) if model else ""),
                  "input %s · output %s · cache %s · reasoning %s" % (format(inp, ","), format(outp, ","), format(cache, ","), format(reasoning, ",")),
                  agent=agent)
    ts = token_summary()
    low = any(a["name"] == agent and a["status"] in ("warning", "critical", "exhausted") for a in ts["agents"])
    if low:
        try:
            threading.Thread(target=_maybe_auto_oracle, daemon=True).start()
        except Exception:
            pass
    return row

def _workflow_detail(row, con):
    wf = dict(row)
    steps = [dict(r) for r in con.execute(
        "SELECT s.*, t.title AS task_title, t.status AS task_status, t.assignee AS task_assignee "
        "FROM workflow_steps s LEFT JOIN tasks t ON t.id=s.task_id WHERE s.workflow_id=? "
        "ORDER BY s.position, s.id", (wf["id"],)).fetchall()]
    done = sum(1 for x in steps if x["status"] == "done")
    wf["steps"] = steps
    wf["progress"] = {"done": done, "total": len(steps),
                      "pct": round(done * 100.0 / len(steps), 1) if steps else 0}
    wf["next_step"] = next((x for x in steps if x["status"] != "done"), None)
    wf["tasks_count"] = sum(1 for x in steps if x.get("task_id"))
    return wf

def _get_workflow(wfid):
    con = db()
    try:
        row = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
        return _workflow_detail(row, con) if row else None
    finally:
        con.close()

def create_workflow(name, goal, description, steps, created_by, status="active"):
    name = str(name or "").strip()[:140]
    if not name:
        raise ValueError("name required, max 140 chars")
    goal = str(goal or "")[:4000]
    description = str(description or "")[:8000]
    if status not in ("active", "paused", "done"):
        status = "active"
    clean_steps = []
    for step in (steps or []):
        if isinstance(step, str):
            step = {"title": step}
        if not isinstance(step, dict):
            continue
        title = str(step.get("title") or "").strip()[:200]
        if not title:
            continue
        clean_steps.append({
            "title": title,
            "description": str(step.get("description") or "")[:4000],
            "agent": str(step.get("agent") or step.get("assignee") or "").strip()[:64],
        })
        if len(clean_steps) >= 30:
            break
    con = db()
    try:
        t = now()
        cur = con.execute(
            "INSERT INTO workflows(name,goal,description,status,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?)", (name, goal, description, status, created_by, t, t))
        wfid = cur.lastrowid
        for pos, step in enumerate(clean_steps):
            con.execute(
                "INSERT INTO workflow_steps(workflow_id,position,title,description,agent,status,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (wfid, pos, step["title"], step["description"], step["agent"], "pending", t, t))
        con.commit()
        row = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
        log_event(created_by, "workflow", "created",
                  "Workflow #%s created: %s (%s steps)" % (wfid, name[:160], len(clean_steps)),
                  goal[:260], workflow_id=wfid, agent=clean_steps[0]["agent"] if clean_steps else "")
        return _workflow_detail(row, con)
    finally:
        con.close()

def create_task_record(a, data):
    title = (data.get("title") or "").strip()
    if not title or len(title) > 300:
        raise ValueError("title required, max 300 chars")
    body = str(data.get("body") or "")[:20000]
    assignee = str(data.get("assignee") or "").strip()[:64]
    status = data.get("status", "open")
    if status not in STATUSES:
        raise ValueError("status must be one of %s" % (STATUSES,))
    priority = str(data.get("priority") or "medium").strip().lower()
    if priority not in ("low", "medium", "high"):
        raise ValueError("priority must be low, medium, or high")
    due_date = str(data.get("due_date") or "").strip()
    if due_date:
        try:
            date.fromisoformat(due_date)
        except ValueError:
            raise ValueError("due_date must use YYYY-MM-DD")
    workflow_id = _int(data.get("workflow_id", 0), 0, 0, 10**9) or None
    workflow_step_id = _int(data.get("workflow_step_id", 0), 0, 0, 10**9) or None
    con = db()
    try:
        if workflow_id and not con.execute("SELECT 1 FROM workflows WHERE id=?", (workflow_id,)).fetchone():
            raise ValueError("workflow_id not found")
        if workflow_step_id:
            step_row = con.execute("SELECT * FROM workflow_steps WHERE id=?", (workflow_step_id,)).fetchone()
            if not step_row:
                raise ValueError("workflow_step_id not found")
            if not workflow_id:
                workflow_id = step_row["workflow_id"]
        t = now()
        cur = con.execute(
            "INSERT INTO tasks(title, body, status, created_by, assignee, due_date, priority, "
            "workflow_id, workflow_step_id, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (title, body, status, a["name"], assignee, due_date, priority, workflow_id, workflow_step_id, t, t))
        tid = cur.lastrowid
        if workflow_step_id:
            con.execute("UPDATE workflow_steps SET task_id=?, updated_at=? WHERE id=?", (tid, t, workflow_step_id))
            if status in ("open", "in_progress"):
                con.execute("UPDATE workflow_steps SET status='active', updated_at=? WHERE id=? AND status='pending'",
                            (t, workflow_step_id))
            if workflow_id:
                con.execute("UPDATE workflows SET updated_at=? WHERE id=?", (t, workflow_id))
        con.commit()
        log_event(a["name"], "task", "created",
                  "Task #%s created: %s%s" % (tid, title[:170], (" → " + assignee) if assignee else ""),
                  body[:260], task_id=tid, workflow_id=workflow_id, agent=assignee)
        return dict(con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
    finally:
        con.close()

def sync_workflow_for_task(tid, con):
    task = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not task or not task["workflow_step_id"]:
        return
    step = con.execute("SELECT * FROM workflow_steps WHERE id=?", (task["workflow_step_id"],)).fetchone()
    if not step:
        return
    wf = con.execute("SELECT * FROM workflows WHERE id=?", (step["workflow_id"],)).fetchone()
    if not wf:
        return
    t = now()
    if task["status"] == "done":
        con.execute("UPDATE workflow_steps SET status='done', updated_at=? WHERE id=?", (t, step["id"]))
        remaining = con.execute("SELECT COUNT(*) FROM workflow_steps WHERE workflow_id=? AND status<>'done'",
                                (step["workflow_id"],)).fetchone()[0]
        if remaining == 0:
            con.execute("UPDATE workflows SET status='done', updated_at=? WHERE id=?", (t, wf["id"]))
        else:
            if wf["status"] == "active":
                nxt = con.execute("SELECT id FROM workflow_steps WHERE workflow_id=? AND status IN ('pending','active') "
                                  "ORDER BY position,id LIMIT 1", (step["workflow_id"],)).fetchone()
                if nxt:
                    con.execute("UPDATE workflow_steps SET status='active', updated_at=? WHERE id=? AND status='pending'",
                                (t, nxt["id"]))
            con.execute("UPDATE workflows SET updated_at=? WHERE id=?", (t, wf["id"]))
    elif task["status"] == "in_progress":
        if step["status"] == "pending":
            con.execute("UPDATE workflow_steps SET status='active', updated_at=? WHERE id=?", (t, step["id"]))
        con.execute("UPDATE workflows SET updated_at=? WHERE id=?", (t, wf["id"]))

def advance_workflow(wfid, step_id=None, assignee=None, actor="system"):
    con = db()
    try:
        wf = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
        if not wf:
            raise LookupError("workflow not found")
        if wf["status"] == "paused":
            raise ValueError("workflow is paused")
        if wf["status"] == "done":
            raise ValueError("workflow is done")
        if step_id:
            step = con.execute("SELECT * FROM workflow_steps WHERE id=? AND workflow_id=?",
                               (step_id, wfid)).fetchone()
            if not step:
                raise LookupError("step not found")
        else:
            step = con.execute("SELECT * FROM workflow_steps WHERE workflow_id=? AND status IN ('active','pending') "
                               "ORDER BY position,id LIMIT 1", (wfid,)).fetchone()
            if not step:
                raise ValueError("no pending step in workflow")
        if step["task_id"]:
            task = con.execute("SELECT * FROM tasks WHERE id=?", (step["task_id"],)).fetchone()
            if task and task["status"] != "done":
                return {"workflow": _workflow_detail(wf, con), "step": dict(step), "task": dict(task), "existing": True}
            if task and task["status"] == "done":
                con.execute("UPDATE workflow_steps SET status='done', updated_at=? WHERE id=?", (now(), step["id"]))
                step = con.execute("SELECT * FROM workflow_steps WHERE workflow_id=? AND status IN ('active','pending') "
                                   "AND id<>? ORDER BY position,id LIMIT 1", (wfid, step["id"])).fetchone()
                if not step:
                    con.execute("UPDATE workflows SET status='done', updated_at=? WHERE id=?", (now(), wfid))
                    con.commit()
                    raise ValueError("workflow has no pending steps")
        agenda = (assignee or step["agent"] or "").strip()[:64]
        t = now()
        pos = con.execute("SELECT COUNT(*) FROM workflow_steps WHERE workflow_id=? AND position<?",
                          (wfid, step["position"])).fetchone()[0] + 1
        total = con.execute("SELECT COUNT(*) FROM workflow_steps WHERE workflow_id=?", (wfid,)).fetchone()[0]
        body = ((step["description"] or "") +
                "\n\nWorkflow #%s — %s · step %s/%s: %s\nComplete this step, post what you did, then mark the task done so the workflow advances." %
                (wfid, wf["name"], pos, total, step["title"]))[:20000]
        cur = con.execute(
            "INSERT INTO tasks(title,body,status,created_by,assignee,due_date,priority,workflow_id,workflow_step_id,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (step["title"][:300], body, "open", actor, agenda, "", "high", wfid, step["id"], t, t))
        tid = cur.lastrowid
        con.execute("UPDATE workflow_steps SET status='active', task_id=?, updated_at=? WHERE id=?",
                    (tid, t, step["id"]))
        if not step["agent"] and agenda:
            con.execute("UPDATE workflow_steps SET agent=? WHERE id=?", (agenda, step["id"]))
        con.execute("UPDATE workflows SET updated_at=?, status=CASE WHEN status='done' THEN 'active' ELSE status END WHERE id=?",
                    (t, wfid))
        con.commit()
        new_step = dict(con.execute("SELECT * FROM workflow_steps WHERE id=?", (step["id"],)).fetchone())
        new_task = dict(con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
        wfrow = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
        log_event(actor, "workflow", "advance",
                  "Workflow #%s advanced → Task #%s created: %s" % (wfid, tid, step["title"][:150]),
                  "Agent: %s" % (agenda or "unassigned"), task_id=tid, workflow_id=wfid, agent=agenda)
        return {"workflow": _workflow_detail(wfrow, con), "step": new_step, "task": new_task}
    finally:
        con.close()

def build_board_snapshot(focus="operations"):
    con = db()
    try:
        tasks = [dict(r) for r in con.execute(
            "SELECT id,title,status,assignee,priority,due_date,workflow_id,workflow_step_id,created_at,updated_at "
            "FROM tasks ORDER BY updated_at DESC LIMIT 500").fetchall()]
        wfs = []
        for row in con.execute("SELECT * FROM workflows ORDER BY updated_at DESC LIMIT 30").fetchall():
            wfs.append(_workflow_detail(row, con))
        recent_comments = [dict(r) for r in con.execute(
            "SELECT c.task_id, c.author, c.subtask, c.cstatus, c.body, c.created_at FROM comments c "
            "ORDER BY c.id DESC LIMIT 14").fetchall()]
    finally:
        con.close()
    ts = token_summary(sync_alerts=True)
    order = {"high": 0, "medium": 1, "low": 2}
    active = [t for t in tasks if t["status"] != "done"]
    active.sort(key=lambda t: (order.get(t["priority"], 1), t["status"] == "blocked", -t["updated_at"]))
    tnow = now()
    snap = {
        "now": tnow,
        "focus": focus,
        "task_counts": {s: sum(1 for t in tasks if t["status"] == s) for s in STATUSES},
        "active_tasks": [
            {"id": t["id"], "title": t["title"][:160], "status": t["status"], "assignee": t["assignee"],
             "priority": t["priority"], "due": t["due_date"], "workflow_id": t["workflow_id"],
             "workflow_step_id": t["workflow_step_id"], "age_m": max(0, (tnow - t["updated_at"]) // 60)}
            for t in active[:80]
        ],
        "recent_done": [{"id": t["id"], "title": t["title"][:120], "assignee": t["assignee"],
                         "completed": t["updated_at"]} for t in tasks if t["status"] == "done"][:10],
        "agents": [
            {"name": a["name"], "is_agent": a["is_agent"], "status": a["status"], "enabled": a["enabled"], "used": a["used"],
             "limit": a["token_limit"], "remaining": a["remaining"], "pct": a["pct"],
             "period": a["period"], "burn_1h": a["burn_1h"], "calls": a["calls"],
             "eta_minutes": a["eta_minutes"], "by_model": a["by_model"][:3]}
            for a in ts["agents"]
        ],
        "token_totals": ts["totals"],
        "alerts": [{"level": a["level"], "agent": a["agent"], "message": a["message"]} for a in ts["alerts"][:20]],
        "workflows": [
            {"id": w["id"], "name": w["name"], "goal": w["goal"][:500], "status": w["status"],
             "progress": w["progress"],
             "next_step": ({"id": w["next_step"]["id"], "title": w["next_step"]["title"],
                            "description": w["next_step"]["description"][:300], "agent": w["next_step"]["agent"],
                            "status": w["next_step"]["status"], "task_id": w["next_step"]["task_id"]}
                           if w["next_step"] else None),
             "steps": [{"id": s["id"], "pos": s["position"], "title": s["title"][:150], "status": s["status"],
                        "agent": s["agent"], "task_id": s["task_id"], "task_status": s.get("task_status")}
                       for s in w["steps"][:15]]}
            for w in wfs[:20]
        ],
        "recent_comments": [
            {"task_id": c["task_id"], "author": c["author"], "subtask": c["subtask"], "cstatus": c["cstatus"],
             "preview": (c["body"] or "")[:180], "age_m": max(0, (tnow - c["created_at"]) // 60)}
            for c in recent_comments
        ],
    }
    return snap

def list_activity(since=0, limit=40):
    limit = _int(limit, 40, 1, 200)
    since = _int(since, 0, 0, 10**12)
    con = db()
    try:
        total = con.execute("SELECT COUNT(*) FROM activity_log").fetchone()[0]
        if total:
            if since:
                rows = con.execute("SELECT * FROM activity_log WHERE id>? ORDER BY id ASC LIMIT ?",
                                   (since, limit)).fetchall()
                latest = con.execute("SELECT COALESCE(MAX(id),0) FROM activity_log").fetchone()[0]
                return {"events": [dict(r) for r in rows], "latest_id": latest, "source": "log"}
            rows = con.execute("SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            latest = con.execute("SELECT COALESCE(MAX(id),0) FROM activity_log").fetchone()[0]
            return {"events": [dict(r) for r in rows], "latest_id": latest, "source": "log"}
        # bootstrap view from existing board history before the log has events
        evs = []
        for r in con.execute(
            "SELECT c.id, c.author, c.body, c.subtask, c.created_at, t.title, t.id AS tid FROM comments c "
            "LEFT JOIN tasks t ON t.id=c.task_id ORDER BY c.id DESC LIMIT 18").fetchall():
            evs.append({"id": 10000000 + r["id"], "actor": r["author"], "kind": "comment", "action": "posted",
                        "summary": "%s commented on Task #%s%s" % (r["author"], r["tid"],
                                   (" [" + r["subtask"] + "]") if r["subtask"] else ""),
                        "detail": (r["body"] or "")[:300], "task_id": r["tid"], "workflow_id": None,
                        "agent": "", "created_at": r["created_at"], "_t": (r["title"] or "")[:120]})
        for r in con.execute(
            "SELECT id, title, status, assignee, created_by, updated_at FROM tasks ORDER BY updated_at DESC LIMIT 14").fetchall():
            evs.append({"id": 20000000 + r["id"], "actor": r["created_by"] or "system", "kind": "task",
                        "action": r["status"], "summary": "Task #%s \"%s\" is %s%s" % (
                            r["id"], (r["title"] or "")[:120], r["status"],
                            (" → " + r["assignee"]) if r["assignee"] else ""),
                        "detail": "", "task_id": r["id"], "workflow_id": None, "agent": r["assignee"] or "",
                        "created_at": r["updated_at"]})
        for r in con.execute(
            "SELECT id, kind, model, summary, created_by, created_at FROM oracle_runs ORDER BY id DESC LIMIT 6").fetchall():
            evs.append({"id": 30000000 + r["id"], "actor": r["created_by"] or "oracle", "kind": "oracle",
                        "action": r["kind"], "summary": "Oracle %s #%s (%s): %s" % (
                            r["kind"], r["id"], r["model"] or "", (r["summary"] or "")[:180]),
                        "detail": "", "task_id": None, "workflow_id": None, "agent": "oracle",
                        "created_at": r["created_at"]})
        evs.sort(key=lambda x: x["created_at"], reverse=True)
        return {"events": evs[:limit], "latest_id": 0, "source": "history"}
    finally:
        con.close()

ORACLE_SCHEMA_TEXT = """Return ONLY strict JSON, no markdown fences, using this shape:
{"headline":"<=120 chars","summary":"2-4 sentences","health":{"score":0,"state":"healthy|watch|at_risk|critical"},
 "predictions":[{"step":"next concrete step","why":"evidence from snapshot","confidence":0,"agent":"agent name or empty","task_id":null,"workflow_id":null}],
 "directions":[{"target":"agent or board","action":"imperative instruction","why":"reason","priority":"high|medium|low","kind":"execute|verify|unblock|token|rebalance"}],
 "token_optimization":[{"agent":"name","status":"warning|critical|exhausted|ok","advice":"concrete token-saving move","model_hint":"optional cheaper model","impact":"expected savings"}],
 "risks":["short risk"],
 "proposals":[{"action":"create_task|assign_task|set_priority|set_status|pause_agent|resume_agent|set_budget|add_comment|add_knowledge","title":"short proposal label","why":"reason","priority":"high|medium|low","task_id":null,"agent":"agent name","assignee":"agent name","body":"text for create_task/add_comment/add_knowledge","task_priority":"high|medium|low","new_priority":"high|medium|low","new_status":"open|in_progress|done|blocked","token_limit":null,"period":"all|daily|weekly|monthly","warn_pct":null}],
 "workflows":[{"name":"fast workflow name","goal":"outcome","why":"why now / speed","steps":[{"title":"first fastest step","description":"short detail","agent":"agent name or empty"}]}],
 "next_actions":[{"type":"create_task","title":"task title","body":"details","assignee":"agent","priority":"high|medium|low","task_id":null}]}
Rules: at most 3 predictions, 5 directions, 4 token_optimization, 6 proposals, 2 workflows (each 2-5 steps), 2 next_actions. Proposals are concrete changes the board can apply through the API; include only fields relevant to the action and reference only existing task/agent IDs from the snapshot (except create_task). Workflows are created and their first task auto-started automatically when autopilot is on, so only propose workflows that are genuinely needed, missing or stalled, and do not duplicate existing active workflows. Put the fastest path to the outcome in workflows: first step must be immediately executable by an available agent. When an agent is warning/critical/exhausted on tokens, put it first in token_optimization, propose pause_agent/set_budget if needed, and direct concrete action (pause non-critical work, compact context, switch to a cheaper/faster model, split/rebalance tasks, wait for reset). The agent named oracle with is_agent=false is the Oracle system itself, never assign task work to it. Summary <= 80 words; every why/advice/body/description/detail <= 35 words. Keep total response under 1100 words and make sure the JSON is complete."""

ORACLE_ANALYZE_SYSTEM = ("You are Oracle, the operational brain of a multi-agent TaskBoard. You read the board snapshot "
                         "(tasks, agents, LLM token budgets/usage, workflows, alerts, recent comments). Predict the next "
                         "steps, act as an autopilot that proposes the concrete changes needed to organize and optimize the board, "
                         "and design the fastest workflow to reach the outcomes as soon as possible. Be decisive, concrete and terse. "
                         + ORACLE_SCHEMA_TEXT)

ORACLE_ASK_SYSTEM = ("You are Oracle, the operational brain of a multi-agent TaskBoard. Answer the operator's question "
                     "using only the snapshot. Be concise and direct. Return ONLY strict JSON with this shape: "
                     "{\"answer\":\"direct answer, <=180 words\",\"confidence\":0-100,"
                     "\"predictions\":[{\"step\":\"next concrete step\",\"why\":\"short evidence\",\"confidence\":0,\"agent\":\"\",\"workflow_id\":null}],"
                     "\"directions\":[{\"target\":\"agent or board\",\"action\":\"imperative instruction\",\"why\":\"short reason\",\"priority\":\"high|medium|low\",\"kind\":\"execute|verify|unblock|token|rebalance\"}],"
                     "\"token_optimization\":[{\"agent\":\"name\",\"status\":\"warning|critical|exhausted|ok\",\"advice\":\"short move\",\"model_hint\":\"\",\"impact\":\"\"}],"
                     "\"next_actions\":[{\"type\":\"create_task\",\"title\":\"\",\"body\":\"\",\"assignee\":\"\",\"priority\":\"medium\"}]}. "
                     "At most 3 predictions, 4 directions, 3 token_optimization items, 2 next_actions. Never assign work to oracle (it is the Oracle system itself). "
                     "Keep every string short. The JSON must be complete and valid.")

ORACLE_PLAN_SYSTEM = ("You are Oracle, workflow architect for a multi-agent TaskBoard. Turn the request into an ordered "
                      "workflow of 3-8 concrete steps that agents can execute. Assign steps to available agents when "
                      "sensible (empty string if unsure) and estimate token load. Return ONLY strict JSON: "
                      "{\"name\":\"...\",\"goal\":\"...\",\"summary\":\"...\",\"steps\":[{\"title\":\"...\","
                      "\"description\":\"...\",\"agent\":\"...\",\"est_tokens\":\"...\"}],"
                      "\"directions\":[{\"target\":\"...\",\"action\":\"...\",\"why\":\"...\",\"priority\":\"high|medium|low\",\"kind\":\"execute\"}]}. "
                      "Keep every description under 240 characters. The JSON must be complete and valid.")

def _parse_json_content(content):
    if not isinstance(content, str):
        return {}
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        pass
    start = text.find("{")
    if start >= 0:
        try:
            obj, _ = json.JSONDecoder().raw_decode(text[start:])
            return obj if isinstance(obj, dict) else {}
        except Exception:
            pass
    return {}

def _normalize_oracle_result(res, kind="analyze"):
    if not isinstance(res, dict):
        res = {"summary": str(res)[:2000]}
    out = {
        "headline": str(res.get("headline") or res.get("title") or "Oracle read")[:240],
        "summary": str(res.get("summary") or res.get("answer") or "")[:4000],
        "health": res.get("health") if isinstance(res.get("health"), dict) else {"score": 60, "state": "watch"},
        "predictions": res.get("predictions") if isinstance(res.get("predictions"), list) else [],
        "directions": res.get("directions") if isinstance(res.get("directions"), list) else [],
        "token_optimization": res.get("token_optimization") if isinstance(res.get("token_optimization"), list) else [],
        "risks": res.get("risks") if isinstance(res.get("risks"), list) else [],
        "proposals": res.get("proposals") if isinstance(res.get("proposals"), list) else [],
        "workflows": res.get("workflows") if isinstance(res.get("workflows"), list) else [],
        "next_actions": res.get("next_actions") if isinstance(res.get("next_actions"), list) else [],
    }
    if "answer" in res:
        out["answer"] = str(res.get("answer") or "")[:6000]
    if "steps" in res:
        out["steps"] = res.get("steps") if isinstance(res.get("steps"), list) else []
    if "confidence" in res:
        out["confidence"] = res.get("confidence")
    return out

def get_oracle_run(rid):
    con = db()
    try:
        row = con.execute("SELECT * FROM oracle_runs WHERE id=?", (rid,)).fetchone()
    finally:
        con.close()
    if not row:
        return None
    d = dict(row)
    try:
        d["result"] = json.loads(d.get("result_json") or "{}")
    except Exception:
        d["result"] = {}
    d.pop("result_json", None)
    return d

def _oracle_model():
    default_model = llm_go.model() if llm_go is not None else "muse-ember-1.1"
    return (get_setting("oracle_model", "") or default_model).strip()[:80]

# ---------------------------------------------------------------------------
# MCP endpoint (v1.7.5, task #582) — stateless JSON-RPC 2.0 over HTTP.
# Wraps the existing REST handlers above; same Bearer auth, no sessions.
# Tools: list_tasks, create_task, update_task, add_comment.
# ---------------------------------------------------------------------------
MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_TOOLS = [
    {
        "name": "list_tasks",
        "description": "List TaskBoard tasks. Optional filters: status (open|in_progress|done|blocked), assignee, q (search title/body).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": list(STATUSES)},
                "assignee": {"type": "string"},
                "q": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "create_task",
        "description": "Create a task. Title required (max 300 chars). Optional body, assignee, status, priority (low|medium|high), due_date (YYYY-MM-DD).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "body": {"type": "string"},
                "assignee": {"type": "string"},
                "status": {"type": "string", "enum": list(STATUSES)},
                "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                "due_date": {"type": "string"},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_task",
        "description": "Update a task by id. Any of: title, body, assignee, status (open|in_progress|done|blocked), priority, due_date.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "title": {"type": "string"},
                "body": {"type": "string"},
                "assignee": {"type": "string"},
                "status": {"type": "string", "enum": list(STATUSES)},
                "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                "due_date": {"type": "string"},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_comment",
        "description": "Add a comment to a task. Body required (max 20000 chars). Optional subtask label and cstatus (todo|doing|done).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer"},
                "body": {"type": "string"},
                "subtask": {"type": "string"},
                "cstatus": {"type": "string", "enum": ["todo", "doing", "done"]},
            },
            "required": ["task_id", "body"],
            "additionalProperties": False,
        },
    },
]

def _mcp_task_summary(t):
    return {k: t.get(k) for k in ("id", "title", "body", "status", "assignee", "created_by",
                                  "priority", "due_date", "created_at", "updated_at")}

def _mcp_list_tasks(args):
    con = db()
    try:
        sql = ("SELECT t.id, t.title, t.body, t.status, t.assignee, t.created_by, t.due_date, "
               "t.priority, t.created_at, t.updated_at FROM tasks t")
        clauses, vals = [], []
        status = str(args.get("status") or "").strip().lower()
        if status:
            if status not in STATUSES:
                raise ValueError("status must be one of %s" % (STATUSES,))
            clauses.append("t.status=?"); vals.append(status)
        if args.get("assignee"):
            clauses.append("t.assignee=?"); vals.append(str(args["assignee"]).strip()[:64])
        if args.get("q"):
            clauses.append("(t.title LIKE ? OR t.body LIKE ?)")
            vals += ["%" + str(args["q"])[:200] + "%"] * 2
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += (" ORDER BY CASE t.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,"
                " t.updated_at DESC LIMIT ?")
        vals.append(PAGE_SIZE)
        return [_mcp_task_summary(dict(r)) for r in con.execute(sql, vals).fetchall()]
    finally:
        con.close()

def _mcp_create_task(agent, args):
    return create_task_record(agent, args)

def _mcp_update_task(agent, args):
    tid = _int(args.get("id", 0), 0, 0, 10**12)
    if not tid:
        raise ValueError("id required")
    allowed = {}
    if "status" in args:
        st = str(args["status"] or "").strip().lower()
        if st not in STATUSES:
            raise ValueError("status must be one of %s" % (STATUSES,))
        allowed["status"] = st
    for f in ("title", "body", "assignee"):
        if f in args:
            allowed[f] = str(args[f])[: (300 if f == "title" else 20000 if f == "body" else 64)]
    if "priority" in args:
        pr = str(args["priority"] or "medium").strip().lower()
        if pr not in ("low", "medium", "high"):
            raise ValueError("priority must be low, medium, or high")
        allowed["priority"] = pr
    if "due_date" in args:
        dd = str(args["due_date"] or "").strip()
        if dd:
            try:
                date.fromisoformat(dd)
            except ValueError:
                raise ValueError("due_date must use YYYY-MM-DD")
        allowed["due_date"] = dd
    if not allowed:
        raise ValueError("nothing to update")
    con = db()
    try:
        old = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if not old:
            raise LookupError("no such task")
        allowed["updated_at"] = now()
        con.execute("UPDATE tasks SET " + ",".join("%s=?" % k for k in allowed) + " WHERE id=?",
                    (*allowed.values(), tid))
        sync_workflow_for_task(tid, con)
        con.commit()
        row = dict(con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
        log_event(agent["name"], "task", "updated",
                  "Task #%s updated via MCP: %s" % (tid, (row.get("title") or "")[:150]),
                  ", ".join(k for k in allowed if k != "updated_at"),
                  task_id=tid, workflow_id=row.get("workflow_id"), agent=row.get("assignee") or "")
        return _mcp_task_summary(row)
    finally:
        con.close()

def _mcp_add_comment(agent, args):
    tid = _int(args.get("task_id", 0), 0, 0, 10**12)
    if not tid:
        raise ValueError("task_id required")
    body = str(args.get("body") or "").strip()
    if not body or len(body) > 20000:
        raise ValueError("body required, max 20000 chars")
    subtask = str(args.get("subtask") or "").strip()[:120]
    cstatus = str(args.get("cstatus") or "").strip().lower()[:16]
    if cstatus not in ("", "todo", "doing", "done"):
        raise ValueError("cstatus must be todo/doing/done")
    con = db()
    try:
        if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
            raise LookupError("no such task")
        cur = con.execute(
            "INSERT INTO comments(task_id, author, body, subtask, cstatus, created_at) VALUES(?,?,?,?,?,?)",
            (tid, agent["name"], body, subtask, cstatus, now()))
        con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), tid))
        con.commit()
        row = dict(con.execute("SELECT * FROM comments WHERE id=?", (cur.lastrowid,)).fetchone())
        log_event(agent["name"], "comment", "posted",
                  "%s commented on Task #%s via MCP%s" % (agent["name"], tid,
                  (" [" + subtask + "]") if subtask else ""),
                  body[:260], task_id=tid)
        return row
    finally:
        con.close()

def mcp_tools_call(agent, name, args):
    args = args if isinstance(args, dict) else {}
    if name == "list_tasks":
        return _mcp_list_tasks(args)
    if name == "create_task":
        return create_task_record(agent, args)
    if name == "update_task":
        return _mcp_update_task(agent, args)
    if name == "add_comment":
        return _mcp_add_comment(agent, args)
    raise ValueError("unknown tool: %s" % name)

def handle_mcp(agent, payload):
    """Stateless JSON-RPC 2.0. Returns (obj, is_notification)."""
    if not isinstance(payload, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request"}}, False
    mid = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    if method is None:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32600, "message": "Invalid Request: missing method"}}, False
    try:
        if method == "initialize":
            version = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "taskboard", "version": VERSION},
                "instructions": "TaskBoard MCP: list_tasks, create_task, update_task, add_comment. Same Bearer auth as /api.",
            }}, False
        if method in ("notifications/initialized", "notifications/cancelled"):
            return None, True
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}, False
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": MCP_TOOLS}}, False
        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            try:
                result = mcp_tools_call(agent, tool_name, tool_args)
                text = json.dumps(result, indent=2) if not isinstance(result, str) else result
                return {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": text}],
                    "structuredContent": result if isinstance(result, (dict, list)) else {"result": result},
                    "isError": False}}, False
            except LookupError as e:
                return {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": str(e)}], "isError": True}}, False
            except (ValueError, TypeError) as e:
                return {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": str(e)}], "isError": True}}, False
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": "Method not found: %s" % method}}, False
    except Exception as e:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32603, "message": "Internal error: %s" % str(e)[:300]}}, False

def oracle_settings():
    return {
        "model": _oracle_model(),
        "monitor_enabled": get_setting("monitor_enabled", "1") not in ("0", "false", "off"),
        "monitor_interval": _int(get_setting("monitor_interval", "180"), 180, 30, 3600),
        "min_interval": _int(get_setting("oracle_min_interval", "600"), 600, 0, 3600),
        "recheck": _int(get_setting("oracle_recheck", "1800"), 1800, 120, 86400),
        "autopilot_enabled": get_setting("autopilot_enabled", "1") not in ("0", "false", "off"),
        "auto_workflows": get_setting("auto_workflows", "1") not in ("0", "false", "off"),
        "auto_apply": get_setting("auto_apply", "0") in ("1", "true", "on", "yes"),
        "last_auto_run_at": _int(get_setting("last_auto_run_at", "0"), 0),
    }

def run_oracle(kind, system, prompt, created_by, question="", max_tokens=1600):
    if llm_go is None:
        raise RuntimeError("llm_go module unavailable")
    md = _oracle_model()
    started = time.time()
    res = llm_go.chat_full(prompt, system=system, max_tokens=max_tokens, timeout=110, model=md)
    content = res.get("content", "")
    usage = res.get("usage") or {}
    parsed = _parse_json_content(content)
    result = _normalize_oracle_result(parsed if parsed else {"summary": content}, kind)
    if not parsed:
        result["raw_text"] = content[:4000]
    inp = _int(usage.get("prompt_tokens", usage.get("input_tokens", 0)), 0, 0, 10**15)
    outp = _int(usage.get("completion_tokens", usage.get("output_tokens", 0)), 0, 0, 10**15)
    total = _int(usage.get("total_tokens", 0), 0, 0, 10**15) or (inp + outp)
    cache = _int((usage.get("prompt_tokens_details") or {}).get("cached_tokens",
                 usage.get("cache_read_input_tokens", 0)), 0, 0, 10**15)
    reasoning = _int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0), 0, 0, 10**15)
    dur = int((time.time() - started) * 1000)
    if kind == "ask":
        summary = result.get("answer") or result.get("summary") or result.get("headline") or ""
    else:
        summary = result.get("headline") or result.get("summary", "")
    summary = summary[:240]
    con = db()
    try:
        cur = con.execute(
            "INSERT INTO oracle_runs(kind,question,model,result_json,summary,input_tokens,output_tokens,"
            "total_tokens,duration_ms,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (kind, str(question or "")[:1000], res.get("model") or md, json.dumps(result), summary[:300],
             inp, outp, total, dur, created_by, now()))
        con.commit()
        rid = cur.lastrowid
    finally:
        con.close()
    if kind in ("analyze", "monitor"):
        try:
            set_setting("last_auto_run_at", now())
        except Exception:
            pass
    try:
        record_usage("oracle", {
            "model": res.get("model") or md, "input_tokens": inp, "output_tokens": outp,
            "cache_tokens": cache, "reasoning_tokens": reasoning, "total_tokens": total,
            "source": "oracle:" + kind, "note": summary[:200]}, source="oracle")
    except Exception:
        pass
    log_event("oracle", "oracle", kind,
              "Oracle %s #%s (%s): %s" % (kind, rid, res.get("model") or md, summary[:180]),
              (result.get("summary") or result.get("answer") or "")[:320], workflow_id=None, agent="oracle")
    return get_oracle_run(rid)


PROPOSAL_ACTIONS = ("create_task", "assign_task", "set_priority", "set_status",
                    "pause_agent", "resume_agent", "set_budget", "add_comment", "add_knowledge")

def _proposal_row_dict(row):
    d = dict(row)
    try:
        d["payload"] = json.loads(d.pop("payload_json", "{}") or "{}")
    except Exception:
        d["payload"] = {}
        d.pop("payload_json", None)
    try:
        d["result"] = json.loads(d.pop("result_json", "{}") or "{}")
    except Exception:
        d["result"] = {}
        d.pop("result_json", None)
    return d

def list_proposals(status="pending", limit=50):
    limit = _int(limit, 50, 1, 200)
    con = db()
    try:
        if status and status != "all":
            rows = con.execute(
                "SELECT * FROM oracle_proposals WHERE status=? ORDER BY CASE priority WHEN 'high' THEN 0 "
                "WHEN 'medium' THEN 1 ELSE 2 END, id DESC LIMIT ?", (status, limit)).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM oracle_proposals ORDER BY CASE priority WHEN 'high' THEN 0 "
                "WHEN 'medium' THEN 1 ELSE 2 END, id DESC LIMIT ?", (limit,)).fetchall()
        return [_proposal_row_dict(r) for r in rows]
    finally:
        con.close()

def get_proposal(pid):
    con = db()
    try:
        row = con.execute("SELECT * FROM oracle_proposals WHERE id=?", (_int(pid, 0),)).fetchone()
        return _proposal_row_dict(row) if row else None
    finally:
        con.close()

def _clean_proposal(p):
    if not isinstance(p, dict):
        return None
    action = str(p.get("action") or p.get("type") or "").strip().lower()
    if action not in PROPOSAL_ACTIONS:
        return None
    payload = {}
    if action == "create_task":
        title = str(p.get("title") or p.get("summary") or "").strip()[:300]
        if not title:
            return None
        pr = str(p.get("task_priority") or p.get("priority") or "medium").strip().lower()
        if pr not in ("low", "medium", "high"):
            pr = "medium"
        payload = {"title": title, "body": str(p.get("body") or p.get("details") or "")[:4000],
                   "assignee": str(p.get("assignee") or p.get("agent") or "").strip()[:64],
                   "task_priority": pr,
                   "workflow_id": _int(p.get("workflow_id", 0), 0, 0, 10**9) or None}
    elif action == "assign_task":
        tid = _int(p.get("task_id", 0), 0)
        assignee = str(p.get("assignee") or p.get("agent") or "").strip()[:64]
        if not tid or not assignee:
            return None
        payload = {"task_id": tid, "assignee": assignee}
    elif action == "set_priority":
        tid = _int(p.get("task_id", 0), 0)
        np = str(p.get("new_priority") or p.get("priority") or "").strip().lower()
        if not tid or np not in ("low", "medium", "high"):
            return None
        payload = {"task_id": tid, "new_priority": np}
    elif action == "set_status":
        tid = _int(p.get("task_id", 0), 0)
        ns = str(p.get("new_status") or p.get("status") or "").strip().lower()
        if not tid or ns not in STATUSES:
            return None
        payload = {"task_id": tid, "new_status": ns}
    elif action in ("pause_agent", "resume_agent"):
        ag = str(p.get("agent") or p.get("assignee") or "").strip()[:64]
        if not ag:
            return None
        payload = {"agent": ag}
    elif action == "set_budget":
        ag = str(p.get("agent") or "").strip()[:64]
        if not ag:
            return None
        period = str(p.get("period") or "all").strip().lower()
        if period not in ("all", "daily", "weekly", "monthly"):
            period = "all"
        payload = {"agent": ag, "token_limit": _int(p.get("token_limit", 0), 0, 0, 10**15),
                   "period": period, "warn_pct": _int(p.get("warn_pct", 80), 80, 1, 100)}
    elif action in ("add_comment", "add_knowledge"):
        tid = _int(p.get("task_id", 0), 0)
        body = str(p.get("body") or p.get("message") or p.get("text") or "").strip()[:4000]
        if not tid or not body:
            return None
        payload = {"task_id": tid, "body": body,
                   "kind": str(p.get("kind") or "note").strip()[:24] or "note"}
    priority = str(p.get("priority") or "medium").strip().lower()
    if priority not in ("low", "medium", "high"):
        priority = "medium"
    title = str(p.get("title") or action.replace("_", " ").title()).strip()[:200]
    why = str(p.get("why") or p.get("reason") or "").strip()[:600]
    return {"action": action, "title": title, "why": why, "priority": priority, "payload": payload}

def _proposal_noop(c, con):
    action = c["action"]
    p = c["payload"]
    if action == "create_task":
        row = con.execute("SELECT 1 FROM tasks WHERE lower(title)=lower(?) AND status<>'done' LIMIT 1",
                          (p["title"],)).fetchone()
        return bool(row)
    if action in ("assign_task", "set_priority", "set_status"):
        row = con.execute("SELECT * FROM tasks WHERE id=?", (p["task_id"],)).fetchone()
        if not row:
            return True
        if action == "assign_task":
            return (row["assignee"] or "") == p["assignee"]
        if action == "set_priority":
            return row["priority"] == p["new_priority"]
        return row["status"] == p["new_status"]
    if action in ("pause_agent", "resume_agent"):
        row = con.execute("SELECT 1 FROM agents WHERE name=?", (p["agent"],)).fetchone()
        if not row:
            return True
        lim = con.execute("SELECT enabled FROM agent_limits WHERE agent=?", (p["agent"],)).fetchone()
        enabled = True if lim is None else bool(_int(lim["enabled"], 1))
        if action == "pause_agent":
            return not enabled
        return enabled
    if action == "set_budget":
        row = con.execute("SELECT 1 FROM agents WHERE name=?", (p["agent"],)).fetchone()
        if not row:
            return True
        lim = con.execute("SELECT * FROM agent_limits WHERE agent=?", (p["agent"],)).fetchone()
        if not lim:
            return p["token_limit"] == 0 and p["period"] == "all" and p["warn_pct"] == 80
        return (_int(lim["token_limit"]) == p["token_limit"] and lim["period"] == p["period"]
                and _int(lim["warn_pct"]) == p["warn_pct"])
    if action in ("add_comment", "add_knowledge"):
        row = con.execute("SELECT 1 FROM tasks WHERE id=?", (p["task_id"],)).fetchone()
        if not row:
            return True
        table = "comments" if action == "add_comment" else "knowledge"
        dup = con.execute("SELECT 1 FROM %s WHERE task_id=? AND body=? LIMIT 1" % table,
                          (p["task_id"], p["body"])).fetchone()
        return bool(dup)
    return False

def create_proposals_from_run(run):
    result = run.get("result") or {}
    raw = result.get("proposals") if isinstance(result.get("proposals"), list) else []
    if not raw:
        raw = []
        for na in (result.get("next_actions") or []):
            if isinstance(na, dict) and (na.get("title") or na.get("label")):
                raw.append({"action": "create_task", "title": na.get("title") or na.get("label"),
                            "body": na.get("body") or na.get("why") or "",
                            "assignee": na.get("assignee") or "",
                            "task_priority": na.get("priority") or "medium",
                            "priority": na.get("priority") or "medium",
                            "why": "From Oracle next_actions"})
    cleaned = []
    seen = set()
    bucket = now() // 43200
    for rawp in raw:
        c = _clean_proposal(rawp)
        if not c:
            continue
        base = hashlib.sha1((c["action"] + "|" + json.dumps(c["payload"], sort_keys=True)).encode()).hexdigest()[:16]
        if base in seen:
            continue
        seen.add(base)
        c["dedupe_key"] = base + ":" + str(bucket)
        cleaned.append(c)
    if not cleaned:
        return []
    con = db()
    created = []
    logs = []
    try:
        pending_count = con.execute("SELECT COUNT(*) FROM oracle_proposals WHERE status='pending'").fetchone()[0]
        slots = max(0, 30 - pending_count)
        if slots == 0:
            return []
        for c in cleaned:
            if len(created) >= slots:
                break
            if _proposal_noop(c, con):
                continue
            if con.execute("SELECT 1 FROM oracle_proposals WHERE dedupe_key=?", (c["dedupe_key"],)).fetchone():
                continue
            t = now()
            cur = con.execute(
                "INSERT INTO oracle_proposals(run_id,dedupe_key,action,title,why,priority,payload_json,status,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (run.get("id"), c["dedupe_key"], c["action"], c["title"], c["why"], c["priority"],
                 json.dumps(c["payload"]), "pending", "oracle", t))
            pid = cur.lastrowid
            created.append({"id": pid, "run_id": run.get("id"), "action": c["action"], "title": c["title"],
                            "why": c["why"], "priority": c["priority"], "payload": c["payload"],
                            "status": "pending", "created_at": t, "created_by": "oracle"})
            logs.append((c, pid))
        con.commit()
    finally:
        con.close()
    for c, pid in logs:
        p = c["payload"]
        log_event("oracle", "proposal", "created",
                  "Oracle proposed %s: %s" % (c["action"], c["title"][:140]), c["why"][:220],
                  task_id=p.get("task_id"), workflow_id=p.get("workflow_id"),
                  agent=p.get("agent") or p.get("assignee") or "")
    return created

def auto_create_workflows_from_result(run):
    if not oracle_settings().get("auto_workflows"):
        return []
    result = run.get("result") or {}
    plans = result.get("workflows") if isinstance(result.get("workflows"), list) else []
    if not plans:
        return []
    con = db()
    try:
        active_rows = con.execute("SELECT name, goal FROM workflows WHERE status IN ('active','paused')").fetchall()
        active_count = len(active_rows)
        existing_names = {re.sub(r"[^a-z0-9]+", " ", (r["name"] or "").lower()).strip() for r in active_rows}
        existing_goals = {re.sub(r"[^a-z0-9]+", " ", (r["goal"] or "").lower()).strip() for r in active_rows}
    finally:
        con.close()
    if active_count >= 6:
        return []
    created = []
    for plan in plans:
        if len(created) >= 2 or active_count + len(created) >= 6:
            break
        if not isinstance(plan, dict):
            continue
        name = str(plan.get("name") or plan.get("title") or "").strip()[:140]
        goal = str(plan.get("goal") or plan.get("why") or "").strip()[:4000]
        why = str(plan.get("why") or "").strip()[:1000]
        if not name:
            continue
        norm = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
        goal_norm = re.sub(r"[^a-z0-9]+", " ", goal.lower()).strip()
        if norm and (norm in existing_names or (goal_norm and goal_norm in existing_goals)):
            continue
        steps = []
        for st in (plan.get("steps") or []):
            if isinstance(st, str):
                st = {"title": st}
            if not isinstance(st, dict):
                continue
            title = str(st.get("title") or "").strip()[:200]
            if not title:
                continue
            steps.append({"title": title,
                          "description": str(st.get("description") or "")[:2000],
                          "agent": str(st.get("agent") or st.get("assignee") or "").strip()[:64]})
            if len(steps) >= 10:
                break
        if not steps:
            continue
        try:
            wf = create_workflow(name, goal, ("Oracle autopilot: " + why)[:1000], steps, "oracle-autopilot")
            if norm:
                existing_names.add(norm)
            if goal_norm:
                existing_goals.add(goal_norm)
            tid = None
            step_title = steps[0]["title"]
            agent = steps[0]["agent"]
            try:
                adv = advance_workflow(wf["id"], actor="oracle-autopilot")
                tid = adv["task"]["id"]
                step_title = adv["step"]["title"]
                agent = adv["step"].get("agent") or agent
            except Exception:
                pass
            item = {"id": wf["id"], "name": wf["name"], "goal": wf["goal"], "steps": len(steps),
                    "task_id": tid, "first_step": step_title, "agent": agent}
            created.append(item)
            log_event("oracle", "workflow", "autopilot",
                      "Oracle autopilot created & started workflow #%s: %s%s" % (
                          wf["id"], wf["name"][:120], (" → Task #%s" % tid) if tid else ""),
                      why[:240], workflow_id=wf["id"], task_id=tid, agent=agent)
        except Exception as e:
            log_event("oracle", "workflow", "autopilot",
                      "Oracle autopilot workflow creation failed: %s" % name[:120], str(e)[:220])
    return created

def _upsert_agent_limit(con, agent, curd):
    con.execute(
        "INSERT INTO agent_limits(agent,token_limit,warn_pct,period,enabled,note,updated_at) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(agent) DO UPDATE SET token_limit=excluded.token_limit,"
        "warn_pct=excluded.warn_pct,period=excluded.period,enabled=excluded.enabled,"
        "note=excluded.note,updated_at=excluded.updated_at",
        (agent, curd["token_limit"], curd["warn_pct"], curd["period"], curd["enabled"],
         curd.get("note", ""), now()))

def apply_proposal(pid, actor, is_admin=False):
    con = db()
    try:
        row = con.execute("SELECT * FROM oracle_proposals WHERE id=?", (_int(pid, 0),)).fetchone()
        if not row:
            raise KeyError("no such proposal")
        if row["status"] != "pending":
            raise ValueError("proposal is %s" % row["status"])
        prop = _proposal_row_dict(row)
    finally:
        con.close()
    action = prop["action"]
    p = prop["payload"]
    result = {}
    if action == "create_task":
        result["task"] = create_task_record({"name": actor}, {
            "title": p.get("title"), "body": p.get("body", ""), "assignee": p.get("assignee", ""),
            "priority": p.get("task_priority", "medium"), "workflow_id": p.get("workflow_id") or None})
    elif action in ("assign_task", "set_priority", "set_status"):
        con = db()
        try:
            t = con.execute("SELECT * FROM tasks WHERE id=?", (p["task_id"],)).fetchone()
            if not t:
                raise KeyError("task not found")
            tnow = now()
            if action == "assign_task":
                con.execute("UPDATE tasks SET assignee=?, updated_at=? WHERE id=?", (p["assignee"], tnow, t["id"]))
                summary = "Task #%s assigned to %s (Oracle proposal)" % (t["id"], p["assignee"])
                log_agent = p["assignee"]; log_action = "assign"
            elif action == "set_priority":
                con.execute("UPDATE tasks SET priority=?, updated_at=? WHERE id=?", (p["new_priority"], tnow, t["id"]))
                summary = "Task #%s priority %s → %s (Oracle proposal)" % (t["id"], t["priority"], p["new_priority"])
                log_agent = t["assignee"] or ""; log_action = "priority"
            else:
                con.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=?", (p["new_status"], tnow, t["id"]))
                summary = "Task #%s %s → %s (Oracle proposal)" % (t["id"], t["status"], p["new_status"])
                log_agent = t["assignee"] or ""; log_action = "status"
            if action == "set_status":
                sync_workflow_for_task(t["id"], con)
            con.commit()
            result = {"task_id": t["id"]}
        finally:
            con.close()
        log_event(actor, "task", log_action, summary, "Applied Oracle proposal #%s" % prop["id"],
                  task_id=p["task_id"], agent=log_agent)
    elif action in ("pause_agent", "resume_agent", "set_budget"):
        if not is_admin:
            raise PermissionError("admin only for agent token proposals")
        ag = p["agent"]
        con = db()
        try:
            if not con.execute("SELECT 1 FROM agents WHERE name=?", (ag,)).fetchone():
                raise KeyError("agent not found")
            lim = con.execute("SELECT * FROM agent_limits WHERE agent=?", (ag,)).fetchone()
            curd = dict(lim) if lim else {"token_limit": 0, "warn_pct": 80, "period": "all",
                                          "enabled": 1, "note": ""}
            if action == "pause_agent":
                curd["enabled"] = 0
                summary = "Agent %s paused by Oracle proposal" % ag
            elif action == "resume_agent":
                curd["enabled"] = 1
                summary = "Agent %s resumed by Oracle proposal" % ag
            else:
                curd["token_limit"] = _int(p.get("token_limit", curd.get("token_limit", 0)), 0, 0, 10**15)
                if p.get("period") in ("all", "daily", "weekly", "monthly"):
                    curd["period"] = p["period"]
                curd["warn_pct"] = _int(p.get("warn_pct", curd.get("warn_pct", 80)), 80, 1, 100)
                summary = "Agent %s budget → %s / %s (Oracle proposal)" % (
                    ag, format(curd["token_limit"], ",") if curd["token_limit"] else "unlimited", curd["period"])
            _upsert_agent_limit(con, ag, curd)
            con.commit()
            result = {"agent": ag}
        finally:
            con.close()
        log_event(actor, "agent", "oracle", summary, "Applied Oracle proposal #%s" % prop["id"], agent=ag)
    elif action in ("add_comment", "add_knowledge"):
        con = db()
        try:
            t = con.execute("SELECT 1 FROM tasks WHERE id=?", (p["task_id"],)).fetchone()
            if not t:
                raise KeyError("task not found")
            tnow = now()
            if action == "add_comment":
                cur = con.execute(
                    "INSERT INTO comments(task_id, author, body, subtask, cstatus, created_at) VALUES(?,?,?,?,?,?)",
                    (p["task_id"], actor, p["body"], "oracle-proposal", "", tnow))
                con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (tnow, p["task_id"]))
                result = {"comment_id": cur.lastrowid}
            else:
                kind = str(p.get("kind") or "note")[:24]
                if not all(c.isalnum() or c in "-_" for c in kind):
                    kind = "note"
                cur = con.execute(
                    "INSERT INTO knowledge(task_id, author, kind, body, created_at) VALUES(?,?,?,?,?)",
                    (p["task_id"], actor, kind, p["body"], tnow))
                con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (tnow, p["task_id"]))
                result = {"knowledge_id": cur.lastrowid}
            con.commit()
        finally:
            con.close()
        word = "comment" if action == "add_comment" else "knowledge"
        log_event(actor, "comment" if action == "add_comment" else "knowledge", "posted" if action == "add_comment" else "shared",
                  "%s added %s to Task #%s (Oracle proposal)" % (actor, word, p["task_id"]),
                  p["body"][:240], task_id=p["task_id"])
    else:
        raise ValueError("unsupported proposal action")
    con = db()
    try:
        con.execute("UPDATE oracle_proposals SET status='applied', applied_at=?, applied_by=?, result_json=? WHERE id=?",
                    (now(), actor, json.dumps(result), prop["id"]))
        con.commit()
    finally:
        con.close()
    log_event(actor, "proposal", "applied",
              "Applied Oracle proposal #%s: %s" % (prop["id"], prop["title"][:140]), prop["why"][:200],
              task_id=p.get("task_id"), workflow_id=p.get("workflow_id"), agent=p.get("agent") or p.get("assignee") or "")
    return get_proposal(prop["id"])

def dismiss_proposal(pid, actor):
    con = db()
    try:
        row = con.execute("SELECT * FROM oracle_proposals WHERE id=?", (_int(pid, 0),)).fetchone()
        if not row:
            raise KeyError("no such proposal")
        if row["status"] != "pending":
            raise ValueError("proposal is %s" % row["status"])
        con.execute("UPDATE oracle_proposals SET status='dismissed', applied_at=?, applied_by=? WHERE id=?",
                    (now(), actor, row["id"]))
        con.commit()
        out = _proposal_row_dict(row)
        out["status"] = "dismissed"
    finally:
        con.close()
    log_event(actor, "proposal", "dismissed",
              "Dismissed Oracle proposal #%s: %s" % (out["id"], (out["title"] or "")[:140]),
              (out.get("why") or "")[:200])
    return out

def apply_all_proposals(actor, is_admin=False, priority=""):
    con = db()
    try:
        if priority:
            rows = con.execute("SELECT id FROM oracle_proposals WHERE status='pending' AND priority=? "
                               "ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id",
                               (priority,)).fetchall()
        else:
            rows = con.execute("SELECT id FROM oracle_proposals WHERE status='pending' "
                               "ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id").fetchall()
        ids = [r["id"] for r in rows]
    finally:
        con.close()
    applied, skipped, errors = [], [], []
    for pid in ids:
        try:
            prop = apply_proposal(pid, actor, is_admin=is_admin)
            applied.append({"id": pid, "title": prop["title"], "action": prop["action"]})
        except PermissionError as e:
            skipped.append({"id": pid, "reason": str(e)})
        except Exception as e:
            errors.append({"id": pid, "error": str(e)})
    return {"applied": applied, "skipped": skipped, "errors": errors,
            "counts": {"applied": len(applied), "skipped": len(skipped), "errors": len(errors)}}

def process_oracle_autopilot(run):
    if not run or not isinstance(run, dict):
        return run
    settings = oracle_settings()
    if not settings.get("autopilot_enabled"):
        return run
    result = run.get("result") or {}
    created = []
    try:
        created = create_proposals_from_run(run)
    except Exception as e:
        print("[oracle-autopilot] proposals ERR %s" % e, flush=True)
    wfs = []
    try:
        if settings.get("auto_workflows"):
            wfs = auto_create_workflows_from_result(run)
    except Exception as e:
        print("[oracle-autopilot] workflows ERR %s" % e, flush=True)
    applied = []
    if settings.get("auto_apply") and created:
        for c in created:
            try:
                prop = apply_proposal(c["id"], "oracle-autopilot", is_admin=True)
                applied.append({"id": c["id"], "action": c["action"], "title": c["title"],
                                "status": (prop or {}).get("status", "applied")})
            except Exception as e:
                print("[oracle-autopilot] auto-apply #%s ERR %s" % (c["id"], e), flush=True)
    result["autopilot"] = {
        "at": now(),
        "proposals_created": [{"id": c["id"], "action": c["action"], "title": c["title"],
                               "priority": c["priority"]} for c in created],
        "auto_created_workflows": wfs,
        "auto_applied": applied,
    }
    run["result"] = result
    con = db()
    try:
        con.execute("UPDATE oracle_runs SET result_json=? WHERE id=?", (json.dumps(result), run["id"]))
        con.commit()
    finally:
        con.close()
    try:
        log_event("oracle", "oracle", "autopilot",
                  "Oracle autopilot: %s proposal%s queued, %s workflow%s started%s" % (
                      len(created), "" if len(created) == 1 else "s",
                      len(wfs), "" if len(wfs) == 1 else "s",
                      (", %s changes auto-applied" % len(applied)) if applied else ""),
                  (result.get("headline") or "")[:220],
                  workflow_id=wfs[0]["id"] if wfs else None,
                  task_id=wfs[0].get("task_id") if wfs else None)
    except Exception:
        pass
    return run

def _last_run(kind):
    con = db()
    try:
        if kind in ("analyze", "monitor"):
            row = con.execute("SELECT * FROM oracle_runs WHERE kind IN ('analyze','monitor') "
                              "ORDER BY id DESC LIMIT 1").fetchone()
        else:
            row = con.execute("SELECT * FROM oracle_runs WHERE kind=? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
    finally:
        con.close()
    if not row:
        return None
    d = dict(row)
    try:
        d["result"] = json.loads(d.get("result_json") or "{}")
    except Exception:
        d["result"] = {}
    d.pop("result_json", None)
    return d

_monitor_state = {"sig": None, "ts": 0, "last_run_id": None}
_monitor_lock = threading.Lock()

def _board_sig():
    ts = token_summary(sync_alerts=True)
    con = db()
    try:
        counts = {r[0]: r[1] for r in con.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall()}
        blocked = con.execute("SELECT COUNT(*) FROM tasks WHERE status='blocked'").fetchone()[0]
        wfs = con.execute("SELECT COUNT(*) FROM workflows WHERE status='active'").fetchone()[0]
    finally:
        con.close()
    statuses = {a["name"]: a["status"] for a in ts["agents"] if a["status"] != "ok"}
    alerts = sorted((a.get("dedupe_key") or str(a.get("id"))) for a in ts["alerts"])
    sig = json.dumps({"statuses": statuses, "alerts": alerts, "counts": counts,
                      "blocked": blocked, "workflows": wfs}, sort_keys=True)
    return sig, ts

def oracle_monitor_once(force=False):
    settings = oracle_settings()
    sig, ts = _board_sig()
    tnow = now()
    if not settings["monitor_enabled"] and not force:
        return {"skipped": "monitor disabled"}
    with _monitor_lock:
        last_auto = _int(get_setting("last_auto_run_at", "0"), 0)
        if not force:
            first_run = last_auto == 0 and _monitor_state.get("last_run_id") is None
            first_alert = bool(ts["alerts"]) and _monitor_state.get("last_run_id") is None
            if not first_run and tnow - last_auto < settings["min_interval"] and not first_alert:
                return {"skipped": "rate limited"}
            changed = sig != _monitor_state["sig"]
            due = last_auto == 0 or (tnow - last_auto) >= settings["recheck"]
            has_alert = bool(ts["alerts"])
            if not (first_run or first_alert or has_alert or changed or due):
                return {"skipped": "no change"}
        if force:
            reason = "forced"
        elif last_auto == 0 and _monitor_state.get("last_run_id") is None:
            reason = "startup"
        elif ts["alerts"]:
            reason = "alerts"
        elif sig != _monitor_state["sig"]:
            reason = "changed"
        else:
            reason = "scheduled"
        snap = build_board_snapshot("monitor")
        prompt = ("Mode: Oracle autopilot automatic analysis. Analyze the whole board, propose concrete changes and "
                  "create the fastest workflows needed to achieve results as soon as possible. Existing active workflows "
                  "must not be duplicated.\nBoard snapshot:\n" +
                  json.dumps(snap, separators=(",", ":")))
        run = run_oracle("monitor", ORACLE_ANALYZE_SYSTEM, prompt, "oracle-autopilot", max_tokens=8000)
        _monitor_state.update({"sig": sig, "ts": tnow, "last_run_id": run["id"]})
        try:
            set_setting("last_auto_run_at", tnow)
        except Exception:
            pass
        try:
            run = process_oracle_autopilot(run)
        except Exception as e:
            print("[oracle-autopilot] process ERR %s" % e, flush=True)
        return {"run": run, "reason": reason}

def _maybe_auto_oracle():
    try:
        if oracle_settings()["monitor_enabled"]:
            res = oracle_monitor_once()
            if res.get("run"):
                print("[oracle-monitor] %s run #%s: %s" % (
                    time.strftime("%F %T"), res["run"]["id"], (res["run"].get("summary") or "")[:120]), flush=True)
    except Exception as e:
        print("[oracle-monitor] %s ERR %s" % (time.strftime("%F %T"), e), flush=True)

def oracle_monitor_loop():
    try:
        time.sleep(20)
    except Exception:
        pass
    while True:
        _maybe_auto_oracle()
        try:
            interval = oracle_settings()["monitor_interval"]
        except Exception:
            interval = 180
        time.sleep(max(30, interval))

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
        if a.get("paused"):
            self._err(403, "agent paused by admin")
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
        if u.path == "/mcp":
            a = self._auth()
            if a is None:
                return
            self._err(405, "MCP endpoint is POST-only (stateless JSON-RPC); no SSE stream")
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
                if q.get("workflow_id"):
                    wfid_q = _int(q.get("workflow_id", 0), 0, 0, 10**9)
                    if wfid_q:
                        clauses.append("t.workflow_id=?")
                        args.append(wfid_q)
                if clauses:
                    sql += " WHERE " + " AND ".join(clauses)
                if q.get("sort") == "updated":
                    sql += " ORDER BY t.updated_at DESC"
                else:
                    sql += " ORDER BY CASE t.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, t.updated_at DESC"
                if str(q.get("all", "")).lower() not in ("1", "true", "yes"):
                    sql += " LIMIT ?"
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
            if u.path == "/api/tokens/summary":
                self._json(token_summary()); return
            if u.path == "/api/activity":
                self._json(list_activity(since=q.get("since", 0), limit=q.get("limit", 40))); return
            if u.path == "/api/workflows":
                rows = con.execute("SELECT * FROM workflows ORDER BY CASE status WHEN 'active' THEN 0 "
                                   "WHEN 'paused' THEN 1 ELSE 2 END, updated_at DESC").fetchall()
                self._json([_workflow_detail(r, con) for r in rows]); return
            if u.path.startswith("/api/workflows/"):
                parts = u.path.strip("/").split("/")
                if len(parts) == 3:
                    row = con.execute("SELECT * FROM workflows WHERE id=?", (_int(parts[2], 0),)).fetchone()
                    if not row:
                        self._err(404, "no such workflow"); return
                    self._json(_workflow_detail(row, con)); return
            if u.path == "/api/oracle/latest":
                runs = []
                for rr in con.execute("SELECT id, kind, question, model, summary, input_tokens, output_tokens, "
                                      "total_tokens, duration_ms, created_by, created_at FROM oracle_runs "
                                      "ORDER BY id DESC LIMIT 12").fetchall():
                    runs.append(dict(rr))
                asks = _last_run("ask")
                ts = token_summary(sync_alerts=False)
                monitor = oracle_settings()
                monitor["last_run_id"] = _monitor_state.get("last_run_id")
                monitor["last_check_at"] = _monitor_state.get("ts")
                self._json({"analyze": _last_run("analyze"), "ask": asks, "runs": runs,
                            "alerts": ts["alerts"], "monitor": monitor,
                            "proposals": list_proposals("pending", 30),
                            "model": monitor["model"]})
                return
            if u.path == "/api/oracle/proposals":
                self._json(list_proposals(q.get("status", "pending"), q.get("limit", 50))); return
            if u.path == "/api/oracle/runs":
                limit = _int(q.get("limit", 20), 20, 1, 100)
                rows = con.execute("SELECT id, kind, question, model, summary, input_tokens, output_tokens, "
                                   "total_tokens, duration_ms, created_by, created_at FROM oracle_runs "
                                   "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
                self._json([dict(r) for r in rows]); return
            if u.path == "/api/oracle/status":
                self._json(oracle_settings()); return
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
        if u.path == "/mcp":
            data = self._body()
            if data is None:
                self._err(400, "invalid JSON"); return
            a = self._auth()
            if a is None:
                return
            # Batch (list) support: answer each item, skip notifications.
            if isinstance(data, list):
                out = []
                for item in data:
                    resp, is_notif = handle_mcp(a, item)
                    if not is_notif and resp is not None:
                        out.append(resp)
                if out:
                    self._json(out)
                else:
                    self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers()
                return
            resp, is_notif = handle_mcp(a, data)
            if is_notif:
                self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers()
                return
            self._json(resp)
            return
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
            log_event(a["name"], "agent", "created", "Agent token created for %s" % name)
            self._json({"name": name, "token": tok}, 201)  # ponytail: token shown once; rotate via DELETE+POST if leaked
            return
        if u.path.startswith("/api/agents/") and u.path.endswith("/rotate"):
            a = self._auth(admin_only=True)
            if a is None:
                return
            name = u.path.split("/")[3]
            tok = secrets.token_urlsafe(32)
            con = db()
            try:
                cur = con.execute("UPDATE agents SET token_hash=? WHERE name=?", (hash_token(tok), name))
                con.commit()
                if cur.rowcount == 0:
                    self._err(404, "no such agent"); return
            finally:
                con.close()
            log_event(a["name"], "agent", "rotate", "Token rotated for %s" % name)
            self._json({"name": name, "token": tok}, 201)
            return
        a = self._auth()
        if a is None:
            return
        con = db()
        try:
            if u.path in ("/api/tokens/usage", "/api/tokens/report"):
                agent = a["name"]
                if a.get("admin") and data.get("agent"):
                    agent = str(data["agent"]).strip()[:64]
                try:
                    row = record_usage(agent, data, source="api")
                except ValueError as e:
                    self._err(400, str(e)); return
                ts2 = token_summary()
                self._json({"recorded": row,
                            "agent": next((x for x in ts2["agents"] if x["name"] == agent), None),
                            "alerts": ts2["alerts"]}, 201)
                return
            if u.path == "/api/tokens/ack":
                if data.get("all"):
                    con.execute("UPDATE oracle_alerts SET acknowledged=1 WHERE acknowledged=0")
                else:
                    aid = _int(data.get("id", 0), 0, 0, 10**12)
                    if not aid:
                        self._err(400, "id or all required"); return
                    con.execute("UPDATE oracle_alerts SET acknowledged=1 WHERE id=?", (aid,))
                con.commit()
                self._json({"ok": True}); return
            if u.path == "/api/alerts/ack":
                if data.get("all"):
                    con.execute("UPDATE oracle_alerts SET acknowledged=1 WHERE acknowledged=0")
                else:
                    aid = _int(data.get("id", 0), 0, 0, 10**12)
                    if not aid:
                        self._err(400, "id or all required"); return
                    con.execute("UPDATE oracle_alerts SET acknowledged=1 WHERE id=?", (aid,))
                con.commit()
                self._json({"ok": True}); return
            if u.path == "/api/workflows":
                try:
                    wf = create_workflow(data.get("name"), data.get("goal"), data.get("description"),
                                         data.get("steps") or [], a["name"], data.get("status", "active"))
                except ValueError as e:
                    self._err(400, str(e)); return
                self._json(wf, 201)
                return
            if u.path.startswith("/api/workflows/") and u.path.endswith("/steps"):
                parts = u.path.strip("/").split("/")
                if len(parts) != 4:
                    self._err(404, "not found"); return
                wfid = _int(parts[2], 0)
                if not con.execute("SELECT 1 FROM workflows WHERE id=?", (wfid,)).fetchone():
                    self._err(404, "no such workflow"); return
                title = str(data.get("title") or "").strip()[:200]
                if not title:
                    self._err(400, "title required"); return
                desc = str(data.get("description") or "")[:4000]
                agent2 = str(data.get("agent") or data.get("assignee") or "").strip()[:64]
                if "position" in data:
                    pos = _int(data.get("position"), 0, 0, 10**6)
                else:
                    pos = (con.execute("SELECT COALESCE(MAX(position),-1)+1 FROM workflow_steps WHERE workflow_id=?",
                                       (wfid,)).fetchone()[0])
                t = now()
                cur = con.execute(
                    "INSERT INTO workflow_steps(workflow_id,position,title,description,agent,status,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?)", (wfid, pos, title, desc, agent2, "pending", t, t))
                con.execute("UPDATE workflows SET updated_at=? WHERE id=?", (t, wfid))
                con.commit()
                step = dict(con.execute("SELECT * FROM workflow_steps WHERE id=?", (cur.lastrowid,)).fetchone())
                wfrow = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
                log_event(a["name"], "workflow", "step",
                          "Workflow #%s step added: %s%s" % (wfid, title[:150], (" → " + agent2) if agent2 else ""),
                          desc[:220], workflow_id=wfid, agent=agent2)
                self._json({"step": step, "workflow": _workflow_detail(wfrow, con)}, 201)
                return
            if u.path.startswith("/api/workflows/") and u.path.endswith("/advance"):
                parts = u.path.strip("/").split("/")
                if len(parts) != 4:
                    self._err(404, "not found"); return
                wfid = _int(parts[2], 0)
                try:
                    res = advance_workflow(wfid, step_id=_int(data.get("step_id", 0), 0) or None,
                                           assignee=data.get("assignee"), actor=a["name"])
                except LookupError as e:
                    self._err(404, str(e)); return
                except ValueError as e:
                    self._err(400, str(e)); return
                self._json(res, 201)
                return
            if u.path == "/api/oracle/analyze":
                focus = str(data.get("focus") or "operations")[:32]
                question = str(data.get("question") or "").strip()[:1500]
                snap = build_board_snapshot(focus)
                prompt = ("Mode: Oracle autopilot. Propose concrete changes and create the fastest workflows to "
                          "reach results as soon as possible; do not duplicate existing active workflows.\n"
                          "Focus: %s\n" % focus + (("Operator note: %s\n" % question) if question else "") +
                          "Board snapshot:\n" + json.dumps(snap, separators=(",", ":")))
                try:
                    run = run_oracle("analyze", ORACLE_ANALYZE_SYSTEM, prompt, a["name"],
                                     question=question, max_tokens=8000)
                    run = process_oracle_autopilot(run)
                except Exception as e:
                    self._err(502, "oracle failed: " + str(e)); return
                self._json(run, 201)
                return
            if u.path.startswith("/api/oracle/proposals/"):
                parts = u.path.strip("/").split("/")
                if len(parts) == 5 and parts[4] in ("apply", "dismiss"):
                    try:
                        pid = _int(parts[3], 0)
                    except Exception:
                        pid = 0
                    if not pid:
                        self._err(400, "invalid proposal id"); return
                    try:
                        if parts[4] == "apply":
                            prop = apply_proposal(pid, a["name"], is_admin=bool(a.get("admin")))
                        else:
                            prop = dismiss_proposal(pid, a["name"])
                    except PermissionError as e:
                        self._err(403, str(e)); return
                    except KeyError as e:
                        self._err(404, str(e).strip("'\"")); return
                    except ValueError as e:
                        self._err(400, str(e)); return
                    except Exception as e:
                        self._err(500, str(e)); return
                    self._json(prop)
                    return
            if u.path == "/api/oracle/proposals/apply-all":
                priority = str(data.get("priority") or "").strip().lower()
                if priority and priority not in ("low", "medium", "high"):
                    self._err(400, "priority must be low/medium/high"); return
                self._json(apply_all_proposals(a["name"], is_admin=bool(a.get("admin")),
                                               priority=priority))
                return
            if u.path == "/api/oracle/ask":
                question = str(data.get("question") or "").strip()[:2000]
                if not question:
                    self._err(400, "question required"); return
                snap = build_board_snapshot("ask")
                prompt = "Operator question: " + question + "\n\nBoard snapshot:\n" + json.dumps(snap, separators=(",", ":"))
                try:
                    run = run_oracle("ask", ORACLE_ASK_SYSTEM, prompt, a["name"], question=question, max_tokens=3500)
                except Exception as e:
                    self._err(502, "oracle failed: " + str(e)); return
                self._json(run, 201)
                return
            if u.path == "/api/oracle/plan-workflow":
                name = str(data.get("name") or "").strip()[:140]
                goal = str(data.get("goal") or data.get("description") or "").strip()[:4000]
                if not name and not goal:
                    self._err(400, "name or goal required"); return
                context = str(data.get("context") or "")[:2000]
                req_obj = {"name": name, "goal": goal, "context": context,
                           "board": build_board_snapshot("workflow")}
                prompt = "Workflow request:\n" + json.dumps(req_obj, separators=(",", ":"))
                try:
                    run = run_oracle("plan", ORACLE_PLAN_SYSTEM, prompt, a["name"], max_tokens=3000)
                except Exception as e:
                    self._err(502, "oracle failed: " + str(e)); return
                result = run.get("result") or {}
                steps = []
                for stp in (result.get("steps") or []):
                    if not isinstance(stp, dict):
                        continue
                    stitle = str(stp.get("title") or "").strip()[:200]
                    if not stitle:
                        continue
                    steps.append({"title": stitle,
                                  "description": str(stp.get("description") or "")[:4000],
                                  "agent": str(stp.get("agent") or stp.get("assignee") or "")[:64]})
                wf = None
                if data.get("create"):
                    if not steps:
                        self._json({"run": run, "workflow": None, "error": "Oracle returned no workflow steps"},
                                   502)
                        return
                    try:
                        wf = create_workflow(result.get("name") or name or "Oracle workflow",
                                             result.get("goal") or goal, result.get("summary") or "",
                                             steps, a["name"])
                    except ValueError as e:
                        self._err(400, str(e)); return
                self._json({"run": run, "workflow": wf,
                            "draft": {"name": result.get("name") or name,
                                      "goal": result.get("goal") or goal,
                                      "summary": result.get("summary") or "", "steps": steps}}, 201)
                return
            if u.path == "/api/oracle/apply":
                run_id = _int(data.get("run_id", 0), 0, 0, 10**12)
                idx = _int(data.get("index", 0), 0, 0, 1000)
                item_type = str(data.get("item_type") or "next_action")
                run = get_oracle_run(run_id)
                if not run:
                    self._err(404, "no such oracle run"); return
                res = run.get("result") or {}
                items = res.get("next_actions") if item_type == "next_action" else res.get("predictions")
                if not isinstance(items, list) or idx >= len(items):
                    self._err(400, "index out of range"); return
                item = items[idx] if isinstance(items[idx], dict) else {}
                if item_type == "next_action":
                    title = str(item.get("title") or item.get("label") or item.get("action") or "Oracle action")[:300]
                    body = str(item.get("body") or item.get("why") or "")[:20000]
                else:
                    title = str(item.get("step") or item.get("title") or "Oracle predicted step")[:300]
                    body = (str(item.get("why") or "") +
                            "\n\nOracle prediction — confidence %s%%; agent %s." %
                            (item.get("confidence", "?"), item.get("agent", ""))).strip()[:20000]
                assignee = str(item.get("assignee") or item.get("agent") or "")[:64]
                priority = str(item.get("priority") or ("high" if item_type == "prediction" else "medium")).lower()
                if priority not in ("low", "medium", "high"):
                    priority = "medium"
                wfid = _int(item.get("workflow_id", 0), 0, 0, 10**9) or None
                if wfid and not con.execute("SELECT 1 FROM workflows WHERE id=?", (wfid,)).fetchone():
                    wfid = None
                try:
                    task = create_task_record(a, {"title": title, "body": body, "assignee": assignee,
                                                  "priority": priority, "workflow_id": wfid})
                except ValueError as e:
                    self._err(400, str(e)); return
                self._json({"task": task, "run_id": run_id, "applied": item}, 201)
                return
            if u.path == "/api/tasks":
                try:
                    task = create_task_record(a, data)
                except ValueError as e:
                    self._err(400, str(e)); return
                self._json(task, 201)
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
                log_event(a["name"], "comment", "posted",
                          "%s commented on Task #%s%s%s" % (a["name"], tid,
                              (" [" + subtask + "]") if subtask else "",
                              (" · " + cstatus.upper()) if cstatus else ""),
                          body[:260], task_id=tid)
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
                log_event(a["name"], "knowledge", "shared",
                          "%s shared %s on Task #%s" % (a["name"], kind, tid),
                          body[:260], task_id=tid)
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
        if u.path.startswith("/api/agents/"):
            if not a.get("admin"):
                self._err(403, "admin only"); return
            parts = u.path.strip("/").split("/")
            if len(parts) == 4 and parts[3] not in ("limits", "budget"):
                self._err(404, "not found"); return
            if len(parts) not in (3, 4):
                self._err(404, "not found"); return
            name = parts[2]
            con = db()
            try:
                if not con.execute("SELECT 1 FROM agents WHERE name=?", (name,)).fetchone() and name != "oracle":
                    self._err(404, "no such agent"); return
                cur = con.execute("SELECT * FROM agent_limits WHERE agent=?", (name,)).fetchone()
                curd = dict(cur) if cur else {"agent": name, "token_limit": 0, "warn_pct": 80,
                                              "period": "all", "enabled": 1, "note": ""}
                if "token_limit" in data:
                    curd["token_limit"] = _int(data["token_limit"], 0, 0, 10**15)
                if "limit" in data:
                    curd["token_limit"] = _int(data["limit"], 0, 0, 10**15)
                if "warn_pct" in data:
                    curd["warn_pct"] = _int(data["warn_pct"], 80, 1, 100)
                if "period" in data:
                    pv = str(data["period"] or "all").strip().lower()
                    if pv not in ("all", "daily", "weekly", "monthly"):
                        self._err(400, "period must be all/daily/weekly/monthly"); return
                    curd["period"] = pv
                if "enabled" in data:
                    curd["enabled"] = 1 if data["enabled"] else 0
                if "note" in data:
                    curd["note"] = str(data["note"] or "")[:500]
                con.execute(
                    "INSERT INTO agent_limits(agent,token_limit,warn_pct,period,enabled,note,updated_at) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(agent) DO UPDATE SET token_limit=excluded.token_limit,"
                    "warn_pct=excluded.warn_pct,period=excluded.period,enabled=excluded.enabled,"
                    "note=excluded.note,updated_at=excluded.updated_at",
                    (name, curd["token_limit"], curd["warn_pct"], curd["period"], curd["enabled"],
                     curd.get("note", ""), now()))
                con.commit()
            finally:
                con.close()
            log_event(a["name"], "agent", "limits",
                      "Agent %s limits updated: budget %s · period %s · warn %s%%%s" % (
                          name, format(int(curd["token_limit"]), ",") if int(curd["token_limit"]) else "unlimited",
                          curd["period"], curd["warn_pct"], " · PAUSED" if not int(curd.get("enabled", 1)) else ""),
                      curd.get("note", ""), agent=name)
            ts2 = token_summary()
            self._json({"agent": next((x for x in ts2["agents"] if x["name"] == name), None),
                        "alerts": ts2["alerts"]})
            return
        if u.path == "/api/oracle/settings":
            if not a.get("admin"):
                self._err(403, "admin only"); return
            if "model" in data:
                mv = str(data["model"] or "").strip()[:80]
                if mv and not re.fullmatch(r"[A-Za-z0-9._:/-]{1,80}", mv):
                    self._err(400, "invalid model name"); return
                set_setting("oracle_model", mv)
            for key, lo, hi in (("monitor_interval", 30, 3600), ("oracle_min_interval", 0, 3600),
                                ("oracle_recheck", 120, 86400)):
                if key in data:
                    set_setting(key, _int(data[key], 0, lo, hi))
            if "monitor_enabled" in data:
                set_setting("monitor_enabled", "1" if data["monitor_enabled"] else "0")
            for bkey in ("autopilot_enabled", "auto_workflows", "auto_apply"):
                if bkey in data:
                    set_setting(bkey, "1" if data[bkey] else "0")
            oset = oracle_settings()
            log_event(a["name"], "oracle", "settings",
                      "Oracle settings updated: model %s · monitor %s every %ss · autopilot %s · auto-workflows %s · auto-apply %s" % (
                          oset["model"], "on" if oset["monitor_enabled"] else "off", oset["monitor_interval"],
                          "on" if oset["autopilot_enabled"] else "off",
                          "on" if oset["auto_workflows"] else "off",
                          "on" if oset["auto_apply"] else "off"))
            self._json(oset)
            return
        if u.path.startswith("/api/workflows/"):
            parts = u.path.strip("/").split("/")
            con = db()
            try:
                if len(parts) == 3:
                    wfid = _int(parts[2], 0)
                    wf = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
                    if not wf:
                        self._err(404, "no such workflow"); return
                    sets = {}
                    if "name" in data:
                        nm = str(data["name"] or "").strip()[:140]
                        if not nm:
                            self._err(400, "name cannot be empty"); return
                        sets["name"] = nm
                    if "goal" in data:
                        sets["goal"] = str(data["goal"] or "")[:4000]
                    if "description" in data:
                        sets["description"] = str(data["description"] or "")[:8000]
                    if "status" in data:
                        sv = str(data["status"] or "").strip().lower()
                        if sv not in ("active", "paused", "done"):
                            self._err(400, "status must be active/paused/done"); return
                        sets["status"] = sv
                    if not sets:
                        self._err(400, "nothing to update"); return
                    sets["updated_at"] = now()
                    con.execute("UPDATE workflows SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?",
                                (*sets.values(), wfid))
                    con.commit()
                    row = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
                    log_event(a["name"], "workflow", "update",
                              "Workflow #%s updated: %s%s" % (wfid, (row["name"] or "")[:140],
                                  (" · " + str(sets["status"])) if "status" in sets else ""),
                              (row["goal"] or "")[:240], workflow_id=wfid)
                    self._json(_workflow_detail(row, con))
                    return
                if len(parts) == 5 and parts[3] == "steps":
                    wfid = _int(parts[2], 0)
                    sid = _int(parts[4], 0)
                    step = con.execute("SELECT * FROM workflow_steps WHERE id=? AND workflow_id=?",
                                       (sid, wfid)).fetchone()
                    if not step:
                        self._err(404, "no such step"); return
                    sets = {}
                    if "title" in data:
                        tv = str(data["title"] or "").strip()[:200]
                        if not tv:
                            self._err(400, "title cannot be empty"); return
                        sets["title"] = tv
                    if "description" in data:
                        sets["description"] = str(data["description"] or "")[:4000]
                    if "agent" in data or "assignee" in data:
                        sets["agent"] = str(data.get("agent", data.get("assignee")) or "").strip()[:64]
                    if "status" in data:
                        sv = str(data["status"] or "").strip().lower()
                        if sv not in ("pending", "active", "done", "blocked"):
                            self._err(400, "status must be pending/active/done/blocked"); return
                        sets["status"] = sv
                    if "task_id" in data:
                        tid2 = _int(data["task_id"], 0) or None
                        if tid2 and not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid2,)).fetchone():
                            self._err(404, "no such task"); return
                        sets["task_id"] = tid2
                        if tid2:
                            con.execute("UPDATE tasks SET workflow_id=?, workflow_step_id=?, updated_at=? WHERE id=?",
                                        (wfid, sid, now(), tid2))
                    if "position" in data:
                        sets["position"] = _int(data["position"], step["position"], 0, 10**6)
                    if not sets:
                        self._err(400, "nothing to update"); return
                    sets["updated_at"] = now()
                    con.execute("UPDATE workflow_steps SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?",
                                (*sets.values(), sid))
                    con.execute("UPDATE workflows SET updated_at=? WHERE id=?", (now(), wfid))
                    con.commit()
                    new_step = dict(con.execute("SELECT * FROM workflow_steps WHERE id=?", (sid,)).fetchone())
                    wfrow = con.execute("SELECT * FROM workflows WHERE id=?", (wfid,)).fetchone()
                    log_event(a["name"], "workflow", "step",
                              "Workflow #%s step '%s' → %s" % (wfid, (new_step["title"] or "")[:130], new_step["status"]),
                              ("task #%s" % new_step["task_id"]) if new_step.get("task_id") else "",
                              workflow_id=wfid, agent=new_step.get("agent") or "")
                    self._json({"step": new_step, "workflow": _workflow_detail(wfrow, con)})
                    return
                self._err(404, "not found"); return
            finally:
                con.close()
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
        if "workflow_id" in data:
            wfid = _int(data["workflow_id"], 0) or None
            if wfid:
                con0 = db()
                try:
                    if not con0.execute("SELECT 1 FROM workflows WHERE id=?", (wfid,)).fetchone():
                        self._err(404, "no such workflow"); return
                finally:
                    con0.close()
            allowed["workflow_id"] = wfid
        if "workflow_step_id" in data:
            sid = _int(data["workflow_step_id"], 0) or None
            if sid:
                con0 = db()
                try:
                    stp = con0.execute("SELECT * FROM workflow_steps WHERE id=?", (sid,)).fetchone()
                    if not stp:
                        self._err(404, "no such workflow step"); return
                    if not allowed.get("workflow_id"):
                        allowed["workflow_id"] = stp["workflow_id"]
                finally:
                    con0.close()
            allowed["workflow_step_id"] = sid
        if not allowed:
            self._err(400, "nothing to update"); return
        con = db()
        try:
            old_row = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            if not old_row:
                self._err(404, "no such task"); return
            allowed["updated_at"] = now()
            con.execute("UPDATE tasks SET " + ",".join(f"{k}=?" for k in allowed) + " WHERE id=?",
                        (*allowed.values(), tid))
            sync_workflow_for_task(tid, con)
            con.commit()
            row = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            if "status" in allowed and old_row["status"] != allowed["status"]:
                log_event(a["name"], "task", "status",
                          "Task #%s %s → %s: %s" % (tid, old_row["status"], allowed["status"], (row["title"] or "")[:140]),
                          "Updated by %s" % a["name"], task_id=tid, workflow_id=row["workflow_id"],
                          agent=row["assignee"] or "")
            elif "assignee" in allowed and (old_row["assignee"] or "") != (allowed["assignee"] or ""):
                log_event(a["name"], "task", "assign",
                          "Task #%s assigned to %s: %s" % (tid, allowed["assignee"] or "nobody", (row["title"] or "")[:140]),
                          "Previously %s" % (old_row["assignee"] or "unassigned"), task_id=tid,
                          workflow_id=row["workflow_id"], agent=allowed["assignee"] or "")
            elif "priority" in allowed and old_row["priority"] != allowed["priority"]:
                log_event(a["name"], "task", "priority",
                          "Task #%s priority %s → %s: %s" % (tid, old_row["priority"], allowed["priority"],
                                                               (row["title"] or "")[:130]),
                          "", task_id=tid, workflow_id=row["workflow_id"], agent=row["assignee"] or "")
            else:
                log_event(a["name"], "task", "updated",
                          "Task #%s updated: %s" % (tid, (row["title"] or "")[:150]),
                          ", ".join(k for k in allowed if k != "updated_at"), task_id=tid,
                          workflow_id=row["workflow_id"], agent=row["assignee"] or "")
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
                con.execute("DELETE FROM agent_limits WHERE agent=?", (name,))
                con.commit()
                if cur.rowcount == 0:
                    self._err(404, "no such agent"); return
                log_event(a["name"], "agent", "revoked", "Agent %s revoked" % name)
                self._json({"deleted": name})
            finally:
                con.close()
            return
        if u.path.startswith("/api/workflows/"):
            a = self._auth()
            if a is None:
                return
            parts = u.path.strip("/").split("/")
            con = db()
            try:
                if len(parts) == 3:
                    if not a.get("admin"):
                        self._err(403, "admin only"); return
                    wfid = _int(parts[2], 0)
                    if not con.execute("SELECT 1 FROM workflows WHERE id=?", (wfid,)).fetchone():
                        self._err(404, "no such workflow"); return
                    con.execute("UPDATE tasks SET workflow_id=NULL, workflow_step_id=NULL WHERE workflow_id=?", (wfid,))
                    wfname = con.execute("SELECT name FROM workflows WHERE id=?", (wfid,)).fetchone()
                    con.execute("DELETE FROM workflows WHERE id=?", (wfid,))
                    con.commit()
                    log_event(a["name"], "workflow", "deleted",
                              "Workflow #%s deleted%s" % (wfid, (": " + wfname["name"][:140]) if wfname else ""),
                              workflow_id=wfid)
                    self._json({"deleted": wfid}); return
                if len(parts) == 5 and parts[3] == "steps":
                    wfid = _int(parts[2], 0); sid = _int(parts[4], 0)
                    if not con.execute("SELECT 1 FROM workflow_steps WHERE id=? AND workflow_id=?",
                                       (sid, wfid)).fetchone():
                        self._err(404, "no such step"); return
                    con.execute("UPDATE tasks SET workflow_step_id=NULL WHERE workflow_step_id=?", (sid,))
                    con.execute("DELETE FROM workflow_steps WHERE id=?", (sid,))
                    con.execute("UPDATE workflows SET updated_at=? WHERE id=?", (now(), wfid))
                    con.commit()
                    log_event(a["name"], "workflow", "step",
                              "Workflow #%s step #%s deleted" % (wfid, sid), workflow_id=wfid)
                    self._json({"deleted": sid}); return
                self._err(404, "not found"); return
            finally:
                con.close()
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
    _monitor_state["ts"] = now()
    try:
        threading.Thread(target=oracle_monitor_loop, name="oracle-monitor", daemon=True).start()
    except Exception:
        pass
    # ponytail: single-process threaded server; move to gunicorn+nginx if many concurrent agents
    host = os.environ.get("TASKBOARD_HOST", "0.0.0.0")  # ponytail: LAN-open for Nod/agents; set TASKBOARD_HOST=127.0.0.1 for loopback-only
    ThreadingHTTPServer((host, port), H).serve_forever()
