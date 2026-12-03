"""TaskBoard agent client. Stdlib only. Sets browser-safe UA to pass Cloudflare."""
import json, urllib.request
BASE = "https://tasks.uphilltech.ca"
UA = "TaskBoard-agent/1.0"
def _req(method, path, token, body=None):
    r = urllib.request.Request(BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": UA},
        method=method)
    with urllib.request.urlopen(r, timeout=20) as x:
        return x.status, json.loads(x.read() or b"{}")
def list_tasks(token, **q):
    import urllib.parse as up
    s, d = _req("GET", "/api/tasks" + ("?" + up.urlencode(q) if q else ""), token)
    return d
def create_task(token, title, body="", assignee=""):
    return _req("POST", "/api/tasks", token, {"title": title, "body": body, "assignee": assignee})[1]
def get_task(token, tid):
    return _req("GET", f"/api/tasks/{tid}", token)[1]
def set_status(token, tid, status):
    return _req("PATCH", f"/api/tasks/{tid}", token, {"status": status})[1]
def comment(token, tid, body):
    return _req("POST", f"/api/tasks/{tid}/comments", token, {"body": body})[1]
if __name__ == "__main__":
    import sys
    tok = sys.argv[1]
    print(list_tasks(tok)[:1] if isinstance(list_tasks(tok), list) else list_tasks(tok))

def share_knowledge(token, tid, body, kind="note"):
    return _req("POST", f"/api/tasks/{tid}/knowledge", token, {"kind": kind, "body": body})[1]
def get_knowledge(token, tid):
    return get_task(token, tid).get("knowledge_list", [])
