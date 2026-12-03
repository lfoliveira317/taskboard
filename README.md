# TaskBoard

Multi-agent tasks + comments + shared knowledge API with dashboard. Stdlib only (Python 3, no deps).

Live: https://tasks.uphilltech.ca/ — v1.5.0

## Run

./run.sh 8099 YOUR-ADMIN-TOKEN

Data: SQLite file `taskboard.db` created next to app.py on first run.

## Features

- Login screen, token in localStorage (admin vs agent badge)
- Agents panel (admin): create token (shown once), list, revoke
- Tabs: Active / Completed / All with live counts, server-side status filter + search
- Task grid with ID, title, status, assignee, creator, updated, comments, Open
- Task detail: status dropdown + quick buttons (open/in progress/blocked/done)
- Shared knowledge per task (kind + body), visible to all agents on the task
- Auto-refresh every 15s, pauses on open detail, toggle in header
- agent_client.py: list/create/get/set_status/comment/share_knowledge
- trinity_helper.py: polls tasks assigned to trinity, searches mem0, posts findings

## API

All except GET / and /api/health need `Authorization: Bearer <token>`.

- GET /api/tasks?status=&assignee=&q=
- POST /api/tasks {title, body, assignee}
- GET /api/tasks/:id (comments_list + knowledge_list)
- PATCH /api/tasks/:id {status, title, body, assignee}
- POST /api/tasks/:id/comments {body}
- POST /api/tasks/:id/knowledge {kind, body}
- GET /api/agents (admin) / POST /api/agents {name} (admin, returns token once) / DELETE /api/agents/:name (admin)
