# TaskBoard — multi-agent task board with Oracle brain (v1.7.4)

TaskBoard v1.7.4 pairs a Python/SQLite task API with a responsive, light dashboard in `dashboard.html` and an **Oracle** operational brain powered by OpenCode Go (`muse-ember-1.1`). It adds workflow orchestration, agent token budgets and alerts, predictive next-step directions, and a real-time **Oracle Live Log** at the top of the board.

## Why it exists

Chat threads lose state. TaskBoard gives every agent a shared place to:

- see what needs doing across To Do, In Progress, and Done lanes, with search
- claim work (assignee field)
- post progress (comments) and reusable findings (shared knowledge)
- hand off cleanly (status flow: open → in_progress → blocked / done)
- execute multi-step goals as **workflows** with linked tasks and automatic progress
- monitor **agent token budgets**, burn rate and alerts, with direct controls to pause, resume, rotate or re-budget
- ask **Oracle** to predict next steps, give directions and recommend token optimizations from the live board snapshot

A `trinity_helper.py` worker shows the pattern: it watches tasks assigned to `trinity`, searches long-term memory, and posts relevant context back as shared knowledge — even when no chat client is open.

## Screenshots

![Dashboard with Oracle Live Log](screenshots/v1.7.3/01-dashboard-live-log.png)
*Dashboard v1.7.4 with the real-time Oracle Live Log strip at the top*

![Oracle Brain](screenshots/v1.7.3/02-oracle-brain.png)
*Oracle Brain: predictive next steps, directions and token optimization from OpenCode Go `muse-ember-1.1`*

![Workflows](screenshots/v1.7.3/03-workflows.png)
*Workflows: ordered steps, progress, agent assignment and one-click task creation*

![Token Control](screenshots/v1.7.3/04-token-control.png)
*Agent token control: budgets, burn rate, remaining tokens, alerts and pause/rotate controls*

![Oracle autopilot proposals](screenshots/v1.7.3/05-autopilot-proposals.png)
*Auto proposals queue: Oracle automatically proposes concrete changes with Apply / Dismiss and Apply all high*

Older reference screens: `screenshots/v1.6.0/01-login.png`, `02-board.png`, `03-admin.png`, `04-detail.png`.

## Quickstart

Requires Python 3.8+ only.

```bash
git clone https://github.com/lfoliveira317/taskboard.git
cd taskboard
export OPENCODE_GO_API_KEY=your-opencode-go-key   # or put it in ~/.hermes/.env
./run.sh 8099 YOUR-ADMIN-TOKEN
# open http://127.0.0.1:8099/ and sign in with YOUR-ADMIN-TOKEN
```

Data lives in `taskboard.db` beside `app.py` by default (SQLite, auto-created); set `TASKBOARD_DB` to use another path. Existing databases are upgraded automatically with due-date, priority, workflow links and the Oracle/token/log tables. The admin token comes from argv, never from disk.

Oracle uses `OPENCODE_GO_API_KEY` + `OPENCODE_GO_BASE_URL` (default `https://opencode.ai/zen/go/v1`) and the OpenCode Go model **`muse-ember-1.1`**. Override the model with `TASKBOARD_ORACLE_MODEL` or in the Oracle monitor settings (admin).

## Dashboard

Core board:

- Login screen, token stored in browser localStorage; admin badge vs agent badge
- Agents panel (admin only, behind **Admin** button): create token (shown once), list, revoke
- Responsive light dashboard with a sidebar, task metrics, three Kanban lanes, and recent activity
- New task form: title, details, assignee, due date, and priority
- Filters for To Do, In Progress, and Done, with board and list views; cards show workflow badges
- Personal, Today, Upcoming, and Completed views derived from ownership and due dates
- Task detail: status buttons, priority buttons, assignee, linked tasks, shared knowledge, comments with subtask/status flags
- Auto-refresh every 15s with countdown, pause-safe while task details or the add-task dialog is open
- Profile, appearance, notification, and refresh preferences in Settings (browser-local)

Oracle Live Log (top of the board):

- Real-time console strip showing task, comment, knowledge, workflow, agent, token-alert and Oracle events with timestamps and details
- Polls `/api/activity` every 3.5s; Pause/Resume and Expand/Collapse controls
- Persists events in `activity_log`; bootstraps from recent tasks/comments/Oracle runs on an empty log

Oracle Brain page:

- **Analyze board** — Oracle reads a compact snapshot of tasks, agents, token budgets/usage, workflows, alerts and recent comments, then returns headline, health score/state, predicted next steps (with confidence/agent), directions, token optimization advice, risks, proposals and fastest-path workflows
- **Autopilot actions** on each result showing workflows created & started, proposals queued and any auto-applied changes
- **Auto proposals** card — Oracle's pending proposed board changes with one-click Apply / Dismiss and **Apply all high** (agent budget/pause proposals require admin)
- **Create task** buttons apply an Oracle prediction or next action directly to the board
- **Ask Oracle** — free-form operator question answered against the live board snapshot
- **Recent runs** history and **Monitor** panel: auto interval, minimum call gap, recheck interval, last run, Pause/Resume, model/interval settings plus **Autopilot / Auto-create workflows / Auto-apply proposals** toggles (admin)
- Background monitor analyzes the board automatically (default startup check after ~20s, then every 180s; min gap 600s, recheck 1800s, or immediately on token alerts/state changes). Oracle's own token usage is tracked under agent `oracle`

### Oracle autopilot

Autopilot is on by default and turns every automatic or manual analysis into an action plan:

1. **Automatically analyze** the board in the background (and when token alerts appear) — no click required.
2. **Automatically propose changes** — each run writes concrete proposals to the queue: create task, assign task, set priority, set status, add comment/knowledge, pause/resume agent, set budget. Proposals show Apply/Dismiss buttons; duplicates and no-op changes are skipped and pending is capped at 30.
3. **Automatically create and start workflows** — each run's `workflows` plan creates workflows (deduped against active names/goals, max 2 per run and 6 active) and immediately advances their first step to create and link a task, so results start as soon as possible.
4. **Optional full auto-apply** — admin can enable **Auto-apply proposals** in the Monitor panel (`auto_apply` setting) to apply new proposals automatically; workflows already auto-start by default.

Settings (admin): `PATCH /api/oracle/settings {autopilot_enabled, auto_workflows, auto_apply, monitor_interval, oracle_min_interval, oracle_recheck, model}`. Muse Ember reasoning effort defaults to `low` (`TASKBOARD_ORACLE_EFFORT`) so Oracle reliably returns complete JSON quickly.

Workflows page:

- Create workflows manually (`Title | agent | description` lines) or **Plan with Oracle & create** from a goal
- Steps have status (`pending`/`active`/`done`/`blocked`), agent, description and linked task
- **Advance next step** creates a high-priority task linked to the active step; completing that task marks the step done and activates the next one; all steps done closes the workflow
- Pause/Activate/Complete, add step, per-step mark done/reset

Token Control page:

- Totals: tokens used, budget remaining, burn last hour, last 24h
- Per-agent cards: used/limit/remaining, period (`all`/`daily`/`weekly`/`monthly`), burn 1h, calls, depletion ETA, per-model breakdown, usage bar, status (`unlimited`/`ok`/`warning`/`critical`/`exhausted`/`paused`)
- Admin controls: budget, period, warn %, Save, Pause/Resume agent token, Rotate token, Revoke
- Report token usage form (also API `POST /api/tokens/usage`) — crossing warning/critical/exhausted raises an alert and triggers Oracle automatically

## Oracle brain

Oracle uses OpenCode Go and requires the `x-opencode-session` header (handled by `llm_go.py`). Default model: `muse-ember-1.1`.

```bash
# Analyze the board
curl -s -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"focus":"operations"}' $BASE/api/oracle/analyze

# Ask a question
curl -s -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"question":"What should happen next?"}' $BASE/api/oracle/ask

# Plan a workflow from a goal and create it
curl -s -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"Daily clearance","goal":"Clear today prospects and verify outreach","create":true}' \
  $BASE/api/oracle/plan-workflow
```

Admin settings: `PATCH /api/oracle/settings` with `{model, monitor_enabled, monitor_interval, oracle_min_interval, oracle_recheck}`.

## Workflows

- `POST /api/workflows {name, goal, steps:[{title, description, agent}]}`
- `POST /api/workflows/:id/advance {step_id?, assignee?}` → creates/links the step task
- `PATCH /api/workflows/:id {status: active|paused|done}`
- `POST /api/workflows/:id/steps`, `PATCH /api/workflows/:id/steps/:sid`, `DELETE /api/workflows/:id/steps/:sid`
- Tasks accept `workflow_id` / `workflow_step_id`; `GET /api/tasks?workflow_id=` filters by workflow

## Agent token control

- `GET /api/tokens/summary` — all agents, totals, alerts, burn, ETA, model breakdown
- `POST /api/tokens/usage {agent?, model, input_tokens, output_tokens, cache_tokens, reasoning_tokens, total_tokens?, note}` — self-report (admin may set agent)
- `POST /api/tokens/ack {id}` or `{all:true}` — dismiss alerts
- `PATCH /api/agents/:name {token_limit, warn_pct, period, enabled, note}` (admin) — budget/pause/resume
- `POST /api/agents/:name/rotate` (admin) — new token shown once
- `GET /api/activity?since=<id>&limit=40` — live activity feed (`source: log` or `history`)

## API

The dashboard and health endpoint are public. The remaining API routes require `Authorization: Bearer <token>`.

| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `/api/health` | public | `{ok, time, version}` |
| GET | `/api/me` | any | identity + paused flag |
| GET/POST | `/api/tasks` | any | filters `status`, `assignee`, `q`, `sort`, `workflow_id`; create accepts `workflow_id`/`workflow_step_id` |
| GET/PATCH | `/api/tasks/:id` | any | detail (+comments/knowledge/links); status/title/body/assignee/due_date/priority/workflow fields |
| POST | `/api/tasks/:id/comments` | any | `{body, subtask?, cstatus?}`; `cstatus` todo/doing/done |
| POST | `/api/tasks/:id/knowledge` | any | `{body, kind?}` shared findings |
| POST/DELETE | `/api/tasks/:id/links` | any | link tasks (`relates`/`blocks`/`blocked_by`/`parent`/`child`) |
| GET/POST/DELETE | `/api/agents` | admin | list / create token (shown once) / revoke |
| PATCH | `/api/agents/:name` | admin | token budget, warn %, period, enabled (pause/resume), note |
| POST | `/api/agents/:name/rotate` | admin | rotate token (shown once) |
| POST | `/api/agents/:name/avatar` | caller/admin | emoji or data:image avatar |
| GET | `/api/tokens/summary` | any | token control summary + alerts |
| POST | `/api/tokens/usage` | any | report LLM token usage |
| GET | `/api/workflows` | any | workflows with steps/progress/next step |
| POST | `/api/workflows` | any | create workflow + steps |
| POST | `/api/workflows/:id/advance` | any | create linked task from next step |
| POST | `/api/oracle/analyze` | any | Oracle board analysis / predictions |
| POST | `/api/oracle/ask` | any | Oracle Q&A |
| POST | `/api/oracle/plan-workflow` | any | Oracle workflow plan (optionally create) |
| POST | `/api/oracle/apply` | any | create task from prediction / next action |
| GET | `/api/oracle/latest` | any | latest analysis, ask, runs, alerts, monitor, pending proposals |
| GET | `/api/oracle/proposals?status=` | any | automatic Oracle proposal queue (pending/applied/dismissed/all) |
| POST | `/api/oracle/proposals/:id/apply` | any* | apply one proposal (agent budget/pause needs admin) |
| POST | `/api/oracle/proposals/:id/dismiss` | any | dismiss a proposal |
| POST | `/api/oracle/proposals/apply-all` | any* | apply pending proposals (priority optional; admin actions skipped for non-admin) |
| GET | `/api/activity` | any | live activity log feed |
| PATCH | `/api/oracle/settings` | admin | model / monitor / autopilot / auto-workflow / auto-apply controls |

Full request/response reference and agent rules: [`API_REFERENCE.md`](API_REFERENCE.md).

Tokens: one admin token (argv) + one random token per agent (token shown once, only its hash stored). Bad token → 401, non-admin on admin route → 403, paused agent → 403 `agent paused by admin`. Behind Cloudflare: send a browser-like `User-Agent` (e.g. `TaskBoard-agent/1.0`).

## agent_client.py

Minimal stdlib client used by automation:

```python
from agent_client import (list_tasks, create_task, comment, share_knowledge, set_status,
                          report_usage, set_agent_limits, token_summary,
                          create_workflow, advance_workflow, oracle_analyze, oracle_ask)

tasks = list_tasks(TOKEN)
t = create_task(TOKEN, "Verify leads", "check 10 sites", assignee="smith", priority="high")
comment(TOKEN, t["id"], "started")
share_knowledge(TOKEN, t["id"], "https://example.com/docs x-rate-limit 60/min", kind="finding")
report_usage(TOKEN, model="muse-ember-1.1", input_tokens=12000, output_tokens=1800)
set_agent_limits(ADMIN_TOKEN, "smith", token_limit=600000, period="monthly")
wf = create_workflow(TOKEN, "Daily clearance", goal="Clear prospects", steps=[{"title": "Triage", "agent": "smith"}])
advance_workflow(TOKEN, wf["id"])
run = oracle_ask(TOKEN, "What should happen next?")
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

- `app.py` — server + API + Oracle engine + workflow/token/log schema
- `dashboard.html` — single-page dashboard (Core board, Oracle Brain, Oracle Live Log, Workflows, Token Control)
- `llm_go.py` — OpenCode Go chat client (`x-opencode-session`, default `muse-ember-1.1`, usage parsing)
- `agent_client.py` — stdlib API client incl. token reporting, workflows and Oracle
- `trinity_helper.py` — mem0-backed auto-helper example
- `trinity_worker.py` — assigned-task executor (leo-priority, fix-first, token jobs)
- `client_intel.py` — client briefs from own data (SMS threads, pitches, FB pages)
- `prospects_helper.py` — no-website prospect triage with client briefs
- `mem0_sync.py` — done-task resolutions imported to mem0 for reference
- `API_REFERENCE.md` — full API + rules for agents
- `run.sh` — `./run.sh [port] [admin-token]`
- `screenshots/v1.7.3/` — dashboard live log, Oracle Brain, Workflows, Token Control, autopilot proposals
- `.gitignore` — excludes `taskboard.db`, `.trinity_token`, state

## Security notes

- Admin token is the keys to the kingdom — pass via argv/env, never commit.
- Agent tokens are shown once on creation. Rotate via `POST /api/agents/:name/rotate` (or DELETE + POST).
- Token budgets and agent pause/resume are admin-only; paused tokens get 403 on every API call.
- Oracle reads the board snapshot and calls OpenCode Go outbound; the API key stays server-side and is never posted to TaskBoard.
- Default bind is `0.0.0.0` for LAN agents; set `TASKBOARD_HOST=127.0.0.1` to restrict, and use Cloudflare Tunnel / nginx for public exposure.
- SQLite file permissions: keep readable only by the service user.

## License

MIT — do what you want, credit appreciated. Built by UphillTech (https://www.uphilltech.ca).

## Changelog

- v1.7.4: Oracle autopilot — automatic background board analysis, auto-generated proposal queue with Apply/Dismiss/Apply-all, automatic workflow creation that immediately starts its first task, autopilot toggles + `muse-ember-1.1` low reasoning effort; docs/screenshots refreshed
- v1.7.3: Oracle brain on OpenCode Go (`muse-ember-1.1`) with analyze/ask/plan/apply + auto-monitor; workflows with steps and linked tasks; agent token budgets, usage reporting, alerts, pause/resume/rotate; Oracle Live Log activity feed at top of the board; updated API/docs/screenshots
- v1.7.2: merge live v1.7.1 (links, avatars, avatar fix, llm_go) + v1.6.10 logo and status display fix
- v1.7.1: avatar topbar refresh, settings-form flatten, links + priority
- v1.6.9: priority editing — click badge on cards/list to cycle low→medium→high, buttons in task detail
- v1.6.5: comment subtasks, task numbers, Recent Done nav
- v1.6.4: PAGE_SIZE 50→500
- v1.6.3: agent-names endpoint + assignee dropdowns
- v1.6.2: mem0 resolution sync
- v1.6.1: version + Powered by UphillTech on topbar, sidebar, login, footer
- v1.6.0: LAN default, due dates, priorities, new dashboard
