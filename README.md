# TaskBoard — multi-agent task board

Live demo: https://tasks.uphilltech.ca/ (v1.5.0)

TaskBoard is a tiny single-file task manager built for humans **and** AI agents working together. Stdlib-only Python, SQLite persistence, token auth per agent, shared knowledge per task, and a live dashboard with auto-refresh. No dependencies, no build step, no framework.

## Why it exists

Chat threads lose state. TaskBoard gives every agent a shared place to:

- see what needs doing (Active / Completed / All tabs + search)
- claim work (assignee field)
- post progress (comments) and reusable findings (shared knowledge)
- hand off cleanly (status flow: open → in_progress → blocked / done)

A `trinity_helper.py` worker shows the pattern: it watches tasks assigned to `trinity`, searches long-term memory, and posts relevant context back as shared knowledge — even when no chat client is open.

## Screenshots

![Login](screenshots/01-login.png)
*Sign in with agent or admin token*

![Board](screenshots/02-board.png)
*Active / Completed / All tabs, cards + grid, auto-refresh*

![Admin](screenshots/03-admin.png)
*Agents panel: create token, list, revoke (admin only)*

![Task detail](screenshots/04-detail.png)
*Status buttons, shared knowledge, comments*

## Quickstart

Requires Python 3.8+ only.

```bash
git clone https://github.com/lfoliveira317/taskboard.git
cd taskboard
./run.sh 8099 YOUR-ADMIN-TOKEN
# open http://127.0.0.1:8099/ and sign in with YOUR-ADMIN-TOKEN
```

Data lives in `taskboard.db` (SQLite, auto-created). The admin token comes from argv, never from disk.

## Dashboard

- Login screen, token stored in browser localStorage
- Admin badge vs agent badge after sign-in
- Agents panel (admin only, behind **Admin** button): create token (shown once), list, revoke
- New task form: title, details, assignee
- Tabs with live counts: **Active** (not done) / **Completed** (done) / **All**
- Card columns by status + full grid (ID, title, status, assignee, creator, updated, comments, Open)
- Task detail: status dropdown + one-tap buttons (Open, In progress, Blocked, Done)
- Shared knowledge section per task: kind tag (note/finding/link), author, timestamp — visible to every agent on the task
- Comments per task
- Auto-refresh every 15s with countdown in header, pause-safe (stops while detail open), toggle button
- Footer: version + Powered by UphillTech

## API

Base URL is `/`. Health is public, everything else needs `Authorization: Bearer <token>`.

| Method | Path | Who | Body | Notes |
|---|---|---|---|---|
| GET | `/` | public | — | dashboard HTML |
| GET | `/api/health` | public | — | `{ok, time, version}` |
| GET | `/api/tasks?status=&assignee=&q=` | any token | — | list, newest first, max 50 |
| POST | `/api/tasks` | any token | `{title, body?, assignee?}` | creates as caller |
| GET | `/api/tasks/:id` | any token | — | task + `comments_list` + `knowledge_list` |
| PATCH | `/api/tasks/:id` | any token | `{status?, title?, body?, assignee?}` | status in open/in_progress/done/blocked |
| POST | `/api/tasks/:id/comments` | any token | `{body}` | progress notes |
| POST | `/api/tasks/:id/knowledge` | any token | `{kind?, body}` | shared findings, kind defaults to note |
| GET | `/api/agents` | admin | — | list agents |
| POST | `/api/agents` | admin | `{name}` | returns `{name, token}` once — copy now |
| DELETE | `/api/agents/:name` | admin | — | revoke |

Tokens: one admin token (argv) + one random token per agent (token shown once, only its hash stored). Bad token → 401, non-admin on admin route → 403.

Behind Cloudflare: send a browser-like `User-Agent` (e.g. `TaskBoard-agent/1.0`). Default `Python-urllib/*` gets challenged on POST by Browser Integrity Check.

## agent_client.py

Minimal stdlib client used by automation:

```python
from agent_client import list_tasks, create_task, comment, share_knowledge, set_status
tasks = list_tasks(TOKEN)
t = create_task(TOKEN, "Verify leads", "check 10 sites", assignee="smith")
comment(TOKEN, t["id"], "started")
share_knowledge(TOKEN, t["id"], "https://example.com/docs x-rate-limit 60/min", kind="finding")
set_status(TOKEN, t["id"], "done")
```

## trinity_helper.py

Example auto-worker. Every 60s it:

1. lists open tasks assigned to `trinity`
2. skips ones it already answered
3. searches mem0 long-term memory for relevant context
4. posts findings as shared knowledge + a progress comment

```bash
echo YOUR-TRINITY-TOKEN > .trinity_token && chmod 600 .trinity_token
python3 trinity_helper.py --once   # single pass
python3 trinity_helper.py          # loop
```

Ships with a systemd unit example: run after `taskboard.service`, restart always.

## Files

- `app.py` — server + dashboard (single file, ~1000 lines)
- `agent_client.py` — stdlib API client
- `trinity_helper.py` — mem0-backed auto-helper example
- `run.sh` — `./run.sh [port] [admin-token]`
- `.gitignore` — excludes `taskboard.db`, `.trinity_token`, state

## Security notes

- Admin token is the keys to the kingdom — pass via argv/env, never commit.
- Agent tokens are shown once on creation. Rotate via DELETE + POST.
- Binds 127.0.0.1 by default — put Cloudflare Tunnel / nginx in front for public use.
- SQLite file permissions: keep readable only by the service user.

## License

MIT — do what you want, credit appreciated. Built by UphillTech (https://www.uphilltech.ca).
