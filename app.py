import os, secrets, sqlite3, time
from flask import Flask, request, jsonify

app = Flask(__name__)

# ============ YOUR SETTINGS ============
PARENT_PASSWORD = "FamilySafe@2026"
FIXED_API_KEY = "fs_NIu-wZM4EBh9XA6MRngGp4KT1i9SV3dV"
# =======================================

DB = "family.db"
PORT = int(os.environ.get("PORT", 10000))

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c

with db() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS devices(
        device_id TEXT PRIMARY KEY, name TEXT, lat REAL, lng REAL,
        battery INTEGER, charging INTEGER, accuracy REAL, last_seen INT
    );
    """)

def current_api_key():
    return FIXED_API_KEY

def api_ok():
    return secrets.compare_digest(request.headers.get("X-API-Key", ""), FIXED_API_KEY)

def parent_ok():
    return secrets.compare_digest(request.headers.get("X-Parent-Password", ""), PARENT_PASSWORD)

def get_devices():
    with db() as c:
        rows = c.execute("SELECT * FROM devices ORDER BY last_seen DESC").fetchall()
    now = int(time.time())
    out = []
    for r in rows:
        out.append({
            "device_id": r["device_id"], "name": r["name"],
            "lat": r["lat"], "lng": r["lng"],
            "battery": r["battery"], "charging": bool(r["charging"]),
            "accuracy": r["accuracy"],
            "seconds_ago": now - r["last_seen"],
        })
    return out

@app.get("/health")
def health():
    return jsonify(status="ok")

# ---------- Device pushes its own location/battery ----------
@app.post("/device/update")
def device_update():
    if not api_ok(): return jsonify(error="invalid api key"), 401
    d = request.get_json(force=True)
    with db() as c:
        c.execute("""INSERT INTO devices(device_id,name,lat,lng,battery,charging,accuracy,last_seen)
                     VALUES(?,?,?,?,?,?,?,?)
                     ON CONFLICT(device_id) DO UPDATE SET
                     name=excluded.name, lat=excluded.lat, lng=excluded.lng,
                     battery=excluded.battery, charging=excluded.charging,
                     accuracy=excluded.accuracy, last_seen=excluded.last_seen""",
                  (d["device_id"], d.get("name", "Unknown"), d.get("lat"), d.get("lng"),
                   d.get("battery"), int(d.get("charging", False)), d.get("accuracy"),
                   int(time.time())))
    return jsonify(status="ok")

# ---------- API: list devices directly ----------
@app.get("/api/devices")
def api_devices():
    if not parent_ok(): return jsonify(error="wrong password"), 401
    devs = get_devices()
    return jsonify(devices=devs, total=len(devs))

# ---------- API key view (fixed, read-only) ----------
@app.get("/admin/key/current")
def admin_key_current():
    if not parent_ok(): return jsonify(error="wrong password"), 401
    return jsonify(api_key=FIXED_API_KEY)

@app.get("/admin")
def admin_page():
    return """<meta name=viewport content="width=device-width,initial-scale=1">
<body style="font-family:sans-serif;padding:16px;background:#111;color:#fff">
<h3>Family Safety - API Key</h3>
<input id=p type=password placeholder="Parent password" style="width:100%;padding:10px"><br><br>
<button onclick="view_()" style="padding:12px">View Current Key</button>
<pre id=o style="white-space:pre-wrap;word-break:break-all"></pre>
<script>
async function view_(){
 const r=await fetch('/admin/key/current',{headers:{'X-Parent-Password':p.value}});
 o.textContent=JSON.stringify(await r.json());
}
</script>"""

# ---------- Parent dashboard (simple list + tap for location) ----------
@app.get("/dashboard/data")
def dashboard_data():
    if not parent_ok(): return jsonify(error="wrong password"), 401
    return jsonify(devices=get_devices())

@app.get("/dashboard")
def dashboard_page():
    return r"""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Family Safety Dashboard</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.js"></script>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<style>
:root{color-scheme:dark;--bg:#0a0a0f;--card:#16161f;--line:#262633;--txt:#f2f2f5;--dim:#8a8a99;--accent:#34d399;--warn:#fbbf24;--bad:#f87171;--blue:#3b82f6}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--txt);font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;min-height:100%}
#login{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:100vh;padding:20px;gap:14px}
#login h2{letter-spacing:2px;margin-bottom:4px}
#login .sub{color:var(--dim);font-size:13px;margin-top:-8px}
input{padding:14px;width:260px;max-width:80vw;border-radius:12px;border:1px solid var(--line);background:#111118;color:#fff;font-size:15px}
button{padding:14px 22px;border-radius:12px;border:0;background:var(--accent);color:#07140f;font-weight:700;cursor:pointer;font-size:14px}
#app{display:none}
#top{padding:16px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center;position:sticky;top:0;background:var(--bg);z-index:10}
#top h3{margin:0;letter-spacing:1px}
#back{display:none;background:var(--card);color:var(--txt);border:1px solid var(--line);padding:10px 14px}
#list{padding:12px}
.row{display:flex;align-items:center;justify-content:space-between;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:10px;cursor:pointer}
.row:active{transform:scale(.98)}
.nm{font-weight:700;font-size:16px}
.sub2{color:var(--dim);font-size:12px;margin-top:3px}
.bat{font-weight:800;font-size:16px}
.bat.ok{color:var(--accent)}.bat.warn{color:var(--warn)}.bat.bad{color:var(--bad)}
#mapview{display:none}
#map{height:62vh;width:100%}
#detail{padding:16px}
.actions{display:flex;gap:10px;margin-top:14px;flex-wrap:wrap}
.actions a,.actions button{flex:1;min-width:140px;text-align:center;padding:14px;border-radius:12px;text-decoration:none;font-weight:700;font-size:14px;border:0}
.a-dir{background:var(--blue);color:#fff}
.a-share{background:var(--card);color:var(--txt);border:1px solid var(--line)}
.meta{color:var(--dim);font-size:13px;margin-top:10px;line-height:1.8}
.empty{padding:60px 20px;text-align:center;color:var(--dim)}
</style></head><body>

<div id="login">
<h2>FAMILY SAFETY</h2>
<div class="sub">Parent Dashboard</div>
<input id="pw" type="password" placeholder="Parent password">
<button onclick="login()">Login</button>
</div>

<div id="app">
  <div id="top">
    <h3 id="title">DEVICES</h3>
    <button id="back" onclick="showList()">&larr; Back</button>
  </div>
  <div id="list"></div>
  <div id="mapview">
    <div id="map"></div>
    <div id="detail"></div>
  </div>
</div>

<script>
let pw="", devices=[], map=null, marker=null, followId=null, followTimer=null, listTimer=null;

function login(){
 pw=document.getElementById('pw').value;
 document.getElementById('login').style.display='none';
 document.getElementById('app').style.display='block';
 loadList();
 listTimer=setInterval(()=>{ if(!followId) loadList(); },8000);
}

function batClass(b){ if(b==null) return ''; if(b>=50) return 'ok'; if(b>=20) return 'warn'; return 'bad'; }
function ageClass(sec){ if(sec<150) return 'ok'; if(sec<900) return 'warn'; return 'bad'; }
function fmtAge(sec){ const m=Math.floor(sec/60); if(m<1) return 'just now'; return m+' min ago'; }

async function loadList(){
 const r=await fetch('/dashboard/data',{headers:{'X-Parent-Password':pw}});
 const j=await r.json();
 if(j.error){alert(j.error);location.reload();return}
 devices=j.devices;
 const list=document.getElementById('list');
 if(!devices.length){ list.innerHTML='<div class="empty">No devices yet.<br>Install the app on a child device to see it here.</div>'; return; }
 list.innerHTML='';
 devices.forEach(d=>{
  const el=document.createElement('div');
  el.className='row';
  el.onclick=()=>openDevice(d.device_id);
  el.innerHTML=`<div><div class="nm">${d.name}</div><div class="sub2">${fmtAge(d.seconds_ago)}</div></div>
   <div class="bat ${batClass(d.battery)}">${d.battery!=null?d.battery+'%':'-'}${d.charging?' &#9889;':''}</div>`;
  list.appendChild(el);
 });
}

function showList(){
 followId=null;
 if(followTimer){clearInterval(followTimer);followTimer=null}
 document.getElementById('mapview').style.display='none';
 document.getElementById('list').style.display='block';
 document.getElementById('back').style.display='none';
 document.getElementById('title').textContent='DEVICES';
 loadList();
}

function openDevice(id){
 followId=id;
 document.getElementById('list').style.display='none';
 document.getElementById('mapview').style.display='block';
 document.getElementById('back').style.display='inline-block';
 document.getElementById('detail').innerHTML='<div class="meta">Loading location...</div>';
 if(!map){
  map=L.map('map').setView([20.5,78.9],5);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'&copy; OpenStreetMap'}).addTo(map);
 }
 renderDevice(true);
 followTimer=setInterval(()=>renderDevice(false),6000);
}

async function renderDevice(firstTime){
 const r=await fetch('/dashboard/data',{headers:{'X-Parent-Password':pw}});
 const j=await r.json();
 if(j.error) return;
 devices=j.devices;
 const d=devices.find(x=>x.device_id===followId);
 if(!d) return;
 document.getElementById('title').textContent=d.name;
 if(d.lat && d.lng){
  const ll=[d.lat,d.lng];
  if(!marker){ marker=L.marker(ll).addTo(map); }
  else { marker.setLatLng(ll); }
  if(firstTime || !map._zoomed){ map.setView(ll,16); map._zoomed=true; }
  else { map.panTo(ll); }
 }
 const bc=batClass(d.battery), ac=ageClass(d.seconds_ago);
 const dirUrl = d.lat ? `https://www.google.com/maps/dir/?api=1&destination=${d.lat},${d.lng}` : '#';
 const shareUrl = d.lat ? `https://www.google.com/maps?q=${d.lat},${d.lng}` : '#';
 document.getElementById('detail').innerHTML = `
  <div class="meta">
   &#128267; Battery: <b class="${bc}">${d.battery!=null?d.battery+'%':'-'}</b> ${d.charging?'(charging)':''}<br>
   &#9201; Last update: <b class="${ac}">${fmtAge(d.seconds_ago)}</b><br>
   &#128205; ${d.lat?d.lat.toFixed(5)+', '+d.lng.toFixed(5):'No location yet'}
  </div>
  <div class="actions">
   <a class="a-dir" href="${dirUrl}" target="_blank">&#128663; Get Directions</a>
   <button class="a-share" onclick="shareLoc('${shareUrl}','${d.name}')">&#128257; Share Location</button>
  </div>`;
}

function shareLoc(url,name){
 if(navigator.share){
  navigator.share({title:name+' location', url:url}).catch(()=>{});
 } else {
  navigator.clipboard.writeText(url);
  alert('Location link copied: '+url);
 }
}
</script>
</body></html>"""

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
