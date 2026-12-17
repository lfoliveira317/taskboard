"""TaskBoard LLM via OpenCode Go (opencode.ai zen). Stdlib only.
Uses OPENCODE_GO_API_KEY + OPENCODE_GO_BASE_URL. Default model muse-ember-1.1.
Sends the per-conversation x-opencode-session header required by OpenCode Go.
Key is never printed or posted to TaskBoard.
"""
import json, os, urllib.request, urllib.error
from pathlib import Path as _P

DEFAULT_MODEL = "muse-ember-1.1"
DEFAULT_BASE = "https://opencode.ai/zen/go/v1"
ENV_FILE = "/home/leo/.hermes/.env"
AUTH_FILE = _P.home() / ".local/share/opencode/auth.json"
SESSION_ID = os.environ.get("TASKBOARD_ORACLE_SESSION", "taskboard-oracle-v1")

def _env_val(name):
    v = os.environ.get(name)
    if v:
        return v.strip()
    try:
        for line in open(ENV_FILE):
            line = line.strip()
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""

def get_key():
    k = _env_val("OPENCODE_GO_API_KEY")
    if k:
        return k
    try:
        d = json.loads(open(AUTH_FILE).read())
        k = d.get("opencode-go", {}).get("key", "").strip()
        if k:
            return k
    except Exception:
        pass
    return ""

def get_base():
    b = _env_val("OPENCODE_GO_BASE_URL") or DEFAULT_BASE
    return b.rstrip("/")

def model():
    return (_env_val("TASKBOARD_ORACLE_MODEL") or DEFAULT_MODEL).strip()

def chat_full(prompt, system="You are a concise TaskBoard helper. Be direct, no fluff.",
              max_tokens=800, timeout=90, model=None, session=None, effort=None):
    key = get_key()
    if not key:
        raise RuntimeError("OPENCODE_GO_API_KEY missing")
    m = (model or globals()["model"]()).strip()[:80] or DEFAULT_MODEL
    base = get_base()
    body = {
        "model": m,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt[:60000]},
        ],
        "max_tokens": int(max_tokens),
        "temperature": 0.2,
    }
    # Muse Ember is a heavy reasoning model; cap its thinking effort so it returns the JSON
    # inside max_tokens instead of spending the whole budget on hidden reasoning tokens.
    if "muse-ember" in m.lower():
        body["reasoning_effort"] = (effort or _env_val("TASKBOARD_ORACLE_EFFORT") or "low").strip()
    headers = {
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "User-Agent": "TaskBoard-agent/1.0",
        "x-opencode-session": (session or SESSION_ID),
    }
    req = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode(),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            err = e.read().decode()[:400]
        except Exception:
            err = ""
        raise RuntimeError(f"opencode-go {e.code}: {err}")
    try:
        choice = d["choices"][0]
        msg = choice.get("message") or {}
        content = msg.get("content")
        if content is None:
            content = msg.get("reasoning_content") or ""
        if not isinstance(content, str):
            content = str(content)
        content = content.strip()
    except Exception:
        raise RuntimeError("bad LLM response: " + str(d)[:500])
    if not content:
        raise RuntimeError("empty LLM content (finish_reason=%s, usage=%s)" % (choice.get("finish_reason"), d.get("usage")))
    return {"content": content, "model": d.get("model") or m, "usage": d.get("usage") or {}, "id": d.get("id", "")}

def chat(prompt, system="You are a concise TaskBoard helper. Be direct, no fluff.",
         max_tokens=800, timeout=60, model=None):
    return chat_full(prompt, system=system, max_tokens=max_tokens, timeout=timeout, model=model)["content"]

if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else "Reply with the single word PONG."
    print(chat(p, max_tokens=300))
