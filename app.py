import os, re, time, uuid, math, json, urllib.request, urllib.parse, datetime as dt
from functools import wraps
from concurrent.futures import ThreadPoolExecutor
import jwt
from flask import Flask, request, jsonify, g, abort, send_from_directory
from werkzeug.exceptions import HTTPException
from flask_cors import CORS
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
import config
from db import q
import ai, trust, storage

app=Flask(__name__)
CORS(app,origins=config.ORIGINS or "*")
if config.PRODUCTION: app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1)
app.config["MAX_CONTENT_LENGTH"]=5*1024*1024+65536
UP=os.path.join(config.HERE,"uploads"); os.makedirs(UP,exist_ok=True)
KEY=config.JWT_SECRET
now=lambda: dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)

def fail(msg,code=400): abort(app.make_response((jsonify(error=msg),code)))
@app.errorhandler(413)
def big(e): return jsonify(error="File larger than 5 MB"),400

@app.errorhandler(Exception)
def crash(e):
    if isinstance(e,HTTPException): return e
    app.logger.exception("Request failed")
    return jsonify(error=f"Server error: {type(e).__name__}. See backend terminal."),500

@app.get("/uploads/<path:name>")
def uploaded(name): return send_from_directory(UP,name)

def auth(*roles):
    def deco(f):
        @wraps(f)
        def w(*a,**k):
            try: g.u=jwt.decode(request.headers.get("Authorization","")[7:],KEY,algorithms=["HS256"])
            except jwt.PyJWTError: fail("Login required",401)
            me=q("SELECT role,active,department_id FROM users WHERE id=%s",(g.u["sub"],),True)
            if not me or not me["active"]: fail("Login required",401)
            g.u["role"],g.u["department_id"]=me["role"],me["department_id"]
            if g.u["role"] not in roles: fail("Not allowed",403)
            return f(*a,**k)
        return w
    return deco

def save(field):
    f=request.files.get(field)
    if not f: fail("Photo required")
    head=f.stream.read(8); f.stream.seek(0)
    ext="jpg" if head[:3]==b"\xff\xd8\xff" else "png" if head==b"\x89PNG\r\n\x1a\n" else None
    if not ext: fail("Only jpg or png")
    name=f"{uuid.uuid4().hex}.{ext}"; f.save(os.path.join(UP,name))
    return os.path.join(UP,name)

def metres(a,b,c,d): return 111320*math.hypot(a-c,(b-d)*math.cos(math.radians(c)))

def area_name(lat,lng,lang):
    try:
        url="https://nominatim.openstreetmap.org/reverse?"+urllib.parse.urlencode({"format":"json","lat":lat,"lon":lng,"zoom":17,"accept-language":lang})
        with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"FixProof-hackathon"}),timeout=5) as r:
            return ", ".join(json.load(r)["display_name"].split(", ")[:3])
    except Exception: return ""

def view(c):
    c["upvotes"]=q("SELECT COUNT(*) AS n FROM upvotes WHERE complaint_id=%s",(c["id"],),True)["n"]
    n=q("SELECT name,mobile,email FROM users WHERE id=%s",(c["assigned_to"],),True)
    c["assignee"]=n
    c["reporter"]=q("SELECT name,mobile FROM users WHERE id=%s",(c["user_id"],),True)
    c.update(code=f"FP-{1000+c['id']}",assigned_name=n and n["name"],overdue=c["status"]!="Verified" and now()>c["due_at"],
             created_at=c["created_at"].isoformat()+"Z",due_at=c["due_at"].isoformat()+"Z",
             department_confirmed=bool(c["department_confirmed"]),
             citizen_confirmed=None if c["citizen_confirmed"] is None else bool(c["citizen_confirmed"]))
    return c

def get(cid):
    c=q("SELECT * FROM complaints WHERE id=%s AND NOT deleted",(cid,),True)
    if not c: fail("Not found",404)
    u=g.u
    if u["role"]!="admin" and int(u["sub"])!=c["user_id" if u["role"]=="user" else "assigned_to"]: fail("Not allowed",403)
    return c

def event(cid,name,note=""):
    last=q("SELECT hash FROM complaint_events WHERE complaint_id=%s ORDER BY id DESC LIMIT 1",(cid,),True)
    prev=last["hash"] if last else ""; t=now().isoformat()
    h=trust.chain(prev,f"{cid}|{name}|{g.u['sub']}|{note}|{t}")
    q("INSERT INTO complaint_events(complaint_id,event,actor_id,note,created_at,prev_hash,hash) VALUES(%s,%s,%s,%s,%s,%s,%s)",(cid,name,g.u["sub"],note,t,prev,h))
    print("LATEST HASH",cid,h)

def auto_assign(cid):
    """Gives a waiting complaint to the staff member of its department with the least open work."""
    c=q("SELECT department,status,assigned_to FROM complaints WHERE id=%s",(cid,),True)
    if c["status"]!="Pending" or c["assigned_to"]: return
    best=q("SELECT u.id,u.name,(SELECT COUNT(*) FROM complaints x WHERE x.assigned_to=u.id AND x.status<>'Verified' AND NOT x.deleted) AS load FROM users u JOIN departments d ON d.id=u.department_id WHERE u.role='serviceman' AND u.active AND d.name=%s ORDER BY 3,u.id LIMIT 1",(c["department"],),True)
    if not best: return
    q("UPDATE complaints SET assigned_to=%s,status='Assigned' WHERE id=%s",(best["id"],cid))
    event(cid,"Auto assigned",f"{c['department']}: {best['name']}")

def change(cid,name,note="",**cols):
    q(f"UPDATE complaints SET {','.join(k+'=%s' for k in cols)} WHERE id=%s",(*cols.values(),cid))
    event(cid,name,note)
    return jsonify(complaint=view(get(cid)))

hits={}
def limit(key,most=10,seconds=300):   # slows down password guessing
    t=time.time(); key=f"{request.remote_addr}|{key}"
    hits[key]=[x for x in hits.get(key,[]) if t-x<seconds]
    if len(hits[key])>=most: fail("Too many attempts. Try again in a few minutes",429)
    hits[key].append(t)

def body():
    d=request.get_json(silent=True)
    return d if isinstance(d,dict) else {}
def text(d,k): return str(d.get(k) or "").strip()

def person(d):
    name,mobile,email,password=text(d,"name"),text(d,"mobile"),text(d,"email").lower(),str(d.get("password") or "")
    if not 2<=len(name)<=80: fail("Enter your full name")
    if not re.fullmatch(r"[6-9]\d{9}",mobile): fail("Enter a valid 10 digit mobile number")
    if len(email)>120 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email): fail("Enter a valid email")
    if not 8<=len(password)<=128: fail("Password must be at least 8 characters")
    if q("SELECT id FROM users WHERE mobile=%s",(mobile,),True): fail("This mobile is already registered",409)
    if q("SELECT id FROM users WHERE email=%s",(email,),True): fail("This email is already registered",409)
    return name,mobile,email,generate_password_hash(password)

def session(u):
    t=jwt.encode({"sub":str(u["id"]),"role":u["role"],"exp":now().replace(tzinfo=dt.timezone.utc)+dt.timedelta(hours=12)},KEY,algorithm="HS256")
    return jsonify(token=t,user={k:u[k] for k in ("id","name","role")})

@app.get("/api/health")
def health(): q("SELECT 1 AS ok",one=True); return jsonify(ok=True)

@app.post("/api/auth/check")
def check():
    mobile=text(body(),"mobile")
    if not re.fullmatch(r"[6-9]\d{9}",mobile): fail("Enter a valid 10 digit mobile number")
    limit("check",30)
    return jsonify(exists=bool(q("SELECT id FROM users WHERE mobile=%s",(mobile,),True)))

@app.post("/api/auth/register")
def register():
    limit("register",5,3600)
    name,mobile,email,hashed=person(body())
    uid=q("INSERT INTO users(name,mobile,email,password_hash,role) VALUES(%s,%s,%s,%s,'user')",(name,mobile,email,hashed))
    return session({"id":uid,"name":name,"role":"user"})

@app.post("/api/auth/login")
def login():
    d=body(); mobile=text(d,"mobile"); limit("login"+mobile)
    u=q("SELECT * FROM users WHERE mobile=%s",(mobile,),True)
    if not u or not u["active"] or not check_password_hash(u["password_hash"],str(d.get("password") or "")): fail("Wrong mobile or password",401)
    hits.pop(f"{request.remote_addr}|login{mobile}",None)
    return session(u)

def departments(): return [r["name"] for r in q("SELECT name FROM departments WHERE active ORDER BY name")]

@app.get("/api/departments")
@auth("user","admin","serviceman")
def department_list():
    rows=q("SELECT id,name,active FROM departments ORDER BY name")
    return jsonify(items=[{**r,"active":bool(r["active"])} for r in rows if r["active"] or g.u["role"]=="admin"])

@app.post("/api/departments")
@auth("admin")
def department_add():
    name=text(body(),"name")
    if not 2<=len(name)<=40: fail("Department name must be 2 to 40 characters")
    if any(r["name"].lower()==name.lower() for r in q("SELECT name FROM departments")): fail("Department already exists",409)
    q("INSERT INTO departments(name) VALUES(%s)",(name,))
    return jsonify(ok=True)

@app.post("/api/departments/<int:did>/active")
@auth("admin")
def department_active(did):
    on=body().get("active") is True
    d=q("SELECT name FROM departments WHERE id=%s",(did,),True)
    if not d: fail("Not found",404)
    if not on:
        if q("SELECT id FROM users WHERE department_id=%s AND active",(did,),True): fail("Remove its staff first",409)
        if q("SELECT id FROM complaints WHERE department=%s AND status<>'Verified' AND NOT deleted",(d["name"],),True): fail("It still has open complaints",409)
        if len(departments())<2: fail("Keep at least one department",409)
    q("UPDATE departments SET active=%s WHERE id=%s",(on,did))
    return jsonify(ok=True)

@app.get("/api/servicemen")
@auth("admin")
def servicemen():
    return jsonify(items=q("SELECT u.id,u.name,u.mobile,u.email,u.department_id,d.name AS department FROM users u LEFT JOIN departments d ON d.id=u.department_id WHERE u.role='serviceman' AND u.active ORDER BY u.name"))

@app.post("/api/servicemen")
@auth("admin")
def serviceman_add():
    d=body()
    dep=q("SELECT id FROM departments WHERE id=%s AND active",(d.get("department_id") if isinstance(d.get("department_id"),int) else 0,),True)
    if not dep: fail("Choose a department")
    name,mobile,email,hashed=person(d)
    q("INSERT INTO users(name,mobile,email,password_hash,role,department_id) VALUES(%s,%s,%s,%s,'serviceman',%s)",(name,mobile,email,hashed,dep["id"]))
    for c in q("SELECT id FROM complaints WHERE status='Pending' AND assigned_to IS NULL AND NOT deleted ORDER BY id"): auto_assign(c["id"])
    return jsonify(ok=True)

@app.post("/api/servicemen/<int:uid>/remove")
@auth("admin")
def serviceman_remove(uid):
    if not q("SELECT id FROM users WHERE id=%s AND role='serviceman' AND active",(uid,),True): fail("Not found",404)
    q("UPDATE users SET active=%s WHERE id=%s",(False,uid))
    for c in q("SELECT id FROM complaints WHERE assigned_to=%s AND status IN ('Assigned','In Progress') AND NOT deleted",(uid,)):
        change(c["id"],"Staff removed",assigned_to=None,status="Pending")
        auto_assign(c["id"])
    return jsonify(ok=True)

@app.post("/api/complaints/<int:cid>/department")
@auth("admin")
def set_department(cid):
    c=get(cid); name=text(body(),"department")
    if c["status"] not in ("Pending","Assigned"): fail("Work has already started",409)
    if name not in departments(): fail("Choose a department")
    cols={"department":name,"department_confirmed":True}
    if name!=c["department"]: cols.update(assigned_to=None,status="Pending")
    change(cid,"Department confirmed",name,**cols)
    auto_assign(cid)
    return jsonify(complaint=view(get(cid)))

@app.post("/api/analyze")
@auth("user")
def analyze():
    path=save("photo")
    lang=request.form.get("lang","en")
    try: lat,lng=float(request.form["lat"]),float(request.form["lng"])
    except (KeyError,ValueError): lat=lng=None
    names=departments()
    with ThreadPoolExecutor() as pool:   # area lookup runs while AI reads the photo
        area=pool.submit(area_name,lat,lng,lang) if lat is not None else None
        r=ai.analyze_photo(path,{"hi":"Hindi","mr":"Marathi"}.get(lang,"English"),names)
    os.remove(path)
    r.update(area=area.result() if area else "",duplicate=None)
    if lat is None: return jsonify(r)
    if r["ai_ok"]:
        for c in q("SELECT id,lat,lng FROM complaints WHERE category=%s AND status<>'Verified' AND NOT deleted",(r["category"],)):
            if metres(lat,lng,c["lat"],c["lng"])<=100:
                r["duplicate"]={"id":c["id"],"code":f"FP-{1000+c['id']}"}; break
    return jsonify(r)

def coords():
    try: lat,lng=float(request.args["lat"]),float(request.args["lng"])
    except (KeyError,ValueError): return None
    return (lat,lng) if math.isfinite(lat) and math.isfinite(lng) else None

@app.get("/api/where")
@auth("user","admin","serviceman")
def where():
    at=coords()
    if not at: fail("Location required")
    return jsonify(area=area_name(*at,request.args.get("lang","en")))

@app.get("/api/nearby")
@auth("user","admin","serviceman")
def nearby():
    at=coords(); everything=g.u["role"]=="admin"   # admin sees every pin, others within 1 km
    if not at and not everything: fail("Location required")
    items,people=[],set()
    votes=q("SELECT complaint_id,user_id FROM upvotes")
    for c in q("SELECT id,user_id,category,severity,status,lat,lng FROM complaints WHERE NOT deleted"):
        near=bool(at) and metres(*at,c["lat"],c["lng"])<=1000
        mine=[v["user_id"] for v in votes if v["complaint_id"]==c["id"]]
        if near: people.update([c["user_id"],*mine])
        if near or everything:
            items.append({"code":f"FP-{1000+c['id']}","near":near,"upvotes":len(mine),**{k:c[k] for k in ("category","severity","status","lat","lng")}})
    return jsonify(items=items,people=len(people))

@app.post("/api/complaints/<int:cid>/upvote")
@auth("user")
def upvote(cid):
    if not q("SELECT id FROM complaints WHERE id=%s AND NOT deleted",(cid,),True): fail("Not found",404)
    q("INSERT INTO upvotes(complaint_id,user_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",(cid,g.u["sub"]))
    return jsonify(ok=True)

@app.get("/api/stats")
@auth("user","admin","serviceman")
def stats():
    return jsonify(q("SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE status='Verified') AS verified, COUNT(*) FILTER (WHERE status<>'Verified' AND due_at<%s) AS overdue FROM complaints WHERE NOT deleted",(now(),),True))

@app.post("/api/complaints/<int:cid>/capture-token")
@auth("serviceman")
def capture_token(cid):
    get(cid); t=uuid.uuid4().hex
    q("INSERT INTO capture_tokens(token,complaint_id,user_id,expires_at) VALUES(%s,%s,%s,%s)",(t,cid,g.u["sub"],now()+dt.timedelta(minutes=5)))
    return jsonify(token=t)

@app.post("/api/complaints")
@auth("user")
def create():
    f=request.form
    cat,sev=f.get("category"),f.get("severity")
    if cat not in ai.DEPT or sev not in ("High","Medium","Low"): fail("Choose category and severity")
    try: lat,lng=float(f["lat"]),float(f["lng"])
    except (KeyError,ValueError): fail("Location required")
    if not (-90<=lat<=90 and -180<=lng<=180): fail("Location required")
    names=departments()
    suggested=ai.pick(f.get("department"),cat,names)
    path=save("photo"); url=storage.upload(path); t=now()
    cid=q("INSERT INTO complaints(user_id,category,severity,department,ai_department,description,note,area,lat,lng,before_photo,status,created_at,due_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'Pending',%s,%s)",
          (g.u["sub"],cat,sev,suggested,suggested,f.get("description","")[:1000],f.get("note","")[:500],f.get("area","")[:120],lat,lng,url,t,t+dt.timedelta(hours={"High":24,"Medium":48,"Low":72}[sev])))
    q("INSERT INTO evidence_assets(complaint_id,sha256,dhash) VALUES(%s,%s,%s)",(cid,trust.sha256(path),trust.dhash(path) if trust.quality(path) else None))
    os.remove(path)
    event(cid,"Reported")
    auto_assign(cid)
    return jsonify(complaint=view(get(cid)))

@app.get("/api/complaints")
@app.get("/api/my-tasks")
@auth("user","admin","serviceman")
def listing():
    col={"user":"user_id","serviceman":"assigned_to"}.get(g.u["role"])
    rows=q(f"SELECT * FROM complaints WHERE {col}=%s AND NOT deleted ORDER BY id DESC",(g.u["sub"],)) if col else q("SELECT * FROM complaints WHERE NOT deleted ORDER BY id DESC")
    return jsonify(items=[view(c) for c in rows])

@app.post("/api/complaints/<int:cid>/delete")
@auth("admin")
def delete(cid):
    get(cid)
    q("UPDATE complaints SET deleted=%s WHERE id=%s",(True,cid))   # hidden for everyone, record kept for audit
    event(cid,"Deleted by admin",text(body(),"reason")[:300])
    return jsonify(ok=True)

@app.post("/api/complaints/<int:cid>/assign")
@auth("admin")
def assign(cid):
    c=get(cid)
    if c["status"] not in ("Pending","Assigned"): fail("Cannot assign now",409)
    if not c["department_confirmed"]: fail("Confirm the department first",409)
    s=body().get("serviceman_id")
    if not isinstance(s,int) or not q("SELECT u.id FROM users u JOIN departments d ON d.id=u.department_id WHERE u.id=%s AND u.role='serviceman' AND u.active AND d.name=%s",(s,c["department"]),True): fail("Choose staff from "+c["department"])
    return change(cid,"Assigned",assigned_to=s,status="Assigned")

@app.post("/api/complaints/<int:cid>/start")
@auth("serviceman")
def start(cid):
    if get(cid)["status"]!="Assigned": fail("Not in Assigned state",409)
    return change(cid,"Started",status="In Progress")

@app.post("/api/complaints/<int:cid>/verify")
@auth("serviceman")
def verify(cid):
    c=get(cid)
    if c["status"]!="In Progress": fail("Start the work first",409)
    path=save("after_photo")
    if not trust.quality(path): os.remove(path); fail("Photo too blurry/dark, retake")
    sha=trust.sha256(path)
    if q("SELECT id FROM evidence_assets WHERE sha256=%s",(sha,),True): os.remove(path); fail("Photo already used")
    before=os.path.join(UP,"before_"+c["before_photo"].split("?")[0].rsplit("/",1)[-1])
    storage.download(c["before_photo"],before)
    r=ai.verify_fix(before,path,c["category"]); verdict,reason=r["verdict"],r["reason"]
    dh=trust.dhash(path); flags=[]
    if verdict=="Verified" and not trust.same_place(before,path): flags.append("Background does not match")
    if any(trust.distance(dh,x["dhash"])<=4 for x in q("SELECT dhash FROM evidence_assets WHERE complaint_id<>%s AND dhash IS NOT NULL",(cid,))): flags.append("Similar to another complaint's photo")
    tok=q("SELECT id FROM capture_tokens WHERE token=%s AND complaint_id=%s AND user_id=%s AND NOT used AND expires_at>%s",(request.form.get("token",""),cid,g.u["sub"],now()),True)
    if tok: q("UPDATE capture_tokens SET used=TRUE WHERE id=%s",(tok["id"],))
    else: flags.append("Not a live capture")
    try:
        lat,lng,acc=(float(request.form[k]) for k in ("lat","lng","accuracy"))
        m=111320*math.hypot(lat-c["lat"],(lng-c["lng"])*math.cos(math.radians(c["lat"])))
        if m>100+acc: flags.append(f"GPS is {m:.0f} m away")
    except (KeyError,ValueError): flags.append("No GPS")
    if flags: verdict="Manual review"; reason+=" | "+"; ".join(flags)
    url=storage.upload(path); os.remove(path); os.remove(before)
    q("INSERT INTO evidence_assets(complaint_id,sha256,dhash) VALUES(%s,%s,%s)",(cid,sha,dh))
    status={"Verified":"Verified","Rejected":"In Progress","Manual review":"Manual Review"}[verdict]
    return change(cid,"AI "+verdict,reason,after_photo=url,status=status,verdict=verdict,reason=reason)

@app.post("/api/complaints/<int:cid>/review")
@auth("admin")
def review(cid):
    d=request.get_json(silent=True) or {}
    if get(cid)["status"]!="Manual Review": fail("Not in review",409)
    if d.get("decision") not in ("approve","reject") or not d.get("reason"): fail("Decision and reason required")
    return change(cid,"Admin "+d["decision"],d["reason"],status="Verified" if d["decision"]=="approve" else "In Progress")

@app.post("/api/complaints/<int:cid>/confirm")
@auth("user")
def confirm(cid):
    d=request.get_json(silent=True) or {}
    if get(cid)["status"]!="Verified": fail("Not verified yet",409)
    if d.get("fixed") is True: return change(cid,"Citizen confirmed",citizen_confirmed=True)
    if not d.get("reason"): fail("Reason required")
    return change(cid,"Citizen disputed",d["reason"],citizen_confirmed=False,status="Manual Review")

@app.get("/api/complaints/<int:cid>/timeline")
@auth("user","admin","serviceman")
def timeline(cid):
    get(cid); prev=""; ok=True
    rows=q("SELECT * FROM complaint_events WHERE complaint_id=%s ORDER BY id",(cid,))
    for e in rows:
        ok=ok and e["hash"]==trust.chain(prev,f"{cid}|{e['event']}|{e['actor_id']}|{e['note']}|{e['created_at']}")
        prev=e["hash"]
    return jsonify(events=rows,chain_ok=ok)

if __name__=="__main__":
    from waitress import serve
    host="0.0.0.0" if config.PRODUCTION else "127.0.0.1"
    port=int(os.getenv("PORT","8000"))
    print(f"FixProof API on http://{host}:{port}")
    serve(app,host=host,port=port)
