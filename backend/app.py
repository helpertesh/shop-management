from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory, session
from flask_cors import CORS

from config import ADMIN_PASSWORD, SECRET_KEY
from database import get_db, init_db

app = Flask(__name__, static_folder="../static", static_url_path="/static")
app.secret_key = SECRET_KEY
CORS(app, supports_credentials=True)

init_db()


def require_admin(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_admin"):
            return jsonify({"error": "Admin access required"}), 403
        return f(*args, **kwargs)
    return decorated


def fmt_money(amount):
    return round(float(amount or 0), 2)


def shop_label(row):
    return f"{row['name']} — {row['location']}"


def calc_profit(cash_sales, till_sales, goods_cost, expenses_total=0):
    return fmt_money(cash_sales + till_sales - goods_cost - expenses_total)


def worker_dict(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "id_number": row["id_number"] or "",
        "phone": row["phone"] or "",
        "shop_id": row["shop_id"],
        "shop": f"{row['shop_name']} — {row['location']}",
        "default_shift": row["default_shift"],
        "status": row["status"],
    }


def validate_unique_id_number(conn, id_number, worker_id=None):
    id_number = (id_number or "").strip()
    if not id_number:
        return id_number, None
    query = "SELECT id FROM workers WHERE id_number = ?"
    params = [id_number]
    if worker_id:
        query += " AND id != ?"
        params.append(worker_id)
    existing = conn.execute(query, params).fetchone()
    if existing:
        return id_number, "ID number already in use"
    return id_number, None


@app.route("/")
def index():
    return send_from_directory(Path(__file__).parent.parent / "static", "index.html")


@app.route("/api/shops")
def get_shops():
    conn = get_db()
    rows = conn.execute("SELECT id, name, location FROM shops ORDER BY id").fetchall()
    conn.close()
    return jsonify([{"id": r["id"], "name": r["name"], "location": r["location"], "label": shop_label(r)} for r in rows])


@app.route("/api/admin/status")
def admin_status():
    return jsonify({"logged_in": bool(session.get("is_admin"))})


@app.route("/api/admin/login", methods=["POST"])
def admin_login():
    data = request.get_json() or {}
    password = data.get("password", "")
    if password == ADMIN_PASSWORD:
        session["is_admin"] = True
        session.permanent = True
        return jsonify({"success": True})
    return jsonify({"error": "Incorrect password"}), 401


@app.route("/api/admin/logout", methods=["POST"])
def admin_logout():
    session.pop("is_admin", None)
    return jsonify({"success": True})


@app.route("/api/shops", methods=["POST"])
@require_admin
def create_shop():
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    location = (data.get("location") or "").strip()
    if not name or not location:
        return jsonify({"error": "Shop name and location are required"}), 400

    conn = get_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO shops (name, location) VALUES (?, ?)", (name, location))
    shop_id = cur.lastrowid
    conn.commit()
    row = conn.execute("SELECT id, name, location FROM shops WHERE id = ?", (shop_id,)).fetchone()
    conn.close()
    return jsonify({"id": row["id"], "name": row["name"], "location": row["location"], "label": shop_label(row)}), 201


@app.route("/api/shops/<int:shop_id>", methods=["PUT"])
@require_admin
def update_shop(shop_id):
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    location = (data.get("location") or "").strip()
    if not name or not location:
        return jsonify({"error": "Shop name and location are required"}), 400

    conn = get_db()
    existing = conn.execute("SELECT id FROM shops WHERE id = ?", (shop_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "Shop not found"}), 404

    conn.execute("UPDATE shops SET name = ?, location = ? WHERE id = ?", (name, location, shop_id))
    conn.commit()
    row = conn.execute("SELECT id, name, location FROM shops WHERE id = ?", (shop_id,)).fetchone()
    conn.close()
    return jsonify({"id": row["id"], "name": row["name"], "location": row["location"], "label": shop_label(row)})


@app.route("/api/shops/<int:shop_id>", methods=["DELETE"])
@require_admin
def delete_shop(shop_id):
    conn = get_db()
    existing = conn.execute("SELECT id FROM shops WHERE id = ?", (shop_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "Shop not found"}), 404

    reports = conn.execute("SELECT COUNT(*) FROM daily_reports WHERE shop_id = ?", (shop_id,)).fetchone()[0]
    workers = conn.execute("SELECT COUNT(*) FROM workers WHERE shop_id = ?", (shop_id,)).fetchone()[0]
    if reports > 0 or workers > 0:
        conn.close()
        return jsonify({"error": "Cannot delete shop with existing reports or workers"}), 400

    conn.execute("DELETE FROM products WHERE shop_id = ?", (shop_id,))
    conn.execute("DELETE FROM shops WHERE id = ?", (shop_id,))
    conn.commit()
    conn.close()
    return jsonify({"success": True})


@app.route("/api/workers")
def get_workers():
    shop_id = request.args.get("shop_id")
    conn = get_db()
    query = """
        SELECT w.*, s.name AS shop_name, s.location
        FROM workers w
        JOIN shops s ON s.id = w.shop_id
    """
    params = []
    if shop_id and shop_id != "all":
        query += " WHERE w.shop_id = ?"
        params.append(int(shop_id))
    query += " ORDER BY w.name"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return jsonify([worker_dict(r) for r in rows])


@app.route("/api/workers", methods=["POST"])
@require_admin
def create_worker():
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    shop_id = data.get("shop_id")
    if not name or not shop_id:
        return jsonify({"error": "Worker name and shop are required"}), 400

    conn = get_db()
    shop = conn.execute("SELECT id FROM shops WHERE id = ?", (int(shop_id),)).fetchone()
    if not shop:
        conn.close()
        return jsonify({"error": "Shop not found"}), 404

    id_number, id_error = validate_unique_id_number(conn, data.get("id_number"))
    if id_error:
        conn.close()
        return jsonify({"error": id_error}), 400

    cur = conn.cursor()
    cur.execute(
        "INSERT INTO workers (name, id_number, phone, shop_id, default_shift, status) VALUES (?, ?, ?, ?, ?, ?)",
        (name, id_number, (data.get("phone") or "").strip(), int(shop_id), data.get("default_shift", "Day"), data.get("status", "Active")),
    )
    worker_id = cur.lastrowid
    conn.commit()
    row = conn.execute(
        """SELECT w.*, s.name AS shop_name, s.location
           FROM workers w JOIN shops s ON s.id = w.shop_id WHERE w.id = ?""",
        (worker_id,),
    ).fetchone()
    conn.close()
    return jsonify(worker_dict(row)), 201


@app.route("/api/workers/<int:worker_id>", methods=["PUT"])
@require_admin
def update_worker(worker_id):
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    shop_id = data.get("shop_id")
    if not name or not shop_id:
        return jsonify({"error": "Worker name and shop are required"}), 400

    conn = get_db()
    existing = conn.execute("SELECT id FROM workers WHERE id = ?", (worker_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "Worker not found"}), 404

    id_number, id_error = validate_unique_id_number(conn, data.get("id_number"), worker_id)
    if id_error:
        conn.close()
        return jsonify({"error": id_error}), 400

    conn.execute(
        "UPDATE workers SET name = ?, id_number = ?, phone = ?, shop_id = ?, default_shift = ?, status = ? WHERE id = ?",
        (name, id_number, (data.get("phone") or "").strip(), int(shop_id), data.get("default_shift", "Day"), data.get("status", "Active"), worker_id),
    )
    conn.commit()
    row = conn.execute(
        """SELECT w.*, s.name AS shop_name, s.location
           FROM workers w JOIN shops s ON s.id = w.shop_id WHERE w.id = ?""",
        (worker_id,),
    ).fetchone()
    conn.close()
    return jsonify(worker_dict(row))


@app.route("/api/workers/<int:worker_id>", methods=["DELETE"])
@require_admin
def delete_worker(worker_id):
    conn = get_db()
    existing = conn.execute("SELECT id FROM workers WHERE id = ?", (worker_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "Worker not found"}), 404

    conn.execute("DELETE FROM workers WHERE id = ?", (worker_id,))
    conn.commit()
    conn.close()
    return jsonify({"success": True})


@app.route("/api/products")
def get_products():
    shop_id = request.args.get("shop_id")
    conn = get_db()
    query = """
        SELECT p.*, s.name AS shop_name, s.location
        FROM products p
        LEFT JOIN shops s ON s.id = p.shop_id
    """
    params = []
    if shop_id and shop_id != "all":
        query += " WHERE p.shop_id IS NULL OR p.shop_id = ?"
        params.append(int(shop_id))
    query += " ORDER BY p.category, p.name"
    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for r in rows:
        status = "OK"
        if r["stock_level"] <= r["reorder_level"] // 2:
            status = "Critical"
        elif r["stock_level"] <= r["reorder_level"]:
            status = "Low"
        results.append({
            "id": r["id"],
            "name": r["name"],
            "category": r["category"],
            "unit_price": fmt_money(r["unit_price"]),
            "shop_id": r["shop_id"],
            "shop": f"{r['shop_name']} — {r['location']}" if r["shop_name"] else "All Shops",
            "stock_level": r["stock_level"],
            "reorder_level": r["reorder_level"],
            "status": status,
        })
    return jsonify(results)


@app.route("/api/products", methods=["POST"])
@require_admin
def create_product():
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Product name is required"}), 400

    shop_id = data.get("shop_id")
    shop_id = int(shop_id) if shop_id else None

    conn = get_db()
    if shop_id:
        shop = conn.execute("SELECT id FROM shops WHERE id = ?", (shop_id,)).fetchone()
        if not shop:
            conn.close()
            return jsonify({"error": "Shop not found"}), 404

    cur = conn.cursor()
    cur.execute(
        "INSERT INTO products (name, category, unit_price, shop_id, stock_level, reorder_level) VALUES (?, ?, ?, ?, ?, ?)",
        (
            name,
            (data.get("category") or "General").strip(),
            fmt_money(data.get("unit_price", 0)),
            shop_id,
            int(data.get("stock_level", 0)),
            int(data.get("reorder_level", 10)),
        ),
    )
    product_id = cur.lastrowid
    conn.commit()
    row = conn.execute(
        """SELECT p.*, s.name AS shop_name, s.location
           FROM products p LEFT JOIN shops s ON s.id = p.shop_id WHERE p.id = ?""",
        (product_id,),
    ).fetchone()
    conn.close()
    return jsonify({
        "id": row["id"],
        "name": row["name"],
        "category": row["category"],
        "unit_price": fmt_money(row["unit_price"]),
        "shop_id": row["shop_id"],
        "shop": f"{row['shop_name']} — {row['location']}" if row["shop_name"] else "All Shops",
        "stock_level": row["stock_level"],
        "reorder_level": row["reorder_level"],
    }), 201


@app.route("/api/products/<int:product_id>", methods=["PUT"])
@require_admin
def update_product(product_id):
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Product name is required"}), 400

    shop_id = data.get("shop_id")
    shop_id = int(shop_id) if shop_id else None

    conn = get_db()
    existing = conn.execute("SELECT id FROM products WHERE id = ?", (product_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "Product not found"}), 404

    conn.execute(
        "UPDATE products SET name = ?, category = ?, unit_price = ?, shop_id = ?, stock_level = ?, reorder_level = ? WHERE id = ?",
        (
            name,
            (data.get("category") or "General").strip(),
            fmt_money(data.get("unit_price", 0)),
            shop_id,
            int(data.get("stock_level", 0)),
            int(data.get("reorder_level", 10)),
            product_id,
        ),
    )
    conn.commit()
    row = conn.execute(
        """SELECT p.*, s.name AS shop_name, s.location
           FROM products p LEFT JOIN shops s ON s.id = p.shop_id WHERE p.id = ?""",
        (product_id,),
    ).fetchone()
    conn.close()
    return jsonify({
        "id": row["id"],
        "name": row["name"],
        "category": row["category"],
        "unit_price": fmt_money(row["unit_price"]),
        "shop_id": row["shop_id"],
        "shop": f"{row['shop_name']} — {row['location']}" if row["shop_name"] else "All Shops",
        "stock_level": row["stock_level"],
        "reorder_level": row["reorder_level"],
    })


@app.route("/api/products/<int:product_id>", methods=["DELETE"])
@require_admin
def delete_product(product_id):
    conn = get_db()
    existing = conn.execute("SELECT id FROM products WHERE id = ?", (product_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "Product not found"}), 404

    conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
    conn.commit()
    conn.close()
    return jsonify({"success": True})


@app.route("/api/dashboard")
def dashboard():
    report_date = request.args.get("date", date.today().isoformat())
    shop_id = request.args.get("shop_id")

    conn = get_db()
    query = """
        SELECT dr.*, s.name, s.location
        FROM daily_reports dr
        JOIN shops s ON s.id = dr.shop_id
        WHERE dr.report_date = ?
    """
    params = [report_date]
    if shop_id and shop_id != "all":
        query += " AND dr.shop_id = ?"
        params.append(int(shop_id))

    reports = conn.execute(query, params).fetchall()

    total_cash = sum(r["cash_sales"] for r in reports)
    total_till = sum(r["till_sales"] for r in reports)
    total_sales = total_cash + total_till
    total_float = sum(r["mpesa_float_end"] for r in reports)
    total_mpesa_cash = sum(r["mpesa_cash"] for r in reports)
    total_goods = sum(r["goods_cost"] for r in reports)
    total_expenses = sum(r["expenses_total"] or 0 for r in reports)
    total_profit = total_sales - total_goods - total_expenses

    shop_performance = []
    for r in reports:
        sales = r["cash_sales"] + r["till_sales"]
        expenses = r["expenses_total"] or 0
        shop_performance.append({
            "shop_id": r["shop_id"],
            "shop": shop_label(r),
            "cash_sales": fmt_money(r["cash_sales"]),
            "till_sales": fmt_money(r["till_sales"]),
            "total_sales": fmt_money(sales),
            "goods_cost": fmt_money(r["goods_cost"]),
            "expenses_total": fmt_money(expenses),
            "profit": calc_profit(r["cash_sales"], r["till_sales"], r["goods_cost"], expenses),
            "worker": r["worker_name"],
            "shift": r["shift"],
        })

    # Weekly sales (cash + till only)
    week_start = (date.fromisoformat(report_date) - timedelta(days=6)).isoformat()
    weekly_rows = conn.execute(
        """
        SELECT report_date, SUM(cash_sales + till_sales) AS total
        FROM daily_reports
        WHERE report_date BETWEEN ? AND ?
        GROUP BY report_date
        ORDER BY report_date
        """,
        (week_start, report_date),
    ).fetchall()
    weekly_map = {r["report_date"]: r["total"] for r in weekly_rows}
    weekly_sales = []
    for i in range(7):
        d = (date.fromisoformat(report_date) - timedelta(days=6 - i)).isoformat()
        weekly_sales.append({
            "date": d,
            "day": date.fromisoformat(d).strftime("%a"),
            "total": fmt_money(weekly_map.get(d, 0)),
        })

    conn.close()

    return jsonify({
        "date": report_date,
        "stats": {
            "total_sales": fmt_money(total_sales),
            "cash_sales": fmt_money(total_cash),
            "till_sales": fmt_money(total_till),
            "mpesa_float": fmt_money(total_float),
            "mpesa_cash": fmt_money(total_mpesa_cash),
            "total_expenses": fmt_money(total_expenses),
            "total_profit": fmt_money(total_profit),
            "reports_submitted": len(reports),
        },
        "shop_performance": shop_performance,
        "weekly_sales": weekly_sales,
    })


@app.route("/api/reports")
def get_reports():
    report_date = request.args.get("date", date.today().isoformat())
    shop_id = request.args.get("shop_id")

    conn = get_db()
    query = """
        SELECT dr.*, s.name, s.location
        FROM daily_reports dr
        JOIN shops s ON s.id = dr.shop_id
        WHERE dr.report_date = ?
    """
    params = [report_date]
    if shop_id and shop_id != "all":
        query += " AND dr.shop_id = ?"
        params.append(int(shop_id))

    query += " ORDER BY dr.submitted_at DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()

    return jsonify([
        {
            "id": r["id"],
            "shop": shop_label(r),
            "shop_id": r["shop_id"],
            "worker": r["worker_name"],
            "shift": r["shift"],
            "cash_sales": fmt_money(r["cash_sales"]),
            "till_sales": fmt_money(r["till_sales"]),
            "total_sales": fmt_money(r["cash_sales"] + r["till_sales"]),
            "goods_cost": fmt_money(r["goods_cost"]),
            "expenses_total": fmt_money(r["expenses_total"] or 0),
            "profit": calc_profit(r["cash_sales"], r["till_sales"], r["goods_cost"], r["expenses_total"] or 0),
            "submitted_at": r["submitted_at"],
        }
        for r in rows
    ])


@app.route("/api/profit")
def get_profit():
    """Daily profit per shop."""
    report_date = request.args.get("date", date.today().isoformat())
    shop_id = request.args.get("shop_id")

    conn = get_db()
    query = """
        SELECT dr.*, s.name, s.location
        FROM daily_reports dr
        JOIN shops s ON s.id = dr.shop_id
        WHERE dr.report_date = ?
    """
    params = [report_date]
    if shop_id and shop_id != "all":
        query += " AND dr.shop_id = ?"
        params.append(int(shop_id))

    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for r in rows:
        sales = r["cash_sales"] + r["till_sales"]
        expenses = r["expenses_total"] or 0
        profit = calc_profit(r["cash_sales"], r["till_sales"], r["goods_cost"], expenses)
        margin = (profit / sales * 100) if sales > 0 else 0
        results.append({
            "shop_id": r["shop_id"],
            "shop": shop_label(r),
            "date": r["report_date"],
            "cash_sales": fmt_money(r["cash_sales"]),
            "till_sales": fmt_money(r["till_sales"]),
            "total_sales": fmt_money(sales),
            "goods_cost": fmt_money(r["goods_cost"]),
            "expenses_total": fmt_money(expenses),
            "profit": profit,
            "margin_pct": round(margin, 1),
        })

    total_profit = sum(item["profit"] for item in results)
    return jsonify({"date": report_date, "total_profit": fmt_money(total_profit), "shops": results})


@app.route("/api/mpesa")
def get_mpesa():
    report_date = request.args.get("date", date.today().isoformat())
    shop_id = request.args.get("shop_id")

    conn = get_db()
    query = """
        SELECT dr.*, s.name, s.location
        FROM daily_reports dr
        JOIN shops s ON s.id = dr.shop_id
        WHERE dr.report_date = ?
    """
    params = [report_date]
    if shop_id and shop_id != "all":
        query += " AND dr.shop_id = ?"
        params.append(int(shop_id))

    rows = conn.execute(query, params).fetchall()
    conn.close()

    shops = []
    total_float = 0
    total_cash = 0
    for r in rows:
        shops.append({
            "shop_id": r["shop_id"],
            "shop": shop_label(r),
            "float_end": fmt_money(r["mpesa_float_end"]),
            "float_start": fmt_money(r["mpesa_float_start"]),
            "cash": fmt_money(r["mpesa_cash"]),
        })
        total_float += r["mpesa_float_end"]
        total_cash += r["mpesa_cash"]

    return jsonify({
        "date": report_date,
        "total_float": fmt_money(total_float),
        "total_cash": fmt_money(total_cash),
        "shops": shops,
    })


@app.route("/api/reports", methods=["POST"])
def submit_report():
    data = request.get_json() or {}

    required = ["shop_id", "worker_name", "shift", "report_date"]
    for field in required:
        if not data.get(field):
            return jsonify({"error": f"Missing field: {field}"}), 400

    cash_sales = fmt_money(data.get("cash_sales", 0))
    till_sales = fmt_money(data.get("till_sales", 0))
    mpesa_float_start = fmt_money(data.get("mpesa_float_start", 0))
    mpesa_float_end = fmt_money(data.get("mpesa_float_end", 0))
    mpesa_cash = fmt_money(data.get("mpesa_cash", 0))

    goods = data.get("goods", [])
    goods_cost = sum(fmt_money(g.get("cost", 0)) for g in goods)

    expenses = data.get("expenses", [])
    expenses_total = sum(fmt_money(e.get("amount", 0)) for e in expenses)

    mpesa_txns = data.get("mpesa_transactions", [])

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO daily_reports
           (shop_id, worker_name, shift, report_date, cash_sales, till_sales,
            mpesa_float_start, mpesa_float_end, mpesa_cash, goods_cost, expenses_total, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            int(data["shop_id"]),
            data["worker_name"],
            data["shift"],
            data["report_date"],
            cash_sales,
            till_sales,
            mpesa_float_start,
            mpesa_float_end,
            mpesa_cash,
            goods_cost,
            expenses_total,
            data.get("notes", ""),
        ),
    )
    report_id = cur.lastrowid
    shop_id = int(data["shop_id"])
    report_date = data["report_date"]

    for g in goods:
        if g.get("item_name"):
            cur.execute(
                "INSERT INTO goods_items (report_id, item_name, quantity, cost) VALUES (?, ?, ?, ?)",
                (report_id, g["item_name"], int(g.get("quantity", 0)), fmt_money(g.get("cost", 0))),
            )

    for e in expenses:
        if e.get("description"):
            cur.execute(
                "INSERT INTO report_expenses (report_id, description, amount) VALUES (?, ?, ?)",
                (report_id, e["description"], fmt_money(e.get("amount", 0))),
            )

    for t in mpesa_txns:
        txn_type = (t.get("type") or "").strip().lower()
        amount = fmt_money(t.get("amount", 0))
        if txn_type in ("deposit", "withdrawal") and amount > 0:
            cur.execute(
                """INSERT INTO mpesa_transactions
                   (report_id, shop_id, transaction_date, type, customer_name, amount, source)
                   VALUES (?, ?, ?, ?, ?, ?, 'manual')""",
                (report_id, shop_id, report_date, txn_type, (t.get("customer_name") or "").strip(), amount),
            )

    conn.commit()
    conn.close()

    profit = calc_profit(cash_sales, till_sales, goods_cost, expenses_total)
    return jsonify({
        "success": True,
        "report_id": report_id,
        "total_sales": fmt_money(cash_sales + till_sales),
        "expenses_total": fmt_money(expenses_total),
        "profit": profit,
    }), 201


@app.route("/api/admin/mpesa-transactions")
@require_admin
def admin_mpesa_transactions():
    report_date = request.args.get("date", date.today().isoformat())
    shop_id = request.args.get("shop_id")

    conn = get_db()
    query = """
        SELECT mt.*, s.name, s.location, dr.worker_name
        FROM mpesa_transactions mt
        JOIN shops s ON s.id = mt.shop_id
        LEFT JOIN daily_reports dr ON dr.id = mt.report_id
        WHERE mt.transaction_date = ?
    """
    params = [report_date]
    if shop_id and shop_id != "all":
        query += " AND mt.shop_id = ?"
        params.append(int(shop_id))

    query += " ORDER BY mt.created_at DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()

    total_deposits = sum(r["amount"] for r in rows if r["type"] == "deposit")
    total_withdrawals = sum(r["amount"] for r in rows if r["type"] == "withdrawal")

    return jsonify({
        "date": report_date,
        "total_deposits": fmt_money(total_deposits),
        "total_withdrawals": fmt_money(total_withdrawals),
        "transactions": [
            {
                "id": r["id"],
                "shop": shop_label(r),
                "shop_id": r["shop_id"],
                "worker": r["worker_name"] or "—",
                "type": r["type"],
                "customer_name": r["customer_name"] or "—",
                "amount": fmt_money(r["amount"]),
                "source": r["source"],
                "created_at": r["created_at"],
            }
            for r in rows
        ],
    })


if __name__ == "__main__":
    app.run(debug=True, port=5000)
