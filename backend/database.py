import sqlite3
from pathlib import Path
from datetime import date

DB_PATH = Path(__file__).parent / "shop_management.db"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _column_exists(cur, table, column):
    cur.execute(f"PRAGMA table_info({table})")
    return any(row[1] == column for row in cur.fetchall())


def _migrate(cur):
    if not _column_exists(cur, "workers", "id_number"):
        cur.execute("ALTER TABLE workers ADD COLUMN id_number TEXT")

    if not _column_exists(cur, "daily_reports", "expenses_total"):
        cur.execute("ALTER TABLE daily_reports ADD COLUMN expenses_total REAL DEFAULT 0")

    cur.executescript("""
        CREATE TABLE IF NOT EXISTS report_expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER NOT NULL,
            description TEXT NOT NULL,
            amount REAL DEFAULT 0,
            FOREIGN KEY (report_id) REFERENCES daily_reports(id)
        );

        CREATE TABLE IF NOT EXISTS mpesa_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER,
            shop_id INTEGER NOT NULL,
            transaction_date TEXT NOT NULL,
            type TEXT NOT NULL,
            customer_name TEXT,
            amount REAL DEFAULT 0,
            notes TEXT,
            source TEXT DEFAULT 'manual',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (report_id) REFERENCES daily_reports(id),
            FOREIGN KEY (shop_id) REFERENCES shops(id)
        );
    """)


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.executescript("""
        CREATE TABLE IF NOT EXISTS shops (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            location TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS daily_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            worker_name TEXT NOT NULL,
            shift TEXT NOT NULL,
            report_date TEXT NOT NULL,
            cash_sales REAL DEFAULT 0,
            till_sales REAL DEFAULT 0,
            mpesa_float_start REAL DEFAULT 0,
            mpesa_float_end REAL DEFAULT 0,
            mpesa_cash REAL DEFAULT 0,
            goods_cost REAL DEFAULT 0,
            expenses_total REAL DEFAULT 0,
            notes TEXT,
            submitted_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (shop_id) REFERENCES shops(id)
        );

        CREATE TABLE IF NOT EXISTS goods_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER NOT NULL,
            item_name TEXT NOT NULL,
            quantity INTEGER DEFAULT 0,
            cost REAL DEFAULT 0,
            FOREIGN KEY (report_id) REFERENCES daily_reports(id)
        );

        CREATE TABLE IF NOT EXISTS workers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            id_number TEXT,
            phone TEXT,
            shop_id INTEGER NOT NULL,
            default_shift TEXT DEFAULT 'Day',
            status TEXT DEFAULT 'Active',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (shop_id) REFERENCES shops(id)
        );

        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT DEFAULT 'General',
            unit_price REAL DEFAULT 0,
            shop_id INTEGER,
            stock_level INTEGER DEFAULT 0,
            reorder_level INTEGER DEFAULT 10,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (shop_id) REFERENCES shops(id)
        );
    """)

    _migrate(cur)

    cur.execute("SELECT COUNT(*) FROM shops")
    if cur.fetchone()[0] == 0:
        shops = [
            (1, "Shop 1", "Mwea"),
            (2, "Shop 2", "Karatina"),
            (3, "Shop 3", "Nyeri Town"),
        ]
        cur.executemany("INSERT INTO shops (id, name, location) VALUES (?, ?, ?)", shops)

        today = date.today().isoformat()
        sample_reports = [
            (1, "Wanjiku M.", "Day", today, 9800, 4400, 50000, 48200, 12500, 8200, 500),
            (2, "Achieng F.", "Day", today, 8200, 4300, 42000, 38500, 9800, 6800, 300),
            (3, "Mwangi T.", "Day", today, 7260, 3930, 45000, 40800, 11200, 5400, 400),
        ]
        for r in sample_reports:
            cur.execute(
                """INSERT INTO daily_reports
                   (shop_id, worker_name, shift, report_date, cash_sales, till_sales,
                    mpesa_float_start, mpesa_float_end, mpesa_cash, goods_cost, expenses_total)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                r,
            )

    cur.execute("SELECT COUNT(*) FROM workers")
    if cur.fetchone()[0] == 0:
        workers = [
            ("Wanjiku M.", "28451234", "0712345001", 1, "Day"),
            ("Kamau J.", "30123456", "0722345002", 2, "Night"),
            ("Njoroge P.", "31234567", "0732345003", 1, "Day"),
            ("Mwangi T.", "32345678", "0742345004", 3, "Day"),
            ("Achieng F.", "33456789", "0752345005", 2, "Day"),
            ("Ouma R.", "34567890", "0762345006", 3, "Night"),
        ]
        cur.executemany(
            "INSERT INTO workers (name, id_number, phone, shop_id, default_shift) VALUES (?, ?, ?, ?, ?)",
            workers,
        )
    else:
        placeholders = [
            ("28451234", "Wanjiku M."),
            ("30123456", "Kamau J."),
            ("31234567", "Njoroge P."),
            ("32345678", "Mwangi T."),
            ("33456789", "Achieng F."),
            ("34567890", "Ouma R."),
        ]
        for id_num, name in placeholders:
            cur.execute(
                "UPDATE workers SET id_number = ? WHERE name = ? AND (id_number IS NULL OR id_number = '')",
                (id_num, name),
            )

    cur.execute("SELECT COUNT(*) FROM products")
    if cur.fetchone()[0] == 0:
        products = [
            ("Unga Jogoo 2kg", "Flour", 180, None, 72, 20),
            ("Sugar 1kg", "Sugar", 120, None, 28, 15),
            ("Cooking Oil 500ml", "Oils", 280, None, 45, 10),
            ("Rice 2kg", "Grains", 220, None, 15, 20),
            ("Bar Soap 200g", "Household", 55, None, 60, 25),
            ("Milk 500ml", "Dairy", 65, None, 38, 20),
        ]
        cur.executemany(
            "INSERT INTO products (name, category, unit_price, shop_id, stock_level, reorder_level) VALUES (?, ?, ?, ?, ?, ?)",
            products,
        )

    cur.execute("SELECT COUNT(*) FROM mpesa_transactions")
    if cur.fetchone()[0] == 0:
        today = date.today().isoformat()
        reports = cur.execute(
            "SELECT id, shop_id, worker_name FROM daily_reports WHERE report_date = ?",
            (today,),
        ).fetchall()
        sample_txns = [
            ("deposit", "Wanjiru K.", 5000),
            ("withdrawal", "Njoroge M.", 2000),
            ("deposit", "Achieng F.", 10000),
            ("withdrawal", "Kamau J.", 1500),
            ("deposit", "Mwangi T.", 3500),
            ("withdrawal", "Ouma R.", 800),
        ]
        for i, report in enumerate(reports):
            if i * 2 < len(sample_txns):
                t1 = sample_txns[i * 2]
                t2 = sample_txns[i * 2 + 1] if i * 2 + 1 < len(sample_txns) else None
                cur.execute(
                    """INSERT INTO mpesa_transactions
                       (report_id, shop_id, transaction_date, type, customer_name, amount, source)
                       VALUES (?, ?, ?, ?, ?, ?, 'manual')""",
                    (report["id"], report["shop_id"], today, t1[0], t1[1], t1[2]),
                )
                if t2:
                    cur.execute(
                        """INSERT INTO mpesa_transactions
                           (report_id, shop_id, transaction_date, type, customer_name, amount, source)
                           VALUES (?, ?, ?, ?, ?, ?, 'manual')""",
                        (report["id"], report["shop_id"], today, t2[0], t2[1], t2[2]),
                    )

    conn.commit()
    conn.close()
