import os, re, secrets, sqlite3, time
from flask import Flask, request, jsonify

app = Flask(__name__)

# ============ YOUR SETTINGS ============
OWNER_PASSWORD = "GatewayX@2026"
DEVICE_TOKEN = "dev_X7pQ2mK9vL4sT8wR"
API_KEY = "gw_Xk29PqLm7VnR4tYz8BcD3fHs"
UPI_ID = "vanshx9@ybl"
PAYEE_NAME = "GatewayX"
TELEGRAM = "https://t.me/NEXTXDOREVER"
ALLOWED_SENDERS = ["AIRBNK"]
# =======================================

DB = "gw.db"
ORDER_TTL = 1800

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c

with db() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS orders(order_id TEXT PRIMARY KEY, amount REAL, status TEXT, utr TEXT, created INT);
    CREATE TABLE IF NOT EXISTS sms(id INTEGER PRIMARY KEY, sender TEXT, body TEXT, amount REAL, utr TEXT, ts INT);
    """)

def api_ok():
    return secrets.compare_digest(request.headers.get("X-API-Key", ""), API_KEY)

def owner_ok():
    return secrets.compare_digest(request.headers.get("X-Owner-Password", ""), OWNER_PASSWORD)

def make_order(oid, base):
    now = int(time.time())
    with db() as c:
        c.execute("UPDATE orders SET status='expired' WHERE status='pending' AND created<?", (now - ORDER_TTL,))
        for n in range(100):
            amt = round(base + n * 0.01, 2)
            if not c.execute("SELECT 1 FROM orders WHERE status='pending' AND amount=?", (amt,)).fetchone():
                break
        else:
            return None, "too many pending orders"
        try:
            c.execute("INSERT INTO orders VALUES(?,?,?,?,?)", (oid, amt, "pending", None, now))
        except sqlite3.IntegrityError:
            return None, "order_id already exists"
    return amt, None

def upi_link(amt, note):
    return "upi://pay?pa=%s&pn=%s&am=%.2f&cu=INR&tn=%s" % (
        UPI_ID, PAYEE_NAME.replace(" ", "%20"), amt, note.replace(" ", "%20"))

@app.get("/health")
def health():
    return jsonify(status="ok")

# ---------- Website backend API (X-API-Key) ----------
@app.post("/api/order")
def api_order():
    if not api_ok(): return jsonify(error="invalid api key"), 401
    d = request.get_json(force=True)
    oid = str(d["order_id"])
    amt, err = make_order(oid, round(float(d["amount"]), 2))
    if err: return jsonify(error=err), 409
    return jsonify(order_id=oid, pay_amount=amt, upi_id=UPI_ID, upi_link=upi_link(amt, oid))

@app.get("/api/verify/<oid>")
def api_verify(oid):
    if not api_ok(): return jsonify(error="invalid api key"), 401
    with db() as c:
        r = c.execute("SELECT * FROM orders WHERE order_id=?", (oid,)).fetchone()
    if not r: return jsonify(error="not found"), 404
    return jsonify(order_id=oid, status=r["status"], pay_amount=r["amount"], utr=r["utr"])

@app.get("/api/config")
def api_config():
    if not api_ok(): return jsonify(error="invalid api key"), 401
    return jsonify(upi_id=UPI_ID, payee=PAYEE_NAME)

# ---------- Phone app -> SMS ----------
@app.post("/device/sms")
def device_sms():
    if not secrets.compare_digest(request.headers.get("X-Device-Token", ""), DEVICE_TOKEN):
        return jsonify(error="unauthorized"), 401
    d = request.get_json(force=True)
    body, sender = d.get("body", ""), d.get("sender", "")
    if ALLOWED_SENDERS and not any(a in sender.upper() for a in ALLOWED_SENDERS):
        return jsonify(status="sender not allowed")
    if not re.search(r"credited|received|deposited", body, re.I) or re.search(r"debited", body, re.I):
        return jsonify(status="ignored")
    m = re.search(r"(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d{1,2})?)", body, re.I)
    if not m: return jsonify(status="no amount")
    amount = round(float(m.group(1).replace(",", "")), 2)
    u = re.search(r"(?:UTR|RRN|Txn\s*ID|Ref(?:erence)?(?:\s*No\.?)?)\s*[:\-]?\s*(\d{9,18})", body, re.I)
    utr, now = (u.group(1) if u else None), int(time.time())
    with db() as c:
        if utr and c.execute("SELECT 1 FROM sms WHERE utr=?", (utr,)).fetchone():
            return jsonify(status="duplicate")
        c.execute("INSERT INTO sms(sender,body,amount,utr,ts) VALUES(?,?,?,?,?)", (sender, body, amount, utr, now))
        c.execute("""UPDATE orders SET status='paid', utr=? WHERE order_id=(
                     SELECT order_id FROM orders WHERE status='pending' AND amount=? AND created>? LIMIT 1)""",
                  (utr, amount, now - ORDER_TTL))
    return jsonify(status="ok")

# ---------- Pay page ----------
@app.get("/pay/create")
def pay_create():
    try:
        base = round(float(request.args.get("amt", "0")), 2)
    except ValueError:
        return jsonify(error="Invalid amount"), 400
    if base < 1 or base > 50000:
        return jsonify(error="Amount must be between 1 and 50000"), 400
    oid = "P" + secrets.token_urlsafe(9)
    amt, err = make_order(oid, base)
    if err: return jsonify(error="Too many active orders, please try again shortly"), 429
    note = request.args.get("note", "Order")[:30]
    return jsonify(order_id=oid, pay_amount=amt, base=base, upi_link=upi_link(amt, note), upi_id=UPI_ID)

@app.get("/pay/status/<oid>")
def pay_status(oid):
    with db() as c:
        r = c.execute("SELECT status,utr FROM orders WHERE order_id=?", (oid,)).fetchone()
    if not r: return jsonify(error="not found"), 404
    return jsonify(status=r["status"], utr=r["utr"])

@app.get("/pay")
@app.get("/pay/<amt>")
def pay_page(amt=None):
    if amt is None and "amt" not in request.args:
        return ENTRY_HTML.replace("__TG__", TELEGRAM)
    return PAY_HTML.replace("__TG__", TELEGRAM).replace("__UPI__", UPI_ID)

ENTRY_HTML = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>GATEWAY X - Pay</title>
<style>
:root{color-scheme:dark;--bg:#060210;--card:rgba(20,10,38,.65);--text:#f5f1ff;--dim:#9a8fb8;--p3:#c084fc;--line:rgba(168,85,247,.25);--glow:rgba(168,85,247,.45)}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:
 radial-gradient(circle at 20% 15%,rgba(124,58,237,.35),transparent 40%),
 radial-gradient(circle at 85% 85%,rgba(192,38,211,.3),transparent 40%),
 var(--bg);
 background-size:200% 200%;
 animation:bgmove 18s ease-in-out infinite;
 color:var(--text);font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;display:flex;justify-content:center;padding:calc(22px + env(safe-area-inset-top,0px)) 14px 60px}
@keyframes bgmove{0%,100%{background-position:0% 0%}50%{background-position:100% 100%}}
.wrap{width:100%;max-width:410px;position:relative;z-index:1}
.logo{text-align:center;display:flex;align-items:center;justify-content:center;gap:11px;font-weight:900;letter-spacing:6px;font-size:24px;margin-bottom:4px}
.logo i{width:40px;height:40px;border-radius:13px;background:linear-gradient(135deg,#e9d5ff,#a855f7 50%,#6d28d9);display:grid;place-items:center;font-style:normal;font-size:21px;color:#fff;box-shadow:0 0 26px var(--glow)}
.sec{text-align:center;color:var(--dim);font-size:11px;letter-spacing:3px;margin-bottom:24px}
.card{background:var(--card);backdrop-filter:blur(22px);-webkit-backdrop-filter:blur(22px);border:1px solid var(--line);border-radius:28px;padding:30px 24px;text-align:center;box-shadow:0 30px 80px -25px var(--glow),inset 0 1px 0 rgba(255,255,255,.07)}
.lbl{color:var(--dim);font-size:12px;letter-spacing:1.5px;margin-bottom:12px;text-transform:uppercase}
.inp{display:flex;align-items:center;background:rgba(0,0,0,.35);border:1px solid var(--line);border-radius:18px;padding:16px 18px}
.inp span{font-size:24px;font-weight:800;color:var(--p3);margin-right:10px}
.inp input{flex:1;background:none;border:0;outline:0;color:#fff;font-size:28px;font-weight:700;width:100%}
.go{display:block;width:100%;margin-top:20px;padding:17px;border-radius:16px;background:linear-gradient(135deg,#e9d5ff,#a855f7 55%,#6d28d9);color:#fff;font-weight:800;font-size:16px;border:0;cursor:pointer;box-shadow:0 14px 34px -10px var(--glow)}
.err{color:#fca5a5;font-size:13px;margin-top:10px;min-height:16px}
.badge{display:flex;align-items:center;justify-content:center;gap:7px;margin-top:20px;color:var(--dim);font-size:12px}
.badge svg{width:15px;height:15px;color:#34d399}
.help{display:flex;align-items:center;justify-content:center;gap:10px;margin-top:14px;padding:14px;border-radius:16px;border:1px solid var(--line);background:rgba(36,161,222,.1);color:#fff;text-decoration:none;font-weight:700;font-size:14px}
.help svg{width:22px;height:22px;flex:none}
</style></head>
<body>
<div class="wrap">
<div class="logo"><i>X</i>GATEWAY X</div>
<div class="sec">SECURE &middot; INSTANT &middot; UPI</div>
<div class="card">
<div class="lbl">Enter amount to pay</div>
<div class="inp"><span>&#8377;</span><input id="amt" type="number" inputmode="decimal" placeholder="0" min="1" max="50000"></div>
<div class="err" id="err"></div>
<button class="go" onclick="go()">Generate QR &rarr;</button>
<div class="badge"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 1l8 4v6c0 5-3.4 9.4-8 11-4.6-1.6-8-6-8-11V5z"/></svg>256-bit encrypted &middot; Bank-grade security</div>
<a class="help" href="__TG__" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" fill="#2AABEE"><path d="M9.8 15.6l-.4 4.2c.6 0 .9-.3 1.2-.6l2.9-2.7 6 4.4c1.1.6 1.9.3 2.2-1l3.9-18.3c.4-1.6-.6-2.3-1.7-1.9L1.3 9.6C-.2 10.2-.2 11 1 11.4l5.8 1.8L20.3 4.7c.6-.4 1.2-.2.7.2z"/></svg>Need help? Telegram Support</a>
</div>
</div>
<script>
function go(){
 var v=parseFloat(document.getElementById('amt').value);
 var e=document.getElementById('err');
 if(!v||v<1){e.textContent='Enter a valid amount';return}
 if(v>50000){e.textContent='Max amount is 50000';return}
 location.href='/pay/'+v;
}
document.getElementById('amt').addEventListener('keydown',function(ev){if(ev.key==='Enter')go()});
document.getElementById('amt').focus();
</script></body></html>"""

PAY_HTML = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>GATEWAY X - Secure Payment</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>
<style>
:root{color-scheme:dark;--bg:#060210;--card:rgba(20,10,38,.65);--text:#f5f1ff;--dim:#9a8fb8;--p1:#a855f7;--p2:#7c3aed;--p3:#c084fc;--line:rgba(168,85,247,.25);--ok:#34d399;--glow:rgba(168,85,247,.45)}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:
 radial-gradient(circle at 20% 15%,rgba(124,58,237,.35),transparent 40%),
 radial-gradient(circle at 85% 85%,rgba(192,38,211,.3),transparent 40%),
 var(--bg);
 background-size:200% 200%;
 animation:bgmove 18s ease-in-out infinite;
 color:var(--text);font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;display:flex;justify-content:center;padding:calc(22px + env(safe-area-inset-top,0px)) 14px 100px}
@keyframes bgmove{0%,100%{background-position:0% 0%}50%{background-position:100% 100%}}
.wrap{width:100%;max-width:410px;position:relative;z-index:1}
.brand{text-align:center;margin:6px 0 22px;animation:up .7s both}
.logo{display:inline-flex;align-items:center;gap:11px;font-weight:900;letter-spacing:6px;font-size:24px;background:linear-gradient(90deg,#e9d5ff,#a855f7,#e9d5ff);background-size:200% auto;-webkit-background-clip:text;background-clip:text;color:transparent;animation:shine 4s linear infinite}
.logo i{width:40px;height:40px;border-radius:13px;background:linear-gradient(135deg,#e9d5ff,#a855f7 50%,#6d28d9);display:grid;place-items:center;font-style:normal;letter-spacing:0;font-size:21px;color:#fff;box-shadow:0 0 26px var(--glow);-webkit-text-fill-color:#fff}
@keyframes shine{to{background-position:200% center}}
.sec{color:var(--dim);font-size:11px;letter-spacing:3px;margin-top:8px}
.card{background:var(--card);backdrop-filter:blur(22px);-webkit-backdrop-filter:blur(22px);border:1px solid var(--line);border-radius:30px;padding:28px 22px;text-align:center;box-shadow:0 30px 80px -25px var(--glow),inset 0 1px 0 rgba(255,255,255,.07);animation:up .8s .1s both,borderglow 4s ease-in-out infinite}
@keyframes up{from{opacity:0;transform:translateY(26px)}to{opacity:1;transform:none}}
@keyframes borderglow{0%,100%{border-color:rgba(168,85,247,.25)}50%{border-color:rgba(192,132,252,.55)}}
.lbl{color:var(--dim);font-size:12px;letter-spacing:1.5px;text-transform:uppercase}
.amt{font-size:50px;font-weight:900;margin:4px 0 2px;background:linear-gradient(180deg,#fff,#c084fc);-webkit-background-clip:text;background-clip:text;color:transparent}
.amt small{font-size:27px;margin-right:3px}
.tag{display:inline-block;margin-top:2px;padding:6px 16px;border-radius:20px;background:rgba(168,85,247,.16);border:1px solid var(--line);font-size:13px;font-weight:700;color:var(--p3)}
.qrcenter{display:flex;justify-content:center;margin:24px 0 12px}
.qrwrap{position:relative;display:inline-flex}
.qrbox{padding:16px;background:#fff;border-radius:24px;position:relative;overflow:hidden;box-shadow:0 0 50px -4px var(--glow)}
.qrbox::after{content:"";position:absolute;left:0;right:0;height:50px;background:linear-gradient(180deg,transparent,rgba(168,85,247,.5),transparent);top:-50px;animation:scan 2.6s ease-in-out infinite}
@keyframes scan{0%{top:-50px}100%{top:100%}}
.cn{position:absolute;width:28px;height:28px;border:3px solid var(--p3);filter:drop-shadow(0 0 6px var(--p3))}
.c1{top:-10px;left:-10px;border-right:0;border-bottom:0;border-radius:14px 0 0 0}
.c2{top:-10px;right:-10px;border-left:0;border-bottom:0;border-radius:0 14px 0 0}
.c3{bottom:-10px;left:-10px;border-right:0;border-top:0;border-radius:0 0 0 14px}
.c4{bottom:-10px;right:-10px;border-left:0;border-top:0;border-radius:0 0 14px 0}
.upi{display:inline-block;margin-top:4px;padding:8px 16px;border-radius:12px;background:rgba(168,85,247,.14);border:1px dashed var(--line);font-weight:700;font-size:14px}
.timer{margin-top:14px;font-size:12px;color:var(--dim)}
.timer b{color:var(--p3)}
.pay{display:block;width:100%;margin-top:18px;padding:18px;border-radius:17px;background:linear-gradient(135deg,#e9d5ff,#a855f7 50%,#6d28d9);color:#fff;font-weight:800;font-size:16px;letter-spacing:.5px;text-decoration:none;box-shadow:0 14px 38px -10px var(--glow);position:relative;overflow:hidden}
.pay::before{content:"";position:absolute;top:0;left:-60%;width:40%;height:100%;background:linear-gradient(90deg,transparent,rgba(255,255,255,.4),transparent);transform:skewX(-20deg);animation:sweep 3s infinite}
@keyframes sweep{to{left:140%}}
.pay:active{transform:scale(.98)}
.apps{display:flex;gap:7px;justify-content:center;flex-wrap:wrap;margin-top:13px}
.apps span{font-size:11px;color:var(--dim);border:1px solid var(--line);border-radius:14px;padding:5px 11px;background:rgba(168,85,247,.05)}
.auto{margin-top:22px;padding:17px 15px;border-radius:19px;background:rgba(52,211,153,.1);border:1px solid rgba(52,211,153,.5)}
.auto .row{display:flex;gap:11px;align-items:center;justify-content:center;font-size:17px;font-weight:800;color:var(--ok);line-height:1.3}
.dot{flex:none;width:12px;height:12px;border-radius:50%;background:var(--ok);animation:pulseg 1.3s infinite}
@keyframes pulseg{0%{box-shadow:0 0 0 0 rgba(52,211,153,.9)}100%{box-shadow:0 0 0 14px transparent}}
.bar{height:4px;border-radius:4px;background:rgba(52,211,153,.2);margin-top:12px;overflow:hidden}
.bar i{display:block;height:100%;width:40%;border-radius:4px;background:linear-gradient(90deg,transparent,var(--ok),transparent);animation:slide 1.6s ease-in-out infinite}
@keyframes slide{0%{margin-left:-40%}100%{margin-left:100%}}
.auto small{display:block;margin-top:8px;color:var(--dim);font-size:12px}
.steps{display:flex;justify-content:space-between;gap:8px;margin:18px 0 0;font-size:11px;color:var(--dim)}
.steps div{flex:1;background:rgba(168,85,247,.08);border:1px solid var(--line);border-radius:15px;padding:11px 4px}
.steps b{display:block;color:var(--p3);font-size:16px;margin-bottom:2px}
.help{display:flex;align-items:center;justify-content:center;gap:10px;margin-top:16px;padding:14px;border-radius:16px;border:1px solid var(--line);background:rgba(36,161,222,.1);color:#fff;text-decoration:none;font-weight:700;font-size:14px}
.help svg,.fab svg{width:22px;height:22px;flex:none}
.terms{margin-top:18px;text-align:left;padding:17px;border-radius:19px;border:1px solid var(--line);background:rgba(0,0,0,.3);font-size:12px;color:var(--dim);line-height:1.7}
.terms b{color:var(--p3);display:block;margin-bottom:7px;font-size:13px;letter-spacing:1px}
.terms ol{margin:0;padding-left:18px}
.ok{width:112px;height:112px;margin:8px auto;border-radius:50%;display:grid;place-items:center;font-size:60px;background:radial-gradient(circle,rgba(52,211,153,.32),transparent 70%);color:var(--ok);border:3px solid var(--ok);animation:pop .8s both,ring 2s 1s infinite}
@keyframes pop{0%{transform:scale(.2);opacity:0}70%{transform:scale(1.15)}100%{transform:scale(1);opacity:1}}
@keyframes ring{0%{box-shadow:0 0 0 0 rgba(52,211,153,.6)}100%{box-shadow:0 0 0 26px transparent}}
h2{margin:10px 0 4px;color:var(--ok);font-size:27px}
.rcpt{margin-top:16px;padding:15px;border-radius:17px;background:rgba(52,211,153,.08);border:1px solid rgba(52,211,153,.4);font-size:13px;text-align:left;line-height:1.9;color:var(--dim)}
.rcpt b{color:var(--text);word-break:break-all}
.foot{text-align:center;color:var(--dim);font-size:12px;margin-top:18px;line-height:1.8}
.fab{position:fixed;right:14px;bottom:calc(18px + env(safe-area-inset-bottom,0px));z-index:5;display:flex;align-items:center;gap:9px;padding:12px 18px 12px 14px;border-radius:30px;background:linear-gradient(135deg,#2AABEE,#229ED9);color:#fff;text-decoration:none;font-weight:700;font-size:14px;box-shadow:0 10px 30px -6px rgba(42,171,238,.6)}
.err{padding:30px 10px;color:#fca5a5}
</style></head>
<body>
<div class="wrap">
<div class="brand"><div class="logo"><i>X</i>GATEWAY X</div><div class="sec">SECURE &middot; INSTANT &middot; UPI</div></div>
<div class="card" id="card"><div class="lbl">Loading... (first load may take 30-50 seconds)</div></div>
<div class="foot">Powered by GATEWAY X</div>
</div>
<a class="fab" href="__TG__" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" fill="#fff"><path d="M9.8 15.6l-.4 4.2c.6 0 .9-.3 1.2-.6l2.9-2.7 6 4.4c1.1.6 1.9.3 2.2-1l3.9-18.3c.4-1.6-.6-2.3-1.7-1.9L1.3 9.6C-.2 10.2-.2 11 1 11.4l5.8 1.8L20.3 4.7c.6-.4 1.2-.2.7.2z"/></svg>Support</a>
<script>
var TG="__TG__",UPI="__UPI__";
var ICON='<svg viewBox="0 0 24 24" fill="#2AABEE"><path d="M9.8 15.6l-.4 4.2c.6 0 .9-.3 1.2-.6l2.9-2.7 6 4.4c1.1.6 1.9.3 2.2-1l3.9-18.3c.4-1.6-.6-2.3-1.7-1.9L1.3 9.6C-.2 10.2-.2 11 1 11.4l5.8 1.8L20.3 4.7c.6-.4 1.2-.2.7.2z"/></svg>';
var card=document.getElementById("card");
var q=new URLSearchParams(location.search);
var seg=location.pathname.split("/").filter(Boolean);
var amt=(seg.length>1?seg[1]:q.get("amt"))||"";
var note=q.get("note")||"Order",ret=q.get("return");
var left=1800,tick=null,poll=null,finished=false,cur=null;
function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;")}
function help(){return '<a class="help" href="'+TG+'" target="_blank" rel="noopener">'+ICON+'Payment issue? Telegram Support @NEXTXDOREVER</a>'}
function fail(m){card.innerHTML='<div class="err">'+esc(m)+'</div>'+help()}
async function start(){
 if(!amt||isNaN(parseFloat(amt))){fail("Please enter an amount to continue.");return}
 try{
  var r=await fetch("/pay/create?amt="+encodeURIComponent(amt)+"&note="+encodeURIComponent(note));
  var o=await r.json();
  if(o.error){fail(o.error);return}
  cur=o;show(o);
 }catch(e){fail("Could not connect to server. Please reload the page.")}
}
function show(o){
 var a=o.pay_amount.toFixed(2),base=o.base%1===0?o.base.toFixed(0):o.base.toFixed(2);
 card.innerHTML='<div class="lbl">Amount to pay</div>'
 +'<div class="amt"><small>&#8377;</small>'+a+'</div>'
 +'<div class="tag">QR for &#8377;'+base+'</div>'
 +'<div class="qrcenter"><div class="qrwrap"><div class="qrbox"><div id="qr"></div></div><i class="cn c1"></i><i class="cn c2"></i><i class="cn c3"></i><i class="cn c4"></i></div></div>'
 +'<div class="lbl">Scan with any UPI app</div><div class="upi">'+esc(o.upi_id)+'</div>'
 +'<div class="timer" id="tm"></div>'
 +'<a class="pay" href="'+o.upi_link+'">Pay with UPI App &rarr;</a>'
 +'<div class="apps"><span>GPay</span><span>PhonePe</span><span>Paytm</span><span>BHIM</span><span>Any UPI</span></div>'
 +'<div class="auto"><div class="row"><span class="dot"></span><span>Payment will be verified automatically</span></div><div class="bar"><i></i></div><small>Do not close this page after paying. Status will update here instantly.</small></div>'
 +'<div class="steps"><div><b>1</b>Open UPI app</div><div><b>2</b>Pay exact amount</div><div><b>3</b>Auto confirmed</div></div>'
 +help()
 +'<div class="terms"><b>TERMS &amp; CONDITIONS</b><ol>'
 +'<li>Pay only the <u>exact amount</u> shown above (&#8377;'+a+'). Paying a different amount will not verify.</li>'
 +'<li>This QR is valid for 30 minutes only. Reload the page after it expires.</li>'
 +'<li>Verification is automatic via bank SMS, usually within a few seconds.</li>'
 +'<li>If paid but not confirmed, contact Telegram Support with your UTR/Txn ID.</li>'
 +'<li>Payments sent to the wrong UPI ID or wrong amount are the customer\'s responsibility.</li>'
 +'<li>By paying, you agree to these terms.</li></ol></div>';
 new QRCode(document.getElementById("qr"),{text:o.upi_link,width:200,height:200});
 left=1800;count();tick=setInterval(count,1000);
 poll=setInterval(check,2000);
}
async function check(){
 if(finished||!cur)return;
 try{
  var s=await (await fetch("/pay/status/"+cur.order_id)).json();
  if(s.status==="paid")done(s);
  else if(s.status==="expired"||s.status==="rejected"){finished=true;clearInterval(poll);clearInterval(tick);fail("This QR has expired. Please reload the page.")}
 }catch(e){}
}
document.addEventListener("visibilitychange",function(){if(!document.hidden)check()});
function count(){
 var t=document.getElementById("tm");if(!t)return;
 var m=Math.floor(left/60),s=left%60;t.innerHTML="Valid for <b>"+m+":"+(s<10?"0":"")+s+"</b>";
 if(left<=0){clearInterval(tick);t.textContent="Expired - reload"}left--;
}
function done(s){
 if(finished)return;finished=true;
 clearInterval(poll);clearInterval(tick);
 var a=cur.pay_amount.toFixed(2),when=new Date().toLocaleString();
 card.innerHTML='<div class="ok">&#10004;</div><h2>Payment Verified</h2><div class="lbl">Your payment has been received</div>'
 +'<div class="amt"><small>&#8377;</small>'+a+'</div>'
 +'<div class="rcpt">Order ID: <b>'+esc(cur.order_id)+'</b><br>'+(s.utr&&s.utr!=="MANUAL"?'Txn ID: <b>'+esc(s.utr)+'</b><br>':'')+'Paid to: <b>'+esc(UPI)+'</b><br>Time: <b>'+when+'</b></div>'
 +help();
 if(ret){setTimeout(function(){location.href=ret+(ret.indexOf("?")>-1?"&":"?")+"order_id="+cur.order_id},3000)}
}
start();
</script></body></html>"""

# ---------- Owner page (browser) ----------
@app.get("/admin/data")
def admin_data():
    if not owner_ok(): return jsonify(error="wrong password"), 401
    with db() as c:
        total = c.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        paid = c.execute("SELECT COUNT(*) FROM orders WHERE status='paid'").fetchone()[0]
        pend = c.execute("SELECT COUNT(*) FROM orders WHERE status='pending'").fetchone()[0]
        amt = c.execute("SELECT COALESCE(SUM(amount),0) FROM orders WHERE status='paid'").fetchone()[0]
        rows = c.execute("SELECT order_id,amount,status,utr FROM orders ORDER BY created DESC LIMIT 50").fetchall()
    return jsonify(total=total, paid=paid, pending=pend, amount=amt, orders=[dict(r) for r in rows])

@app.get("/admin")
def admin_page():
    return """<meta name=viewport content="width=device-width,initial-scale=1">
<body style="font-family:sans-serif;padding:16px;background:#060210;color:#fff">
<h3 style="color:#c084fc">GATEWAY X Owner</h3>
<input id=p type=password placeholder="Owner password" style="width:100%;padding:10px"><br><br>
<button onclick="go()" style="padding:12px">View</button>
<pre id=o style="white-space:pre-wrap;word-break:break-all"></pre>
<script>
async function go(){
 const r=await fetch('/admin/data',{headers:{'X-Owner-Password':p.value}});
 const j=await r.json();
 o.textContent=j.error?j.error:'Orders: '+j.total+'\\nSuccess: '+j.paid+'\\nPending: '+j.pending+'\\nPayments: Rs '+j.amount.toFixed(2)+'\\n\\n'+j.orders.map(x=>x.amount.toFixed(2)+'  '+x.status+'  '+x.order_id).join('\\n');
}
</script>"""

# ---------- Port ----------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
