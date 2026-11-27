import os, re, secrets, sqlite3, time
from flask import Flask, request, jsonify

app = Flask(__name__)
DB = "gw.db"
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
DEVICE_TOKEN = os.environ["DEVICE_TOKEN"]
ALLOWED_SENDERS = [s.strip().upper() for s in os.environ.get("ALLOWED_SENDERS", "").split(",") if s.strip()]
ORDER_TTL = 1800  # 30 min

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c

with db() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS keys(key TEXT PRIMARY KEY, created INT);
    CREATE TABLE IF NOT EXISTS orders(order_id TEXT PRIMARY KEY, amount REAL, status TEXT, utr TEXT, created INT);
    CREATE TABLE IF NOT EXISTS sms(id INTEGER PRIMARY KEY, sender TEXT, body TEXT, amount REAL, utr TEXT, ts INT);
    """)

def api_ok():
    k = request.headers.get("X-API-Key", "")
    with db() as c:
        return c.execute("SELECT 1 FROM keys WHERE key=?", (k,)).fetchone() is not None

def admin_ok():
    return secrets.compare_digest(request.headers.get("X-Admin-Password", ""), ADMIN_PASSWORD)

# ---------- Website ke liye ----------
@app.post("/api/order")
def create_order():
    if not api_ok(): return jsonify(error="invalid api key"), 401
    d = request.get_json(force=True)
    base, oid, now = round(float(d["amount"]), 2), str(d["order_id"]), int(time.time())
    with db() as c:
        c.execute("UPDATE orders SET status='expired' WHERE status='pending' AND created<?", (now - ORDER_TTL,))
        for n in range(100):
            amt = round(base + n * 0.01, 2)
            if not c.execute("SELECT 1 FROM orders WHERE status='pending' AND amount=?", (amt,)).fetchone():
                break
        else:
            return jsonify(error="too many pending orders"), 429
        try:
            c.execute("INSERT INTO orders VALUES(?,?,?,?,?)", (oid, amt, "pending", None, now))
        except sqlite3.IntegrityError:
            return jsonify(error="order_id already exists"), 409
    return jsonify(order_id=oid, pay_amount=amt)

@app.get("/api/verify/<oid>")
def verify(oid):
    if not api_ok(): return jsonify(error="invalid api key"), 401
    with db() as c:
        r = c.execute("SELECT * FROM orders WHERE order_id=?", (oid,)).fetchone()
    if not r: return jsonify(error="not found"), 404
    return jsonify(order_id=oid, status=r["status"], pay_amount=r["amount"], utr=r["utr"])

# ---------- Phone app ke liye ----------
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

# ---------- API key manage ----------
@app.post("/admin/regenerate-key")   # purani sab revoke + nayi key
def regen():
    if not admin_ok(): return jsonify(error="unauthorized"), 401
    new = "gw_" + secrets.token_urlsafe(24)
    with db() as c:
        c.execute("DELETE FROM keys")
        c.execute("INSERT INTO keys VALUES(?,?)", (new, int(time.time())))
    return jsonify(api_key=new)

@app.post("/admin/revoke-key")       # sirf revoke
def revoke():
    if not admin_ok(): return jsonify(error="unauthorized"), 401
    with db() as c: c.execute("DELETE FROM keys")
    return jsonify(status="revoked")

# ---------- Admin page ----------
@app.get("/admin")
def admin_page():
    return """<meta name=viewport content="width=device-width,initial-scale=1">
<body style="font-family:sans-serif;padding:16px">
<h3>Gateway Admin</h3>
<input id=p type=password placeholder="ADMIN_PASSWORD" style="width:100%;padding:10px"><br><br>
<button onclick="go('regenerate-key')" style="padding:12px">Nayi API key banao</button>
<button onclick="go('revoke-key')" style="padding:12px">Revoke</button>
<pre id=o style="white-space:pre-wrap;word-break:break-all"></pre>
<script>
async function go(a){
 const r=await fetch('/admin/'+a,{method:'POST',headers:{'X-Admin-Password':document.getElementById('p').value}});
 document.getElementById('o').textContent=await r.text();
}
</script>"""

# ---------- Test page ----------
@app.get("/test")
def test_page():
    return """<meta name=viewport content="width=device-width,initial-scale=1">
<body style="font-family:sans-serif;padding:16px">
<h3>Gateway Test</h3>
<input id=k placeholder="API key (gw_...)" style="width:100%;padding:10px"><br><br>
<input id=a placeholder="Amount (jaise 1)" value="1" style="width:100%;padding:10px"><br><br>
<button onclick="mk()" style="padding:12px">Order banao</button>
<button onclick="st()" style="padding:12px">Status dekho</button>
<pre id=o style="white-space:pre-wrap;word-break:break-all"></pre>
<script>
let oid='';
async function mk(){
 oid='T'+Date.now();
 const r=await fetch('/api/order',{method:'POST',headers:{'X-API-Key':k.value.trim(),'Content-Type':'application/json'},body:JSON.stringify({order_id:oid,amount:parseFloat(a.value)})});
 o.textContent=await r.text();
}
async function st(){
 const r=await fetch('/api/verify/'+oid,{headers:{'X-API-Key':k.value.trim()}});
 o.textContent=await r.text();
}
</script>"""
