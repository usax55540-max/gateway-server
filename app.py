OWNER_TOKENS = {}

def owner_ok():
    exp = OWNER_TOKENS.get(request.headers.get("X-Owner-Token", ""))
    return bool(exp and exp > time.time())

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
