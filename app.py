import os, re, secrets, sqlite3, time
from flask import Flask, request, jsonify

app = Flask(__name__)
DB = "gw.db"
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
DEVICE_TOKEN = os.environ["DEVICE_TOKEN"]
UPI_ID = os.environ.get("UPI_ID", "vanshx9@ybl")
PAYEE_NAME = os.environ.get("PAYEE_NAME", "Shop")
ALLOWED_SENDERS = [s.strip().upper() for s in os.environ.get("ALLOWED_SENDERS", "").split(",") if s.strip()]
ORDER_TTL = 1800  # 30 min
OWNER_TOKENS = {}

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

def owner_ok():
    exp = OWNER_TOKENS.get(request.headers.get("X-Owner-Token", ""))
    return bool(exp and exp > time.time())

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

# ---------- Website backend ke liye (API key chahiye) ----------
@app.post("/api/order")
def create_order():
    if not api_ok(): return jsonify(error="invalid api key"), 401
    d = request.get_json(force=True)
    amt, err = make_order(str(d["order_id"]), round(float(d["amount"]), 2))
    if err: return jsonify(error=err), 409
    return jsonify(order_id=str(d["order_id"]), pay_amount=amt)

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
@app.post("/admin/regenerate-key")
def regen():
    if not admin_ok(): return jsonify(error="unauthorized"), 401
    new = "gw_" + secrets.token_urlsafe(24)
    with db() as c:
        c.execute("DELETE FROM keys")
        c.execute("INSERT INTO keys VALUES(?,?)", (new, int(time.time())))
    return jsonify(api_key=new)

@app.post("/admin/revoke-key")
def revoke():
    if not admin_ok(): return jsonify(error="unauthorized"), 401
    with db() as c: c.execute("DELETE FROM keys")
    return jsonify(status="revoked")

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

# ---------- Customer ka Pay page (QR + auto verify) ----------
@app.get("/pay/create")
def pay_create():
    try:
        base = round(float(request.args.get("amt", "0")), 2)
    except ValueError:
        return jsonify(error="bad amount"), 400
    if base < 1 or base > 50000:
        return jsonify(error="amount 1 se 50000 ke beech rakho"), 400
    oid = "P" + secrets.token_urlsafe(9)
    amt, err = make_order(oid, base)
    if err: return jsonify(error=err), 429
    note = request.args.get("note", "Order")[:30]
    link = "upi://pay?pa=%s&pn=%s&am=%.2f&cu=INR&tn=%s" % (UPI_ID, PAYEE_NAME.replace(" ", "%20"), amt, note.replace(" ", "%20"))
    return jsonify(order_id=oid, pay_amount=amt, upi_link=link)

@app.get("/pay/status/<oid>")
def pay_status(oid):
    with db() as c:
        r = c.execute("SELECT status FROM orders WHERE order_id=?", (oid,)).fetchone()
    if not r: return jsonify(error="not found"), 404
    return jsonify(status=r["status"])

@app.get("/pay")
def pay_page():
    return """<meta name=viewport content="width=device-width,initial-scale=1">
<script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>
<body style="font-family:sans-serif;text-align:center;padding:16px">
<h3>Payment</h3>
<div id=box>Loading...</div>
<script>
const q=new URLSearchParams(location.search);
const ret=q.get('return');
async function start(){
 const r=await fetch('/pay/create?amt='+encodeURIComponent(q.get('amt')||'0')+'&note='+encodeURIComponent(q.get('note')||'Order'));
 const o=await r.json();
 if(o.error){box.textContent=o.error;return;}
 box.innerHTML='<div style="font-size:28px;font-weight:bold">Pay exactly Rs '+o.pay_amount.toFixed(2)+'</div>'
 +'<p>Ye QR kisi bhi UPI app se scan karo (UPI: __UPI__)</p>'
 +'<div id=qr style="display:inline-block;padding:10px;background:#fff"></div><br><br>'
 +'<a href="'+o.upi_link+'" style="padding:12px 20px;background:#2e7d32;color:#fff;border-radius:6px;text-decoration:none">UPI app se pay karo</a>'
 +'<p id=st>Payment ka intezaar... (exact amount hi bhejna)</p>';
 new QRCode(document.getElementById('qr'),{text:o.upi_link,width:220,height:220});
 const t=setInterval(async()=>{
  const s=await (await fetch('/pay/status/'+o.order_id)).json();
  if(s.status==='paid'){clearInterval(t);st.innerHTML='<b style="color:green;font-size:22px">Payment mil gaya &#10004;</b><br>Order ID: '+o.order_id;
   if(ret){setTimeout(()=>location.href=ret+(ret.includes('?')?'&':'?')+'order_id='+o.order_id,2000);}}
  if(s.status==='expired'){clearInterval(t);st.textContent='Time khatam. Page reload karo.';}
 },4000);
}
start();
</script>""".replace("__UPI__", UPI_ID)

# ---------- Owner panel (GATEWAY X app ke liye) ----------
@app.post("/owner/login")
def owner_login():
    d = request.get_json(force=True, silent=True) or {}
    if not secrets.compare_digest(str(d.get("password", "")).encode(), ADMIN_PASSWORD.encode()):
        return jsonify(error="wrong password"), 401
    t = secrets.token_urlsafe(24)
    OWNER_TOKENS[t] = time.time() + 7 * 86400
    return jsonify(token=t)

@app.get("/owner/stats")
def owner_stats():
    if not owner_ok(): return jsonify(error="login again"), 401
    with db() as c:
        c.execute("UPDATE orders SET status='expired' WHERE status='pending' AND created<?", (int(time.time()) - ORDER_TTL,))
        n = lambda s: c.execute("SELECT COUNT(*) FROM orders WHERE status=?", (s,)).fetchone()[0]
        total = c.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        amt = c.execute("SELECT COALESCE(SUM(amount),0) FROM orders WHERE status='paid'").fetchone()[0]
        rows = c.execute("SELECT order_id,amount,status,utr,created FROM orders ORDER BY created DESC LIMIT 100").fetchall()
        return jsonify(total=total, paid=n("paid"), pending=n("pending"), amount=amt,
                       orders=[dict(r) for r in rows])

@app.post("/owner/order/<oid>/<act>")
def owner_act(oid, act):
    if not owner_ok(): return jsonify(error="login again"), 401
    with db() as c:
        if act == "approve":
            c.execute("UPDATE orders SET status='paid', utr='MANUAL' WHERE order_id=? AND status IN ('pending','expired')", (oid,))
        elif act == "reject":
            c.execute("UPDATE orders SET status='rejected' WHERE order_id=? AND status IN ('pending','expired')", (oid,))
        else:
            return jsonify(error="bad action"), 400
    return jsonify(status="ok")
