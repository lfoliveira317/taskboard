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
def create_task(token, title, body="", assignee="", **extra):
    payload = {"title": title, "body": body, "assignee": assignee}
    payload.update(extra)
    return _req("POST", "/api/tasks", token, payload)[1]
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

def report_usage(token, model="", input_tokens=0, output_tokens=0, cache_tokens=0, reasoning_tokens=0, note="", agent=None, total_tokens=None):
    """Log LLM token usage for the calling agent (admin may pass agent=). Triggers budget alerts + Oracle checks."""
    body = {"model": model, "input_tokens": input_tokens, "output_tokens": output_tokens,
            "cache_tokens": cache_tokens, "reasoning_tokens": reasoning_tokens, "note": note}
    if agent:
        body["agent"] = agent
    if total_tokens is not None:
        body["total_tokens"] = total_tokens
    return _req("POST", "/api/tokens/usage", token, body)[1]

def token_summary(token):
    return _req("GET", "/api/tokens/summary", token)[1]

def set_agent_limits(token, agent, token_limit=None, warn_pct=None, period=None, enabled=None, note=None):
    """Admin only. token_limit=0 means unlimited; period all/daily/weekly/monthly; enabled=False pauses the agent token."""
    body = {}
    if token_limit is not None: body["token_limit"] = token_limit
    if warn_pct is not None: body["warn_pct"] = warn_pct
    if period is not None: body["period"] = period
    if enabled is not None: body["enabled"] = bool(enabled)
    if note is not None: body["note"] = note
    return _req("PATCH", f"/api/agents/{agent}", token, body)[1]

def list_workflows(token):
    return _req("GET", "/api/workflows", token)[1]

def create_workflow(token, name, goal="", steps=None, description=""):
    return _req("POST", "/api/workflows", token, {"name": name, "goal": goal, "description": description, "steps": steps or []})[1]

def advance_workflow(token, wid, step_id=None, assignee=None):
    body = {}
    if step_id: body["step_id"] = step_id
    if assignee: body["assignee"] = assignee
    return _req("POST", f"/api/workflows/{wid}/advance", token, body)[1]

def oracle_latest(token):
    return _req("GET", "/api/oracle/latest", token)[1]

def oracle_analyze(token, focus="operations", question=""):
    return _req("POST", "/api/oracle/analyze", token, {"focus": focus, "question": question})[1]

def oracle_ask(token, question):
    return _req("POST", "/api/oracle/ask", token, {"question": question})[1]

def oracle_plan_workflow(token, name="", goal="", create=False, context=""):
    return _req("POST", "/api/oracle/plan-workflow", token, {"name": name, "goal": goal, "create": create, "context": context})[1]

# --- MCP (stateless JSON-RPC over HTTP at POST /mcp, same Bearer auth) ---
def mcp_call(token, method, params=None, mid=1):
    body = {"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}
    return _req("POST", "/mcp", token, body)[1]

def mcp_list_tools(token):
    return mcp_call(token, "tools/list").get("result", {}).get("tools", [])

def mcp_tool(token, name, arguments=None):
    return mcp_call(token, "tools/call", {"name": name, "arguments": arguments or {}}).get("result", {})

def mcp_list_tasks(token, **args):
    return mcp_tool(token, "list_tasks", args).get("structuredContent")

def mcp_create_task(token, title, **extra):
    extra["title"] = title
    return mcp_tool(token, "create_task", extra).get("structuredContent")

def mcp_update_task(token, tid, **fields):
    fields["id"] = tid
    return mcp_tool(token, "update_task", fields).get("structuredContent")

def mcp_add_comment(token, tid, body, **extra):
    extra["task_id"] = tid; extra["body"] = body
    return mcp_tool(token, "add_comment", extra).get("structuredContent")
