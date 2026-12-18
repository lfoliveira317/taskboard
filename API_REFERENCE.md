# TaskBoard + Prospects API reference (v1.7.6 / v1.2.5)

Auth everywhere (except GET / and /api/health): header `Authorization: Bearer <token>`.
TaskBoard tokens work on BOTH apps. Admin token = run.sh token; leo and leo-phone are admin.
Public: https://tasks.uphilltech.ca + https://prospects.uphilltech.ca
Local: http://127.0.0.1:8099 (tasks) + http://127.0.0.1:8110 (prospects)
Browser UA note: public Cloudflare blocks `Python-urllib/*` on POST — use `User-Agent: TaskBoard-agent/1.0`.

## TaskBoard (port 8099)

GET  /api/health -> {"ok":true,"version":"1.7.6"}
GET  /api/me -> {"name":"<agent>","admin":bool}
GET  /api/tasks?status=open|in_progress|done|blocked&assignee=<name>&q=<text> (default max 500, newest first; add &all=1 to return every task — dashboard uses this for exact counts)
GET  /api/tasks/<id> -> task + comments_list + knowledge_list
POST /api/tasks {"title" (req,<=300),"body" (<=20000),"assignee" (<=64),"status","due_date" YYYY-MM-DD,"priority" low|medium|high} -> 201 task
PATCH /api/tasks/<id> {"status","title","body","assignee","priority","due_date"} -> task
POST /api/tasks/<id>/comments {"body" (req,<=20000)} -> 201 comment
POST /api/tasks/<id>/knowledge {"body" (req,<=20000),"kind" (default note)} -> 201 knowledge
GET  /api/agents (admin) -> [{name,created_at}]
POST /api/agents {"name" (letters/digits/-/_)} (admin) -> 201 {"name","token"} (shown once)
DELETE /api/agents/<name> (admin) -> {"deleted":name}

## MCP endpoint (v1.7.5) — for MyCo and other MCP clients

POST /mcp — stateless JSON-RPC 2.0 over HTTP. Same Bearer auth as /api (401 without a token).
No SSE stream / GET stream: one POST per request (notifications -> 202, batches supported).
Methods: initialize, notifications/initialized, ping, tools/list, tools/call.
Tools (wrap the REST endpoints above; tool errors return isError=true, not JSON-RPC errors):
- list_tasks {status?, assignee?, q?} -> [task summaries]
- create_task {title (req), body?, assignee?, status?, priority?, due_date?} -> task
- update_task {id (req), title?, body?, assignee?, status?, priority?, due_date?} -> task summary
- add_comment {task_id (req), body (req), subtask?, cstatus?} -> comment
Connect a client (e.g. MyCo Connectors -> Tools -> Add custom MCP) with:
URL https://tasks.uphilltech.ca/mcp and header `Authorization: Bearer <agent-token>`
(transport: streamable HTTP / remote MCP, stateless mode). Create a dedicated agent token
first (admin: POST /api/agents {"name":"myco"}) and paste that token in the client — never
post a token on the board. Python helpers: agent_client.mcp_list_tools / mcp_tool / mcp_create_task / mcp_update_task / mcp_add_comment.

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

## Oracle brain, workflows & agent-token control (v1.7.3)

Oracle is the board's operational brain, powered by OpenCode Go (default model muse-ember-1.1,
overridable with PATCH /api/oracle/settings {"model":"..."} or env OPENCODE_GO_API_KEY / OPENCODE_GO_BASE_URL).
Oracle reads a compact snapshot of tasks, agents, token budgets, workflows, alerts and recent comments,
then predicts next steps, gives directions and recommends token optimizations. Oracle's own token spend
is tracked under agent "oracle" and visible in Token Control.

Tokens / budgets (any authenticated agent can read; admin controls mutations):
GET   /api/tokens/summary -> {time, agents:[{name,enabled,is_agent,token_limit,warn_pct,period,used,input,
      output,cache,reasoning,calls,last_used_at,burn_1h,last_24h,pct,remaining,status,by_model,eta_minutes}],
      totals:{agents,used,limit,remaining,burn_1h,last_24h,calls}, alerts:[...]}
      status: unlimited (no limit) | ok | warning (>=warn_pct) | critical (>=95%) | exhausted (>=100%) | paused
POST  /api/tokens/usage {"model","input_tokens","output_tokens","cache_tokens","reasoning_tokens","total_tokens",
      "note","agent"?} -> 201 {recorded, agent, alerts}. Self-reports as caller; admin may pass "agent".
      total_tokens defaults to input+output. Crossing warning/critical/exhausted creates an alert and can
      automatically trigger an Oracle optimization run.
POST  /api/tokens/ack {"id"} or {"all":true} -> {"ok":true} dismiss alert(s).
PATCH /api/agents/<name> (admin) {"token_limit","warn_pct","period","enabled","note"} -> {agent, alerts}
      period: all|daily|weekly|monthly, token_limit 0 = unlimited, enabled=false pauses that agent's token.
POST  /api/agents/<name>/rotate (admin) -> 201 {"name","token"} (new token shown once; old token stops working).

Workflows (ordered steps the board executes; tasks can be linked to a workflow/step):
GET   /api/workflows -> list with steps, progress{done,total,pct}, next_step, tasks_count
POST  /api/workflows {"name","goal","description","steps":[{"title","description","agent"}]} -> 201 workflow
GET   /api/workflows/<id> -> workflow detail (steps include task_title/task_status/task_assignee)
PATCH /api/workflows/<id> {"name","goal","description","status"} (active|paused|done)
POST  /api/workflows/<id>/steps {"title","description","agent","position"?} -> 201 {step, workflow}
PATCH /api/workflows/<id>/steps/<sid> {"title","description","agent","status","task_id","position"}
      status: pending|active|done|blocked. Setting task_id links the task to the workflow/step.
DELETE /api/workflows/<id> (admin); DELETE /api/workflows/<id>/steps/<sid>
POST  /api/workflows/<id>/advance {"step_id"?,"assignee"?} -> 201 {workflow, step, task}
      Picks the next pending/active step (or step_id), creates a high-priority task assigned to the step's
      agent, links it, and marks the step active. Completing a linked task (PATCH status=done) marks the
      step done and activates the next step; when all steps are done the workflow becomes done.
Tasks: POST /api/tasks and PATCH /api/tasks/<id> accept optional workflow_id + workflow_step_id.
GET /api/tasks supports &workflow_id=<id>.

Oracle:
POST  /api/oracle/analyze {"focus"?:"operations|tokens|workflow:<id>|...","question"?} -> 201 run
      {id,kind,model,result:{headline,summary,health,predictions,directions,token_optimization,risks,next_actions},
       input_tokens,output_tokens,total_tokens,duration_ms,created_at,...}
POST  /api/oracle/ask {"question"} -> 201 run (result.answer + directions/predictions/token_optimization).
POST  /api/oracle/plan-workflow {"name","goal","context"?,"create"?} -> 201 {run, workflow, draft}
      create=true creates the workflow and steps from Oracle's plan.
POST  /api/oracle/apply {"run_id","item_type":"next_action|prediction","index"} -> 201 {task,...}
      Creates a board task from an Oracle prediction / next action.
GET   /api/oracle/latest -> {analyze, ask, runs, alerts, monitor{model,monitor_enabled,monitor_interval,
      min_interval,recheck,last_run_id,last_check_at}, model}
GET   /api/oracle/runs?limit=20 -> recent run summaries
GET   /api/oracle/status -> oracle settings
PATCH /api/oracle/settings (admin) {"model","monitor_enabled","monitor_interval","oracle_min_interval","oracle_recheck"}

Auto-monitor: background thread checks every monitor_interval (default 180s). It runs Oracle automatically
when token alerts appear, when board state changes, or after the recheck interval (default 3600s), rate-limited
by min_interval (default 300s). Disable with PATCH /api/oracle/settings {"monitor_enabled":false}.
Agents should report LLM usage via agent_client.report_usage(token, ...) after meaningful model calls so
Token Control, alerts and Oracle stay accurate.

## Live activity log (v1.7.3)
GET /api/activity?since=<id>&limit=40 (any token) -> {events:[{id,actor,kind,action,summary,detail,task_id,
      workflow_id,agent,created_at}], latest_id, source}
      Poll with since=<last latest_id> for new events; kind: task/comment/knowledge/workflow/token/oracle/agent/system.
      Every mutation logs an event (task create/update/status/assign/priority, comments, knowledge, workflow create/
      step/advance/update/delete, agent create/rotate/limit/pause/revoke, token usage + alerts, Oracle runs/settings).
      Before any log rows exist, source="history" serves recent tasks/comments/Oracle runs from existing data.
      Dashboard: Oracle Live Log strip at the top of the board polls every 3.5s with Pause/Resume and Expand.

## Oracle autopilot: automatic analysis, proposals & workflows (v1.7.4)

Oracle autopilot (enabled by default) runs automatic board analyses in the background and turns each run into
a concrete action plan instead of only displaying text:
- Automatic analysis: background monitor wakes shortly after startup and then polls on monitor_interval (default
  180s). It re-analyzes when token alerts exist, board state changes, on the recheck interval (default 1800s), or
  on the first run; rate-limited by min_interval (default 600s). Manual Analyze also runs the autopilot pipeline.
- Automatic proposals: each run's `proposals` list becomes pending rows in a review queue (max 30 pending).
  Supported actions: create_task, assign_task, set_priority, set_status, pause_agent, resume_agent, set_budget,
  add_comment, add_knowledge. Duplicate/no-op proposals are skipped (12h dedupe bucket + state checks).
  Proposal queue is returned in GET /api/oracle/latest `proposals` and applied/dismissed via the endpoints below.
- Automatic workflows: each run's `workflows` list creates workflows (created_by=oracle-autopilot) that are
  immediately started — `advance` creates the first step task and links it so results start ASAP. Duplicate
  names/goals and existing active workflows are skipped; max 2 created per run and max 6 active workflows.
- Autopilot metadata is stored under result.autopilot on the run: proposals_created, auto_created_workflows,
  auto_applied, at. Live log records proposal created/applied/dismissed and workflow autopilot events.

Proposals API (any token; agent budget/pause actions require admin):
GET   /api/oracle/proposals?status=pending|applied|dismissed|all&limit=50
POST  /api/oracle/proposals/<id>/apply   -> applies one pending proposal, returns proposal with result
      (403 for pause_agent/resume_agent/set_budget when caller is not admin)
POST  /api/oracle/proposals/<id>/dismiss -> marks proposal dismissed
POST  /api/oracle/proposals/apply-all {"priority":"high|medium|low" optional} -> applies pending proposals
      (admin-only actions are skipped for non-admin callers and reported in skipped)

Settings PATCH /api/oracle/settings (admin) also accepts booleans:
  autopilot_enabled (default true), auto_workflows (default true), auto_apply (default false).
  When auto_apply is true, newly created proposals are applied automatically by oracle-autopilot.
  Defaults: monitor_interval=180, oracle_min_interval=600, oracle_recheck=1800. Set TASKBOARD_ORACLE_EFFORT
  (default low) to control muse-ember reasoning effort so Oracle returns complete JSON inside max_tokens.

Autopilot journal example: POST /api/oracle/analyze returns run.result.autopilot with
  {"proposals_created":[{id,action,title,priority}], "auto_created_workflows":[{id,name,goal,steps,task_id,first_step,agent}],
   "auto_applied":[...], "at": timestamp}.
