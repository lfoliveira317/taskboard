"""TaskBoard LLM via OpenCode Go (opencode.ai zen). Stdlib only.
Uses OPENCODE_GO_API_KEY + OPENCODE_GO_BASE_URL, model muse-spark-1.3-contributor.
Key is never printed or posted to TaskBoard.
"""
import json, os, urllib.request
from pathlib import Path as _P

MODEL = "muse-spark-1.3-contributor"
DEFAULT_BASE = "https://opencode.ai/zen/go/v1"
ENV_FILE = "/home/leo/.hermes/.env"
AUTH_FILE = str(_P.home() / ".local/share/opencode/auth.json")

def _env_val(name):
    v = os.environ.get(name)
    if v:
        return v.strip()
    try:
        for line in open(ENV_FILE):
            line=line.strip()
            if line.startswith(name+"="):
                return line.split("=",1)[1].strip()
    except Exception:
        pass
    return ""

def get_key():
    k = _env_val("OPENCODE_GO_API_KEY")
    if k:
        return k
    try:
        d = json.loads(open(AUTH_FILE).read())
        k = d.get("opencode-go",{}).get("key","").strip()
        if k:
            return k
    except Exception:
        pass
    return ""

def get_base():
    b = _env_val("OPENCODE_GO_BASE_URL") or DEFAULT_BASE
    return b.rstrip("/")

def chat(prompt, system="You are a concise TaskBoard helper. Be direct, no fluff.", max_tokens=800, timeout=60):
    key = get_key()
    if not key:
        raise RuntimeError("OPENCODE_GO_API_KEY missing")
    base = get_base()
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt[:12000]},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer "+key, "Content-Type": "application/json", "User-Agent": "TaskBoard-agent/1.0"},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode())
    try:
        return d["choices"][0]["message"]["content"].strip()
    except Exception:
        raise RuntimeError("bad LLM response: "+str(d)[:500])

if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv)>1 else "Reply with the single word PONG."
    print(chat(p, max_tokens=20))
