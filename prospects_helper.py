"""Trinity prospects-helper: polls /api/prospects for status=new rows,
posts one mem0-backed agent comment each, skips already-commented.
Stdlib only. Runs inside trinity-helper.service loop. Same token as TaskBoard."""
import json, subprocess, sys, urllib.request
sys.path.insert(0, "/home/leo/taskboard")
from client_intel import prospect_brief

BASE = "http://127.0.0.1:8110"
UA = "TaskBoard-agent/1.0"
TOKEN_FILE = "/home/leo/taskboard/.trinity_token"
STATE = "/home/leo/taskboard/.prospects_state.json"
BATCH = 5  # rows helped per cycle; keeps each poll short

def token():
    return open(TOKEN_FILE).read().strip()

def req(method, path, body=None):
    r = urllib.request.Request(BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json", "User-Agent": UA},
        method=method)
    with urllib.request.urlopen(r, timeout=20) as x:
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
    except Exception: return {"commented": []}

def save_state(s):
    json.dump(s, open(STATE, "w"))

def run_once(batch=BATCH):
    st = load_state()
    seen = set(st.get("commented", []))
    d = req("GET", f"/api/prospects?limit=200")
    rows = d.get("rows", []) if isinstance(d, dict) else []
    # full-count for stats (paged); cheap: reuse by_status
    helped = 0
    for r in rows:
        bid = r["id"]
        if bid in seen: continue
        if r.get("contact_status") == "not_interested": seen.add(bid); continue
        det = req("GET", f"/api/prospects/{bid}/comments")
        if any(c.get("author") == "trinity" for c in det.get("comments", [])):
            seen.add(bid); continue
        brief = prospect_brief(row=r)
        body = "Client brief for fellow agents:\n" + brief
        req("POST", f"/api/prospects/{bid}/comments", {"body": body})
        seen.add(bid)
        helped += 1
        if helped >= batch: break
    st["commented"] = sorted(seen)[-2000:]
    save_state(st)
    return f"prospects helped {helped}"

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--once":
        print(run_once())
    else:
        import time
        while True:
            try: print(time.strftime("%F %T"), run_once(), flush=True)
            except Exception as e: print(time.strftime("%F %T"), "ERR", e, flush=True)
            time.sleep(120)
