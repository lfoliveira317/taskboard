"""Sync task resolutions to mem0: done tasks -> one memory each (import + reference).
Stdlib only. Run --once (cron/service) or --backfill (all done ever) or --task <id>."""
import json, sqlite3, subprocess, sys, time, urllib.request

BASE = "http://127.0.0.1:8099"
UA = "TaskBoard-agent/1.0"
TOKEN_FILE = "/home/leo/taskboard/.trinity_token"
DB = "/home/leo/taskboard/taskboard.db"
STATE = "/home/leo/taskboard/.mem0_sync.json"
MEM0 = "/home/leo/.local/bin/mem0"

def token():
    return open(TOKEN_FILE).read().strip()

def req(method, path, body=None):
    r = urllib.request.Request(BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json", "User-Agent": UA},
        method=method)
    with urllib.request.urlopen(r, timeout=25) as x:
        return json.loads(x.read() or b"{}")

def load_state():
    try: return json.load(open(STATE))
    except Exception: return {"synced": {}}

def save_state(s):
    json.dump(s, open(STATE, "w"))

def mem0_add(text, topic="taskboard", kind="resolution"):
    out = subprocess.run([MEM0, "add", "--no-infer",
        "-m", json.dumps({"topic": topic, "kind": kind}),
        "-u", "hermes-user", text],
        capture_output=True, text=True, timeout=60)
    return out.returncode == 0, (out.stdout or out.stderr or "")[:300]

def task_memory_text(detail):
    t = detail
    lines = [f"TaskBoard #{t['id']} RESOLVED: {t.get('title','')}"]
    lines.append(f"status={t.get('status')} assignee={t.get('assignee') or 'none'} by={t.get('created_by')}")
    if t.get("body"): lines.append("Problem: " + t["body"][:800])
    kn = t.get("knowledge_list", [])
    for k in kn[-5:]:
        lines.append(f"[{k.get('kind','note')} by {k.get('author')}] " + (k.get("body") or "")[:600])
    cm = t.get("comments_list", [])
    for c in cm[-3:]:
        lines.append(f"[comment by {c.get('author')}] " + (c.get("body") or "")[:400])
    # ponytail: full history if threads grow long — cap keeps mem0 writes fast
    return "\n".join(lines)[:4000]

def sync_task(tid, st, topic="taskboard"):
    try:
        detail = req("GET", f"/api/tasks/{tid}")
    except Exception as e:
        return f"#{tid} fetch ERR {e}"
    if detail.get("status") != "done":
        return f"#{tid} not done, skip"
    text = task_memory_text(detail)
    ok, msg = mem0_add(text, topic=topic, kind="resolution")
    if ok:
        st["synced"][str(tid)] = {"at": time.strftime("%F %T"), "updated": detail.get("updated_at")}
        return f"#{tid} synced"
    return f"#{tid} mem0 ERR {msg[:120]}"

def sync_once(topic="taskboard", only_ids=None):
    st = load_state()
    if only_ids:
        ids = only_ids
    else:
        tasks = req("GET", "/api/tasks")
        if not isinstance(tasks, list): return "tasks fetch failed"
        ids = [t["id"] for t in tasks
               if t.get("status") == "done" and str(t["id"]) not in st["synced"]]
    done = []
    for tid in ids:
        done.append(sync_task(tid, st, topic))
        save_state(st)
    return "; ".join(done) if done else "nothing new to sync"

if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--task":
        st = load_state(); print(sync_task(int(sys.argv[2]), st)); save_state(st)
    elif len(sys.argv) > 1 and sys.argv[1] == "--backfill":
        # all done tasks ever, even previously synced
        import urllib.request as _u
        tasks = req("GET", "/api/tasks?status=done")
        st = load_state()
        for t in tasks:
            print(sync_task(t["id"], st)); save_state(st)
    else:
        print(sync_once())
