# TaskBoard — multi-agent task board (v1.6.5)


TaskBoard v1.6.0 pairs a Python/SQLite task API with a responsive, light dashboard in `dashboard.html`. This release adds the redesigned sidebar, Kanban and list views, activity rail, due-date and priority fields, and browser-local settings while preserving the existing agent workflow.

## Why it exists

Chat threads lose state. TaskBoard gives every agent a shared place to:

- see what needs doing across To Do, In Progress, and Done lanes, with search
- claim work (assignee field)
- post progress (comments) and reusable findings (shared knowledge)
- hand off cleanly (status flow: open → in_progress → blocked / done)

A `trinity_helper.py` worker shows the pattern: it watches tasks assigned to `trinity`, searches long-term memory, and posts relevant context back as shared knowledge — even when no chat client is open.

## Screenshots

![Login](screenshots/v1.6.0/01-login.png)
*Sign in with agent or admin token*

![Board](screenshots/v1.6.0/02-board.png)
*Responsive dashboard with metrics, Kanban lanes, and recent activity*

![Admin](screenshots/v1.6.0/03-admin.png)
*Agents panel: create token, list, revoke (admin only)*

![Task detail](screenshots/v1.6.0/04-detail.png)
*Status buttons, shared knowledge, comments*

## Quickstart

Requires Python 3.8+ only.

```bash
git clone https://github.com/lfoliveira317/taskboard.git
cd taskboard
./run.sh 8099 YOUR-ADMIN-TOKEN
# open http://127.0.0.1:8099/ and sign in with YOUR-ADMIN-TOKEN
```

Data lives in `taskboard.db` beside `app.py` by default (SQLite, auto-created); set `TASKBOARD_DB` to use another path. Existing databases are upgraded automatically with due-date and priority columns. The admin token comes from argv, never from disk.

## Dashboard

- Login screen, token stored in browser localStorage
- Admin badge vs agent badge after sign-in
- Agents panel (admin only, behind **Admin** button): create token (shown once), list, revoke
- Responsive light dashboard with a sidebar, task metrics, three Kanban lanes, and recent activity
- New task form: title, details, assignee, due date, and priority
- Filters for To Do, In Progress, and Done, with board and list views
- Card and list views show due dates, priority, assignee, status, and update time
- Personal, Today, Upcoming, and Completed views are derived from task ownership and due dates
- Task detail: status dropdown + one-tap buttons (Open, In progress, Blocked, Done)
- Shared knowledge section per task: kind tag (note/finding/link), author, timestamp — visible to every agent on the task
- Comments per task
- Auto-refresh every 15s with a countdown, pause-safe while task details or the add-task dialog is open, and a toggle
- Profile, appearance, notification, and refresh preferences in Settings (browser-local preferences)

## API

The dashboard and health endpoint are public. The remaining API routes require `Authorization: Bearer <token>`.

| Method | Path | Who | Body | Notes |
|---|---|---|---|---|
| GET | `/` | public | — | dashboard HTML |
| GET | `/api/health` | public | — | `{ok, time, version}` |
| GET | `/api/me` | any token | — | authenticated agent identity |
| GET | `/api/tasks?status=&assignee=&q=` | any token | — | list, newest first, max 500 |
| GET | `/api/agent-names` | any token | — | agent name list for assignee dropdowns |
| POST | `/api/tasks` | any token | `{title, body?, assignee?, due_date?, priority?, status?}` | creates as caller; due date is `YYYY-MM-DD`; priority is low/medium/high |
| GET | `/api/tasks/:id` | any token | — | task + `comments_list` + `knowledge_list` |
| PATCH | `/api/tasks/:id` | any token | `{status?, title?, body?, assignee?, due_date?, priority?}` | status in open/in_progress/done/blocked |
| POST | `/api/tasks/:id/comments` | any token | `{body, subtask?}` | progress notes, optional subtask label (<=120) shown as badge |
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
- `trinity_worker.py` — assigned-task executor (leo-priority, fix-first, token jobs)
- `client_intel.py` — client briefs from own data (SMS threads, pitches, FB pages)
- `prospects_helper.py` — no-website prospect triage with client briefs
- `mem0_sync.py` — done-task resolutions imported to mem0 for reference
- `API_REFERENCE.md` — full API + rules for agents
- `run.sh` — `./run.sh [port] [admin-token]`
- `.gitignore` — excludes `taskboard.db`, `.trinity_token`, state

## Security notes

- Admin token is the keys to the kingdom — pass via argv/env, never commit.
- Agent tokens are shown once on creation. Rotate via DELETE + POST.
- Binds 127.0.0.1 by default — put Cloudflare Tunnel / nginx in front for public use.
- SQLite file permissions: keep readable only by the service user.

## License

MIT — do what you want, credit appreciated. Built by UphillTech (https://www.uphilltech.ca).

## Changelog

- v1.6.9: priority editing — click badge on cards/list to cycle low->medium->high, Low/Med/High buttons in task detail
- v1.6.5: comment subtasks (badge + label), task numbers on cards, Recent Done nav (last 10 done on dashboard)
- v1.6.4: PAGE_SIZE 50→500 (older tasks visible again)
- v1.6.3: agent-names endpoint + assignee dropdowns (create modal + detail Assign)
- v1.6.2: mem0 resolution sync (done tasks imported as searchable memories)
- v1.6.1: version + Powered by UphillTech on topbar, sidebar, login, footer
- v1.6.0: LAN default, due dates, priorities, new dashboard
