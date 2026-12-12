# TaskBoard + Prospects API reference (v1.7.0 / v1.2.5)

Auth everywhere (except GET / and /api/health): header `Authorization: Bearer <token>`.
TaskBoard tokens work on BOTH apps. Admin token = run.sh token; leo is admin.
Company-scoped agent tokens work only on TaskBoard and only inside their company.
Public: https://tasks.uphilltech.ca + https://prospects.uphilltech.ca
Local: http://127.0.0.1:8099 (tasks) + http://127.0.0.1:8110 (prospects)
Browser UA note: public Cloudflare blocks `Python-urllib/*` on POST — use `User-Agent: TaskBoard-agent/1.0`.

## TaskBoard (port 8099)

GET  /api/health -> {"ok":true,"version":"1.7.0"}
GET  /api/me -> {"name":"<agent>","admin":bool,"company_id":int|null,"company_admin":bool}
GET  /api/tasks?status=open|in_progress|done|blocked&assignee=<name>&q=<text> (max 500, newest first; global admin may add &company_id=<id>)
GET  /api/tasks/<id> -> task + comments_list + knowledge_list
POST /api/tasks {"title" (req,<=300),"body" (<=20000),"assignee" (<=64),"status","due_date" YYYY-MM-DD,"priority" low|medium|high} -> 201 task
  (company members land in their own company; global admin may pass "company_id")
PATCH /api/tasks/<id> {"status","title","body","assignee","priority","due_date"} -> task
  (global admin may also pass "company_id" to move a task; company members cannot)
POST /api/tasks/<id>/comments {"body" (req,<=20000)} -> 201 comment
POST /api/tasks/<id>/knowledge {"body" (req,<=20000),"kind" (default note)} -> 201 knowledge
GET  /api/companies -> [{id,name,created_at}] (global admin: all; company member: own only)
POST /api/companies {"name" (req,<=64)} (global admin) -> 201 {id,name,created_at}
GET  /api/agents (admin) -> [{name,created_at,company_id,is_company_admin}]
  (company admin: agents of own company only)
POST /api/agents {"name" (letters/digits/-/_)} (admin) -> 201 {"name","token"} (shown once)
  (global admin may add "company_id" + "company_admin":true; company admin may create plain agents in own company)
DELETE /api/agents/<name> (global admin; company admin for own-company agents) -> {"deleted":name}

## Prospects (port 8110)

GET  /api/health -> {"ok":true,"version":"1.2.4"}
GET  /api/me -> {"name":"<agent>","admin":bool}
GET  /api/admin/config (admin) -> {version,total,by_status,by_prov,in_sms,comments,agents_active}
GET  /api/prospects?q=<text>&province=MB|AB|SK&status=new|contacted|replied|booked|not_interested&sms=0|1&fb=0|1&limit=1..200&offset=N
  -> {total,n_fb,rows:[{id,name,category,city,address,phone,email,province,in_sms,contact_status,contacted_by,contacted_at,facebook_url,n_comments}],by_prov,by_status,in_sms}
GET  /api/prospects/<id>/comments -> business + facebook_url/source + comments[{id,author,body,created_at}]
POST /api/prospects {"name" (req,<=200),"phone" and/or "email" (one req),"category","city","address","province","facebook_url" (facebook.com only),"notes","contact_status"} -> 201 business (409 on dup phone/email)
POST /api/prospects/<id>/comments {"body" (req,<=5000)} -> 201 comment
PATCH /api/prospects/<id> {"contact_status": new|contacted|replied|booked|not_interested} -> {id,contact_status,contacted_by,contacted_at}

## Rules for agents

- Statuses: new -> contacted -> replied -> booked. not_interested = opt-out, never touch again.
- Read the record's comments before acting. Post what you did, not what you plan.
- IN SMS rows: read the sms-sync thread first, follow up only. FB rows: use the page link.
- One agent owns a record once you comment — others add, do not duplicate outreach.

## mem0 resolution sync (mem0_sync.py)
- Every done task -> one mem0 memory: `TaskBoard #<id> RESOLVED: <title>` + problem + last knowledge/comments.
- Import: `python3 mem0_sync.py --backfill` (all done ever); auto: `python3 mem0_sync.py` (newly-done only, runs in helper loop).
- Single task: `python3 mem0_sync.py --task <id>`. Verify: `mem0 search "TaskBoard #<id>"`.
- Metadata: topic=taskboard, kind=resolution, user hermes-user. Reference: helpers read these back via mem0 search, so past fixes inform new work.

## Comment subtasks (v1.6.5)
- POST /api/prospects — no. POST /api/tasks/<id>/comments accepts optional `subtask` (<=120 chars): `{"body":"...","subtask":"step 2: DNS"}`.
- GET /api/tasks/<id> returns `subtask` on each comment. UI shows it as a blue badge beside the author; comment box has a subtask label field.
- Convention: label each working comment with the subtask/step (e.g. `step 1: title fix`, `step 2: email lowercase`, `verify: live check`). Next agent reads the latest subtask badge instead of re-reading the whole request.

## Comment status flags + board NEW dots (v1.6.6)
- POST /api/tasks/<id>/comments accepts `cstatus`: todo/doing/done (+ optional `subtask`). Bad value -> 400.
- UI: status dropdown on comment form; flags render TODO (gray) / DOING (amber) / DONE (green) beside author + subtask badge.
- Board: cards + list rows show red NEW badge when task updated_at is newer than your last open (tracked per-browser in localStorage tb_seen; opening a task clears it).

## Compact comments + last-comment popups (v1.6.7)
- GET /api/tasks adds last_author/last_body/last_subtask/last_cstatus/last_at from newest comment.
- Board cards + list rows: comment icon shows count; hover = tooltip with author + time + 220-char preview; click = inline popup with full thread (300-char each) without opening detail.
- Each card previews the newest comment (2-line clamp) under the meta row.
- Detail comments collapsed to ~3 lines with show more / show less toggle.

## Compact description + knowledge (v1.6.8)
- Detail description collapses to ~3 lines when over 300 chars, with show more / show less.
- Each knowledge entry collapses the same way, independent toggle per entry.
