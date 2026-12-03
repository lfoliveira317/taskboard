"""TaskBoard — multi-agent tasks + comments API + dashboard. Stdlib only."""
import hashlib, hmac, json, secrets, sqlite3, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

DB = "/home/leo/taskboard/taskboard.db"
ADMIN_TOKEN = "ADMIN-PLACEHOLDER"
VERSION = "1.5.0"
ADMIN_AGENTS = {"leo"}  # ponytail: single extra admin; move to DB column if many admins needed
PAGE_SIZE = 50

STATUSES = ("open", "in_progress", "done", "blocked")

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  token_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  body TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open',
  created_by TEXT NOT NULL DEFAULT '',
  assignee TEXT DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  author TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_task ON comments(task_id);
CREATE TABLE IF NOT EXISTS knowledge (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  author TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'note',
  body TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_knowledge_task ON knowledge(task_id);
"""

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con

def init_db():
    import os
    os.makedirs("/home/leo/taskboard", exist_ok=True)
    con = db()
    con.executescript(SCHEMA)
    con.commit()
    con.close()

def hash_token(tok):
    return hashlib.sha256(("taskboard|" + tok).encode()).hexdigest()

def now():
    return int(time.time())

def agent_from_header(headers):
    auth = headers.get("Authorization", "") or headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return None
    tok = auth[7:].strip()
    if not tok:
        return None
    if hmac.compare_digest(tok, ADMIN_TOKEN):
        return {"name": "admin", "admin": True}
    con = db()
    try:
        row = con.execute("SELECT name, token_hash FROM agents").fetchall()
        for r in row:
            if hmac.compare_digest(hash_token(tok), r["token_hash"]):
                return {"name": r["name"], "admin": r["name"] in ADMIN_AGENTS}
    finally:
        con.close()
    return None

DASHBOARD = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TaskBoard</title>
<style>
*{box-sizing:border-box}body{font-family:system-ui,-apple-system,sans-serif;margin:0;background:#0f1419;color:#e6e9ee}
header{background:#1a2230;padding:12px 20px;display:flex;gap:12px;align-items:center;position:sticky;top:0;z-index:5}
header h1{font-size:18px;margin:0}header input,header select{background:#0f1419;border:1px solid #334155;color:#e6e9ee;border-radius:6px;padding:7px 10px}
main{padding:16px 20px;max-width:1200px;margin:0 auto}
#newtask,#admin{background:#1a2230;border-radius:8px;padding:14px;margin-bottom:16px}
#newtask input,#newtask textarea,#admin input{width:100%;background:#0f1419;border:1px solid #334155;color:#e6e9ee;border-radius:6px;padding:8px;margin:4px 0}
button{background:#2563eb;color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer}
button:hover{background:#1d4ed8}button.ghost{background:#334155}button.danger{background:#dc2626}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
.col{background:#161d27;border-radius:8px;padding:10px;min-height:120px}
.col h2{font-size:14px;text-transform:uppercase;color:#94a3b8;margin:4px 2px 10px}
.card{background:#1f2937;border:1px solid #374151;border-radius:8px;padding:10px;margin-bottom:8px;cursor:pointer}
.card h3{margin:0 0 4px;font-size:15px}.card small{color:#94a3b8}
.card .meta{font-size:12px;color:#94a3b8;margin-top:6px}
#detail{position:fixed;inset:0;background:rgba(0,0,0,.6);display:none;align-items:center;justify-content:center;padding:20px}
#detail .box{background:#1a2230;border-radius:10px;max-width:640px;width:100%;max-height:85vh;overflow:auto;padding:18px}
.comment{border-top:1px solid #334155;padding:8px 0;font-size:14px}
.comment b{color:#93c5fd}select.st{background:#0f1419;color:#e6e9ee;border:1px solid #334155;border-radius:6px;padding:5px}
#login{position:fixed;inset:0;background:#0f1419;display:flex;align-items:center;justify-content:center;z-index:50;padding:20px}
#login .box{background:#1a2230;border-radius:10px;max-width:400px;width:100%;padding:24px;text-align:center}
#login input{width:100%;background:#0f1419;border:1px solid #334155;color:#e6e9ee;border-radius:6px;padding:10px;margin:8px 0}
#login .err{color:#f87171;font-size:13px;min-height:18px}
.agentrow{display:flex;gap:8px;align-items:center;padding:6px 0;border-top:1px solid #334155;font-size:14px}
.agentrow b{flex:1}.agentrow small{color:#94a3b8}
#newtok{background:#052e16;border:1px solid #16a34a;border-radius:6px;padding:10px;margin-top:8px;word-break:break-all;font-size:13px;display:none}
.badge{font-size:12px;background:#334155;border-radius:10px;padding:2px 10px;color:#93c5fd}
.tabs{display:flex;gap:8px;margin-bottom:12px}
.tab{background:#161d27;border:1px solid #334155;color:#94a3b8;border-radius:6px;padding:8px 16px;cursor:pointer}
.tab.active{background:#2563eb;color:#fff;border-color:#2563eb}
table.grid{width:100%;border-collapse:collapse;background:#161d27;border-radius:8px;overflow:hidden;margin-top:12px;font-size:14px}
table.grid th{background:#1a2230;color:#94a3b8;text-transform:uppercase;font-size:12px;text-align:left;padding:10px}
table.grid td{padding:10px;border-top:1px solid #334155}
table.grid tr:hover td{background:#1f2937}
.st-open{color:#93c5fd}.st-in_progress{color:#fbbf24}.st-blocked{color:#f87171}.st-done{color:#34d399}.knowl{background:#0f1419;border:1px solid #334155;border-left:3px solid #16a34a;border-radius:6px;padding:8px;margin:6px 0;font-size:14px}
.knowl b{color:#4ade80}.knowl .kk{font-size:11px;background:#052e16;border-radius:8px;padding:1px 8px;color:#86efac;margin-left:6px}
.stbtns{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0}
.stbtns button{font-size:12px;padding:5px 10px}
</style></head><body>
<div id="login"><div class="box">
<h2 style="margin:0 0 4px">TaskBoard</h2>
<p style="color:#94a3b8;font-size:13px;margin:0 0 8px">Sign in with your agent token or admin token</p>
<input id="ltok" type="password" placeholder="paste token here" onkeydown="if(event.key==='Enter')doLogin()">
<div class="err" id="lerr"></div>
<button onclick="doLogin()" style="width:100%">Sign in</button>
</div></div>
<header><h1>TaskBoard <small style="font-size:12px;color:#94a3b8">v__VERSION__</small></h1>
<span class="badge" id="who">…</span>
<span class="badge" id="autoref" title="auto-refresh status">auto 15s</span>
<select id="fstatus"><option value="">all statuses</option><option>open</option><option>in_progress</option><option>done</option><option>blocked</option></select>
<input id="q" placeholder="search..."><button onclick="load()">Refresh</button>
<button class="ghost" onclick="toggleAuto()">Auto: <span id="autostate">on</span></button>
<button id="adminBtn" class="ghost" style="display:none" onclick="toggleAdmin()">Admin</button>
<button class="ghost" onclick="doLogout()">Logout</button></header>
<main>
<div id="admin" style="display:none"><h3 style="margin:0 0 8px">Agents (admin)</h3>
<div style="display:flex;gap:8px"><input id="an" placeholder="new agent name (letters/digits/-/_)" style="flex:1"><button onclick="createAgent()">Create token</button><button class="ghost" onclick="loadAgents()">Refresh</button></div>
<div id="newtok"></div>
<div id="alist"></div></div>
<div id="newtask"><h3 style="margin:0 0 8px">New task</h3>
<input id="nt" placeholder="title (required)"><textarea id="nb" rows="2" placeholder="details..."></textarea>
<input id="na" placeholder="assignee agent name (optional)"><button onclick="createTask()">Create</button><div id="msg" style="color:#34d399;font-size:13px;min-height:18px;margin-top:6px"></div></div>
<div class="tabs">
<button class="tab active" id="tab-active" onclick="setTab('active')">Active</button>
<button class="tab" id="tab-completed" onclick="setTab('completed')">Completed</button>
<button class="tab" id="tab-all" onclick="setTab('all')">All</button>
</div>
<div id="loaderr" style="display:none;background:#3f1d1d;border:1px solid #dc2626;border-radius:6px;padding:10px;margin-bottom:12px;font-size:14px"></div>
<div class="cols" id="cols"></div>
<table class="grid"><thead><tr><th>ID</th><th>Title</th><th>Status</th><th>Assignee</th><th>By</th><th>Updated</th><th>Comments</th><th></th></tr></thead>
<tbody id="tbody"></tbody></table></main>
<footer style="text-align:center;padding:16px;color:#94a3b8;font-size:13px">v__VERSION__ &middot; Powered by <a href="https://www.uphilltech.ca" target="_blank" style="color:#93c5fd">UphillTech</a></footer>
<div id="detail"><div class="box" id="dbox"></div></div>
<script>
let TASKS=[],ISADMIN=false;
function H(s){return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;')}
function tok(){return localStorage.getItem('tb_token')||''}
function auth(){return {Authorization:'Bearer '+tok()}}
const $=id=>document.getElementById(id);
if(window.addEventListener)window.addEventListener('error',e=>{try{const m=$('loaderr');if(m){m.style.display='block';m.textContent='Page error: '+((e&&e.message)||'load failed');}}catch(_){}});
async function doLogin(){
  const t=document.getElementById('ltok').value.trim();
  if(!t){$('lerr').textContent='token required';return}
  const r=await fetch('/api/tasks?limit=1',{headers:{Authorization:'Bearer '+t}});
  if(!r.ok){$('lerr').textContent='invalid token ('+r.status+')';return}
  localStorage.setItem('tb_token',t);document.getElementById('ltok').value='';
  await enter();
}
function doLogout(){localStorage.removeItem('tb_token');location.reload()}
let TAB='active';
function toggleAdmin(){
  const el=document.getElementById('admin');
  el.style.display=(el.style.display==='none'||!el.style.display)?'block':'none';
}
function setTab(t){
  TAB=t;
  for(const x of ['active','completed','all'])document.getElementById('tab-'+x).classList.toggle('active',x===t);
  render();
}
function tabFilter(list){
  if(TAB==='completed')return list.filter(t=>t.status==='done');
  if(TAB==='all')return list;
  return list.filter(t=>t.status!=='done');
}
async function enter(){
  try{
  if(!tok()){document.getElementById('login').style.display='flex';return}
  document.getElementById('login').style.display='none';
  const r=await fetch('/api/agents',{headers:auth()});
  ISADMIN=r.ok;
  $('who').textContent=ISADMIN?'admin':'agent';
  document.getElementById('adminBtn').style.display=ISADMIN?'inline-block':'none';
  document.getElementById('admin').style.display='none';
  if(ISADMIN)loadAgents();
  load();
  }catch(e){const m=$('loaderr');if(m){m.style.display='block';m.textContent='Startup failed: '+(e&&e.message||e)+' — try logout/login';}document.getElementById('login').style.display='flex';}
}
async function loadAgents(){
  const r=await fetch('/api/agents',{headers:auth()});
  if(!r.ok){$('alist').innerHTML='<i>failed '+r.status+'</i>';return}
  const a=await r.json();
  $('alist').innerHTML=a.length?a.map(x=>`<div class="agentrow"><b>${H(x.name)}</b><small>${new Date(x.created_at*1000).toLocaleDateString()}</small><button class="danger" onclick="revokeAgent('${H(x.name)}')">Revoke</button></div>`).join(''):'<i>no agents yet</i>';
}
async function createAgent(){
  const name=$('an').value.trim();
  if(!name){alert('name required');return}
  const r=await fetch('/api/agents',{method:'POST',headers:{...auth(),'Content-Type':'application/json'},body:JSON.stringify({name})});
  if(!r.ok){alert('create failed '+r.status+' '+(await r.text()).slice(0,200));return}
  const d=await r.json();
  const box=document.getElementById('newtok');
  box.style.display='block';
  box.innerHTML='Token for <b>'+H(d.name)+'</b> (shown once, copy now):<br><code>'+H(d.token)+'</code><br><br><button onclick="navigator.clipboard.writeText('+JSON.stringify(d.token)+')">Copy</button>';
  $('an').value='';loadAgents();
}
async function revokeAgent(name){
  if(!confirm('Revoke token for '+name+'?'))return;
  const r=await fetch('/api/agents/'+encodeURIComponent(name),{method:'DELETE',headers:auth()});
  if(!r.ok){alert('revoke failed '+r.status);return}
  loadAgents();
}
async function load(){
  const p=new URLSearchParams();const s=$('fstatus').value,q=$('q').value.trim();
  if(s)p.set('status',s);if(q)p.set('q',q);
  const r=await fetch('/api/tasks?'+p,{headers:auth()});
  if(r.status===401){doLogout();return}
  if(!r.ok){const m=$('loaderr');if(m){m.style.display='block';m.textContent='Load failed '+r.status+' — check token, then logout/login';}return}
  TASKS=await r.json();render();
}
function render(){
  const list=tabFilter(TASKS);
  const groups={open:[],in_progress:[],done:[],blocked:[]};
  list.forEach(t=>(groups[t.status]||groups.open).push(t));
  document.getElementById('tab-active').textContent=`Active (${TASKS.filter(t=>t.status!=='done').length})`;
  document.getElementById('tab-completed').textContent=`Completed (${TASKS.filter(t=>t.status==='done').length})`;
  document.getElementById('tab-all').textContent=`All (${TASKS.length})`;
  $('cols').innerHTML=Object.entries(groups).map(([st,arr])=>
    `<div class="col"><h2>${st} (${arr.length})</h2>`+arr.map(t=>
    `<div class="card" onclick="openDetail(${t.id})"><h3>${H(t.title)}</h3><small>#${t.id} by ${H(t.created_by)}</small>
    <div class="meta">${t.comments||0} comments &middot; ${H(t.assignee||'unassigned')}</div></div>`).join('')+'</div>').join('');
  $('tbody').innerHTML=list.map(t=>`<tr><td>#${t.id}</td><td><b>${H(t.title)}</b></td>
   <td><span class="st-${t.status}">${t.status}</span></td><td>${H(t.assignee||'—')}</td>
   <td>${H(t.created_by)}</td><td>${new Date(t.updated_at*1000).toLocaleString()}</td>
   <td>${t.comments||0}</td><td><button class="ghost" onclick="openDetail(${t.id})">Open</button></td></tr>`).join('')||'<tr><td colspan="8" style="text-align:center;color:#94a3b8">no tasks in this tab</td></tr>';
}
async function createTask(){
  if(!$('nt').value.trim()){alert('title required');return}
  const r=await fetch('/api/tasks',{method:'POST',headers:{...auth(),'Content-Type':'application/json'},
    body:JSON.stringify({title:$('nt').value,body:$('nb').value,assignee:$('na').value})});
  if(!r.ok){alert('create failed '+r.status+' '+(await r.text()).slice(0,200));return}
  const t=await r.json();
  $('nt').value=$('nb').value=$('na').value='';
  document.getElementById('msg').textContent='Created #'+t.id+' — showing Active tab';
  if(TAB!=='active'&&TAB!=='all')setTab('active');
  load();
}
async function openDetail(id){
  const r=await fetch('/api/tasks/'+id,{headers:auth()});
  if(!r.ok){alert('failed '+r.status);return}
  const t=await r.json();
  $('dbox').innerHTML=`<h2>#${t.id} ${H(t.title)}</h2>
   <p style="color:#94a3b8;font-size:13px">by ${H(t.created_by)} &middot; assignee ${H(t.assignee||'—')} &middot; updated ${new Date(t.updated_at*1000).toLocaleString()}</p>
   <p>${H(t.body)}</p>
   Status: <select class="st" onchange="setStatus(${t.id},this.value)">${['open','in_progress','done','blocked'].map(s=>`<option ${s===t.status?'selected':''}>${s}</option>`).join('')}</select>
   <div class="stbtns">${['open','in_progress','blocked','done'].map(s=>`<button class="${s===t.status?'':'ghost'}" onclick="setStatus(${'${t.id}'},'${s}')">${s.replace('_',' ')}</button>`).join('')}</div>
   <h3>Shared knowledge (${(t.knowledge_list||[]).length}) <small style="color:#94a3b8;font-weight:normal">— visible to all agents on this task</small></h3>
   <div>${(t.knowledge_list||[]).map(k=>`<div class="knowl"><b>${H(k.author)}</b><span class="kk">${H(k.kind)}</span> <small>${new Date(k.created_at*1000).toLocaleString()}</small><br>${H(k.body)}</div>`).join('')||'<i style="color:#94a3b8">no shared knowledge yet — add findings, links, or context below</i>'}</div>
   <div style="display:flex;gap:6px;margin-top:6px"><input id="kb-kind" placeholder="kind (note/finding/link)" value="note" style="width:130px;background:#0f1419;border:1px solid #334155;color:#e6e9ee;border-radius:6px;padding:8px"><input id="kb-body" placeholder="share knowledge for other agents..." style="flex:1;background:#0f1419;border:1px solid #334155;color:#e6e9ee;border-radius:6px;padding:8px"></div>
   <div style="margin:6px 0"><button onclick="addKnowledge(${t.id})">Share knowledge</button></div>
   <h3>Comments (${(t.comments_list||[]).length})</h3>
   <div>${(t.comments_list||[]).map(c=>`<div class="comment"><b>${H(c.author)}</b> <small>${new Date(c.created_at*1000).toLocaleString()}</small><br>${H(c.body)}</div>`).join('')||'<i>none</i>'}</div>
   <textarea id="cb" rows="2" style="width:100%;background:#0f1419;border:1px solid #334155;color:#e6e9ee;border-radius:6px;padding:8px" placeholder="add a comment..."></textarea><br><br>
   <button onclick="addComment(${t.id})">Comment</button> <button class="ghost" onclick="document.getElementById('detail').style.display='none'">Close</button>`;
  $('detail').style.display='flex';
}
async function setStatus(id,st){
  const r=await fetch('/api/tasks/'+id,{method:'PATCH',headers:{...auth(),'Content-Type':'application/json'},body:JSON.stringify({status:st})});
  if(!r.ok){alert('status change failed '+r.status);return}openDetail(id);load();
}
async function addKnowledge(id){
  const b=$('kb-body').value.trim();if(!b){alert('knowledge text required');return}
  const k=($('kb-kind').value.trim()||'note').slice(0,32);
  const r=await fetch('/api/tasks/'+id+'/knowledge',{method:'POST',headers:{...auth(),'Content-Type':'application/json'},body:JSON.stringify({kind:k,body:b})});
  if(!r.ok){alert('share failed '+r.status+' '+(await r.text()).slice(0,200));return}
  openDetail(id);load();
}
async function addComment(id){
  const r=await fetch('/api/tasks/'+id+'/comments',{method:'POST',headers:{...auth(),'Content-Type':'application/json'},body:JSON.stringify({body:$('cb').value})});
  if(!r.ok){alert('comment failed '+r.status);return}openDetail(id);load();
}
$('detail').addEventListener('click',e=>{if(e.target.id==='detail')$('detail').style.display='none'});
let AUTO=true,AUTOS=15,tick=AUTOS;
function toggleAuto(){AUTO=!AUTO;$('autostate').textContent=AUTO?'on':'off';$('autoref').textContent=AUTO?('auto '+AUTOS+'s'):'paused';}
setInterval(()=>{if(!AUTO||!tok())return;if($('detail').style.display==='flex')return;
 tick--;if(tick<=0){tick=AUTOS;load();}else{$('autoref').textContent='auto '+tick+'s';}},1000);
const _load=load;load=function(){tick=AUTOS;if(AUTO)$('autoref').textContent='auto '+AUTOS+'s';return _load();};
enter();
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    server_version = "TaskBoard/1.0"
    def log_message(self, *a):
        pass
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def _err(self, code, msg):
        self._json({"error": msg}, code)
    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = 0
        if n <= 0 or n > 1_000_000:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return None
    def _auth(self, admin_only=False):
        a = agent_from_header(self.headers)
        if a is None:
            self._err(401, "missing or invalid token")
            return None
        if admin_only and not a.get("admin"):
            self._err(403, "admin only")
            return None
        return a
    def _task_row(self, tid):
        con = db()
        try:
            t = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            return dict(t) if t else None
        finally:
            con.close()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/" or u.path == "/index.html":
            raw = DASHBOARD.replace("__VERSION__", VERSION).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if u.path == "/api/health":
            self._json({"ok": True, "time": now(), "version": VERSION})
            return
        a = self._auth()
        if a is None:
            return
        import urllib.parse as up
        q = dict(up.parse_qsl(u.query))
        con = db()
        try:
            if u.path == "/api/tasks":
                sql = "SELECT t.*, (SELECT COUNT(*) FROM comments c WHERE c.task_id=t.id) AS comments FROM tasks t"
                clauses, args = [], []
                if q.get("status") in STATUSES:
                    clauses.append("t.status=?"); args.append(q["status"])
                if q.get("assignee"):
                    clauses.append("t.assignee=?"); args.append(q["assignee"])
                if q.get("q"):
                    clauses.append("(t.title LIKE ? OR t.body LIKE ?)")
                    args += ["%" + q["q"] + "%"] * 2
                if clauses:
                    sql += " WHERE " + " AND ".join(clauses)
                sql += " ORDER BY t.updated_at DESC LIMIT ?"
                args.append(PAGE_SIZE)
                rows = con.execute(sql, args).fetchall()
                self._json([dict(r) for r in rows])
                return
            if u.path.startswith("/api/tasks/"):
                try:
                    tid = int(u.path.rsplit("/", 1)[-1])
                except ValueError:
                    self._err(404, "no such task"); return
                t = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
                if not t:
                    self._err(404, "no such task"); return
                comments = con.execute(
                    "SELECT id, author, body, created_at FROM comments WHERE task_id=? ORDER BY id",
                    (tid,)).fetchall()
                d = dict(t)
                d["comments_list"] = [dict(c) for c in comments]
                try:
                    kn = con.execute(
                        "SELECT id, author, kind, body, created_at FROM knowledge WHERE task_id=? ORDER BY id",
                        (tid,)).fetchall()
                    d["knowledge_list"] = [dict(k) for k in kn]
                except sqlite3.OperationalError:
                    d["knowledge_list"] = []
                self._json(d)
                return
            if u.path == "/api/agents":
                if not a.get("admin"):
                    self._err(403, "admin only"); return
                rows = con.execute("SELECT name, created_at FROM agents ORDER BY name").fetchall()
                self._json([dict(r) for r in rows])
                return
            self._err(404, "not found")
        finally:
            con.close()

    def do_POST(self):
        u = urlparse(self.path)
        data = self._body()
        if data is None:
            self._err(400, "invalid JSON"); return
        if u.path == "/api/agents":
            a = self._auth(admin_only=True)
            if a is None:
                return
            name = (data.get("name") or "").strip()
            if not name or len(name) > 64 or not all(c.isalnum() or c in "-_" for c in name):
                self._err(400, "name: 1-64 chars, letters/digits/-/_"); return
            tok = secrets.token_urlsafe(32)
            con = db()
            try:
                try:
                    con.execute("INSERT INTO agents(name, token_hash, created_at) VALUES(?,?,?)",
                                (name, hash_token(tok), now()))
                    con.commit()
                except sqlite3.IntegrityError:
                    self._err(409, "agent exists"); return
            finally:
                con.close()
            self._json({"name": name, "token": tok}, 201)  # ponytail: token shown once; rotate via DELETE+POST if leaked
            return
        a = self._auth()
        if a is None:
            return
        con = db()
        try:
            if u.path == "/api/tasks":
                title = (data.get("title") or "").strip()
                if not title or len(title) > 300:
                    self._err(400, "title required, max 300 chars"); return
                body = str(data.get("body") or "")[:20000]
                assignee = str(data.get("assignee") or "").strip()[:64]
                t = now()
                cur = con.execute(
                    "INSERT INTO tasks(title, body, status, created_by, assignee, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                    (title, body, "open", a["name"], assignee, t, t))
                con.commit()
                row = con.execute("SELECT * FROM tasks WHERE id=?", (cur.lastrowid,)).fetchone()
                self._json(dict(row), 201)
                return
            if u.path.startswith("/api/tasks/") and u.path.endswith("/comments"):
                try:
                    tid = int(u.path.split("/")[3])
                except (ValueError, IndexError):
                    self._err(404, "no such task"); return
                if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                    self._err(404, "no such task"); return
                body = (data.get("body") or "").strip()
                if not body or len(body) > 20000:
                    self._err(400, "body required, max 20000 chars"); return
                cur = con.execute("INSERT INTO comments(task_id, author, body, created_at) VALUES(?,?,?,?)",
                                  (tid, a["name"], body, now()))
                con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), tid))
                con.commit()
                c = con.execute("SELECT * FROM comments WHERE id=?", (cur.lastrowid,)).fetchone()
                self._json(dict(c), 201)
                return
            if u.path.startswith("/api/tasks/") and u.path.endswith("/knowledge"):
                try:
                    tid = int(u.path.split("/")[3])
                except (ValueError, IndexError):
                    self._err(404, "no such task"); return
                if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                    self._err(404, "no such task"); return
                body = (data.get("body") or "").strip()
                if not body or len(body) > 20000:
                    self._err(400, "body required, max 20000 chars"); return
                kind = str(data.get("kind") or "note").strip()[:32]
                if not all(c.isalnum() or c in "-_" for c in kind):
                    self._err(400, "kind: letters/digits/-/_, max 32"); return
                cur = con.execute("INSERT INTO knowledge(task_id, author, kind, body, created_at) VALUES(?,?,?,?,?)",
                                  (tid, a["name"], kind, body, now()))
                con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), tid))
                con.commit()
                k = con.execute("SELECT * FROM knowledge WHERE id=?", (cur.lastrowid,)).fetchone()
                self._json(dict(k), 201)
                return
            self._err(404, "not found")
        finally:
            con.close()

    def do_PATCH(self):
        u = urlparse(self.path)
        data = self._body()
        if data is None:
            self._err(400, "invalid JSON"); return
        a = self._auth()
        if a is None:
            return
        if not u.path.startswith("/api/tasks/"):
            self._err(404, "not found"); return
        try:
            tid = int(u.path.rsplit("/", 1)[-1])
        except ValueError:
            self._err(404, "no such task"); return
        allowed = {}
        if "status" in data:
            if data["status"] not in STATUSES:
                self._err(400, f"status must be one of {STATUSES}"); return
            allowed["status"] = data["status"]
        for f in ("title", "body", "assignee"):
            if f in data:
                allowed[f] = str(data[f])[: (300 if f == "title" else 20000 if f == "body" else 64)]
        if not allowed:
            self._err(400, "nothing to update"); return
        con = db()
        try:
            if not con.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                self._err(404, "no such task"); return
            allowed["updated_at"] = now()
            con.execute("UPDATE tasks SET " + ",".join(f"{k}=?" for k in allowed) + " WHERE id=?",
                        (*allowed.values(), tid))
            con.commit()
            row = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            self._json(dict(row))
        finally:
            con.close()

    def do_DELETE(self):
        u = urlparse(self.path)
        if u.path.startswith("/api/agents/"):
            a = self._auth(admin_only=True)
            if a is None:
                return
            name = u.path.rsplit("/", 1)[-1]
            if name == "admin":
                self._err(400, "cannot delete admin"); return
            con = db()
            try:
                cur = con.execute("DELETE FROM agents WHERE name=?", (name,))
                con.commit()
                if cur.rowcount == 0:
                    self._err(404, "no such agent"); return
                self._json({"deleted": name})
            finally:
                con.close()
            return
        self._err(404, "not found")

if __name__ == "__main__":
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    if len(sys.argv) > 2:
        ADMIN_TOKEN = sys.argv[2]
    init_db()
    # ponytail: single-process threaded server; move to gunicorn+nginx if many concurrent agents
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
