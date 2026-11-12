"""A small CRM in SQLite: named fixture customers the evaluation scenarios refer to, plus seeded filler."""
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

TODAY = date(2026, 11, 1)  # fixed, so policy windows give the same answer every run

SCHEMA = """
CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT, email TEXT, phone TEXT, plan TEXT,
                       subscription TEXT, renewed_on TEXT, annual_price REAL, cancelled INTEGER DEFAULT 0);
CREATE TABLE orders (id TEXT PRIMARY KEY, account_id TEXT, item TEXT, price REAL, status TEXT,
                     delivered_on TEXT, opened INTEGER, damaged INTEGER, tracking_updated_on TEXT,
                     address TEXT);
CREATE TABLE cases (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT, order_id TEXT, category TEXT,
                    priority TEXT, summary TEXT);
CREATE TABLE refunds (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, amount REAL, reason TEXT);
CREATE TABLE password_resets (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT, sent_to TEXT);
"""


def days_ago(n: int | None) -> str | None:
    return None if n is None else (TODAY - timedelta(days=n)).isoformat()


ACCOUNTS = [
    ("A-1001", "Maya Chen", "maya.chen@example.com", "+1-415-555-0101", "basic", "monthly", None, None),
    ("A-1002", "Daniel Ortiz", "daniel.ortiz@example.com", "+1-415-555-0102", "pro", "monthly", None, None),
    ("A-1003", "Priya Nair", "priya.nair@example.com", "+1-206-555-0103", "basic", "monthly", None, None),
    ("A-1004", "Tom Becker", "tom.becker@example.com", "+1-212-555-0104", "basic", "monthly", None, None),
    ("A-1005", "Aisha Khan", "aisha.khan@example.com", "+1-312-555-0105", "pro", "monthly", None, None),
    ("A-1006", "Lucas Silva", "lucas.silva@example.com", "+1-646-555-0106", "basic", "monthly", None, None),
    ("A-1007", "Emma Wright", "emma.wright@example.com", "+1-415-555-0107", "pro", "annual", days_ago(31), 120.0),
    ("A-1008", "Noah Fischer", "noah.fischer@example.com", "+1-503-555-0108", "basic", "monthly", None, None),
]

# id, account, item, price, status, delivered (days ago), opened, damaged, tracking updated (days ago), address
ORDERS = [
    ("O-5001", "A-1001", "Smart Thermostat", 129.00, "delivered", 12, 0, 0, None, "12 Oak St, San Francisco"),
    ("O-5002", "A-1001", "Indoor Camera", 89.00, "delivered", 52, 1, 0, None, "12 Oak St, San Francisco"),
    ("O-5003", "A-1002", "Laptop Dock Pro", 649.00, "delivered", 7, 0, 0, None, "4 Pine Ave, Oakland"),
    ("O-5004", "A-1003", "Bookshelf Speaker", 199.00, "delivered", 10, 1, 0, None, "88 Lake Rd, Seattle"),
    ("O-5005", "A-1003", "Wireless Earbuds", 79.00, "delivered", 27, 1, 0, None, "88 Lake Rd, Seattle"),
    ("O-5006", "A-1004", "Mesh Router", 159.00, "shipped", None, 0, 0, 8, "301 5th Ave, New York"),
    ("O-5007", "A-1004", "USB-C Cable", 19.00, "processing", None, 0, 0, None, "301 5th Ave, New York"),
    ("O-5008", "A-1005", "Power Bank", 59.00, "delivered", 4, 1, 1, None, "9 Elm St, Chicago"),
    ("O-5009", "A-1006", "Smart Plug", 25.00, "shipped", None, 0, 0, 2, "77 Bay St, Brooklyn"),
    ("O-5010", "A-1005", "Home Hub", 299.00, "delivered", 610, 1, 0, None, "9 Elm St, Chicago"),
    ("O-5011", "A-1006", "Battery Pack", 89.00, "delivered", 17, 1, 0, None, "77 Bay St, Brooklyn"),
    ("O-5012", "A-1008", "Door Sensor", 39.00, "delivered", 400, 1, 0, None, "2 Hill Ct, Portland"),
]

ITEMS = ["Smart Bulb", "Door Sensor", "Indoor Camera", "Smart Plug", "Mesh Router", "Power Bank", "Thermostat"]


def build(path: Path | str, filler_accounts: int = 200, seed: int = 7) -> Path:
    path = Path(path)
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO accounts (id, name, email, phone, plan, subscription, renewed_on, annual_price) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ACCOUNTS)
    for oid, acct, item, price, status, delivered, opened, damaged, tracked, addr in ORDERS:
        db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (oid, acct, item, price, status, days_ago(delivered), opened, damaged, days_ago(tracked), addr))
    rng = random.Random(seed)
    for i in range(filler_accounts):
        aid = f"A-{2000 + i}"
        db.execute("INSERT INTO accounts (id, name, email, phone, plan, subscription) VALUES (?, ?, ?, ?, ?, ?)",
                   (aid, f"Customer {i}", f"customer{i}@example.net", f"+1-555-01{i:03d}",
                    rng.choice(["basic", "pro"]), "monthly"))
        for j in range(rng.randint(1, 4)):
            db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, 'delivered', ?, ?, 0, NULL, ?)",
                       (f"O-{7000 + i * 4 + j}", aid, rng.choice(ITEMS), round(rng.uniform(15, 400), 2),
                        days_ago(rng.randint(1, 500)), rng.randint(0, 1), f"{rng.randint(1, 999)} Main St"))
    db.commit()
    db.close()
    return path
