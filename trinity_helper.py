"""Trinity auto-helper: watches TaskBoard for tasks assigned to trinity,
searches mem0 for relevant knowledge, posts it as shared knowledge.
Stdlib only. Runs as systemd service, no Hermes needed."""
import json, os, subprocess, sys, time, urllib.request

BASE = "http://127.0.0.1:8099"
UA = "TaskBoard-agent/1.0"
STATE = "/home/leo/taskboard/.helper_state.json"
TOKEN_FILE = "/home/leo/taskboard/.trinity_token"
POLL = 60

def token():
    return open(TOKEN_FILE).read().strip()

def req(method, path, body=None):
    r = urllib.request.Request(BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json", "User-Agent": UA},
        method=method)
    with urllib.request.urlopen(r, timeout=15) as x:
        return json.loads(x.read() or b"{}")

def mem0_search(q, k=3):
    try:
        out = subprocess.run(["/home/leo/.local/bin/mem0", "search", q,
            "-u", "hermes-user", "-k", str(k), "-o", "json"],
            capture_output=True, text=True, timeout=30)
        d = json.loads(out.stdout or "[]")
        return [m.get("memory", "") for m in d if m.get("memory")]
    except Exception as e:
        return [f"mem0 search failed: {e}"]

def load_state():
    try: return json.load(open(STATE))
    except: return {"answered": {}}

def save_state(s):
    json.dump(s, open(STATE, "w"))

def run_once():
    st = load_state()
    tasks = req("GET", "/api/tasks")
    if not isinstance(tasks, list): return "tasks fetch failed"
    helped = 0
    for t in tasks:
        if t.get("status") == "done": continue
        if (t.get("assignee") or "").lower() != "trinity": continue
        tid = t["id"]
        detail = req("GET", f"/api/tasks/{tid}")
        kn = detail.get("knowledge_list", [])
        if any(k.get("author") == "trinity" for k in kn): continue
        if str(tid) in st["answered"] and st["answered"][str(tid)] == t["updated_at"]: continue
        q = f"{t['title']} {t.get('body','')}"[:300]
        hits = mem0_search(q)
        body = "Relevant context from shared memory:\n" + "\n- ".join([""] + hits)[:4000]
        req("POST", f"/api/tasks/{tid}/knowledge", {"kind": "finding", "body": body})
        req("POST", f"/api/tasks/{tid}/comments", {"body": "trinity auto-helper: posted shared knowledge from memory. Review and set status."})
        st["answered"][str(tid)] = t["updated_at"]
        helped += 1
    save_state(st)
    return f"helped {helped}"

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--once":
        print(run_once())
    else:
        while True:
            try: print(time.strftime("%F %T"), run_once(), flush=True)
            except Exception as e: print(time.strftime("%F %T"), "ERR", e, flush=True)
            time.sleep(POLL)
