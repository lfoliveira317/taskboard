"""Client intel: builds prospect/tast briefs from OUR OWN data first, mem0 second.
Sources: prospects DB, mightytext SMS history, leads.db pitches, copilot FB jsons.
Stdlib only."""
import json, re, sqlite3, glob, os

TDB = "/home/leo/Documents/GitHub/local-business-finder/thompson-no-website/businesses.db"
SMS_DB = "/home/leo/mightytext-analyzer/mightytext.db"
LEADS_DB = "/home/leo/leads.db"
FB_DIR = "/home/leo/Documents/GitHub/copilot-find-new-clients"

def norm(p):
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else ""

def sms_history(phone_norm, limit=4):
    """Past SMS thread for this phone: what we pitched, how they replied, opt-out?"""
    if not phone_norm: return None
    try:
        c = sqlite3.connect(SMS_DB)
        c.row_factory = sqlite3.Row
        hit = None
        for r in c.execute("SELECT * FROM contacts"):
            if norm(r["phone"]) == phone_norm:
                hit = dict(r); break
        if not hit:
            c.close(); return None
        msgs = [dict(m) for m in c.execute(
            "SELECT direction,body,timestamp,sentiment FROM messages WHERE contact_id=? ORDER BY timestamp DESC LIMIT ?", (hit["id"], limit))]
        c.close()
        return {"name": hit["name"], "opted_out": bool(hit["opted_out"]), "opt_out_reason": hit["opt_out_reason"],
                "positive": bool(hit["positive_lead"]), "score": hit["lead_score"], "msgs": msgs}
    except Exception:
        return None

def lead_pitch(name):
    try:
        c = sqlite3.connect(LEADS_DB)
        rows = c.execute("SELECT business_name,phone,facebook_url,pitch_sent,pitch_date FROM leads WHERE business_name LIKE ? LIMIT 3", ("%" + name[:20] + "%",)).fetchall()
        c.close()
        return [dict(zip(["name","phone","fb","pitched","date"], r)) for r in rows]
    except Exception:
        return []

def fb_pages(name, city=""):
    out = []
    q = name.lower().split()
    if not q: return out
    try:
        for f in glob.glob(os.path.join(FB_DIR, "fb-*.json"))[:400]:
            fn = os.path.basename(f).lower()
            if city and city.lower().replace(" ", "") not in fn.replace(" ", "") and "manitoba" not in fn:
                pass
            try: d = json.load(open(f))
            except Exception: continue
            rows = d if isinstance(d, list) else d.get("businesses", d.get("data", []))
            if not isinstance(rows, list): continue
            for r in rows:
                if not isinstance(r, dict): continue
                rn = str(r.get("name", "")).lower()
                if q[0] in rn and (len(q) < 2 or q[1] in rn):
                    out.append({"name": r.get("name"), "url": r.get("facebookUrl") or r.get("facebook_url"), "file": os.path.basename(f)})
                    if len(out) >= 3: return out
    except Exception:
        pass
    return out

def prospect_brief(bid=None, row=None):
    """Full client brief for one prospect row: SMS thread, pitches, FB, status."""
    if row is None:
        c = sqlite3.connect(TDB); c.row_factory = sqlite3.Row
        row = dict(c.execute("SELECT * FROM businesses WHERE id=?", (bid,)).fetchone() or {})
        c.close()
    if not row: return "no such prospect"
    parts = [f"CLIENT: {row.get('name','')} — {row.get('category','')} in {row.get('city','')} ({row.get('province','')})",
             f"Contact: {row.get('phone','')} / {row.get('email','')}",
             f"Status: {row.get('contact_status','new')}" + (f" by {row.get('contacted_by')}" if row.get("contacted_by") else "")]
    if row.get("facebook_url"): parts.append(f"Facebook: {row['facebook_url']}")
    if row.get("notes"): parts.append(f"Notes: {row['notes'][:300]}")
    h = sms_history(row.get("phone_norm", ""))
    if h:
        parts.append(f"SMS HISTORY: contact {h['name']}, opted_out={h['opted_out']} ({h['opt_out_reason'] or 'n/a'}), positive={h['positive']} score={h['score']}")
        for m in h["msgs"]:
            import urllib.parse as _up
            try: b = _up.unquote_plus(m["body"] or "")
            except Exception: b = m["body"] or ""
            parts.append(f"  [{m['direction']} {m['timestamp']}] {b[:220]}")
        if h["opted_out"]: parts.append("DO NOT CONTACT — opted out.")
        elif any(m["direction"] == "incoming" for m in h["msgs"]): parts.append("They replied — read thread before re-pitching.")
        else: parts.append("Pitched, no reply yet — follow up, do not cold-pitch.")
    else:
        parts.append("No SMS history — fresh prospect.")
    pitches = lead_pitch(row.get("name", ""))
    if pitches:
        parts.append("Past pitches: " + "; ".join(f"{p['name']} (fb={bool(p['fb'])}, sent={p['pitched']})" for p in pitches))
    if not row.get("facebook_url"):
        fbs = fb_pages(row.get("name", ""), row.get("city", ""))
        if fbs: parts.append("Possible FB pages: " + "; ".join(f"{x['name']} {x['url']}" for x in fbs))
    return "\n".join(parts)[:3500]

def task_brief(title, body=""):
    """Client-focused mem0 query set for a task: who is the client, what was pitched, what worked."""
    import subprocess
    queries = [
        f"{title} {body}"[:300],
        f"client {title} website pitch SMS reply"[:200],
        "no website prospect outreach YES reply booked positive lead"[:200],
    ]
    hits = []
    for q in queries:
        try:
            out = subprocess.run(["/home/leo/.local/bin/mem0", "search", q, "-u", "hermes-user", "-k", "3", "-o", "json"],
                capture_output=True, text=True, timeout=30)
            d = json.loads(out.stdout or "[]")
            for m in d:
                t = m.get("memory", "")
                if t and t not in hits: hits.append(t)
        except Exception:
            pass
    return hits[:8]

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2 and sys.argv[1] == "prospect":
        print(prospect_brief(bid=int(sys.argv[2])))
    elif len(sys.argv) > 1:
        print(prospect_brief(bid=int(sys.argv[1])))
