"""
Data layer for FixRoute, built on plain sqlite3 (no ORM dependency required
beyond Flask + Werkzeug, which ship together).

Order lifecycle:
    PENDING_PAYMENT  -> request created, not paid yet
    AWAITING_PICKUP  -> paid, sitting in the open job queue for drivers
    PICKUP_ASSIGNED  -> a driver claimed the pickup leg
    PICKED_UP        -> driver has the device, en route to the repair store
    AT_STORE         -> device dropped off at the repair store
    IN_REPAIR        -> store/admin marked repair as started
    REPAIR_COMPLETE  -> repair finished, ready for the return trip
    DELIVERY_ASSIGNED-> a driver claimed the delivery-back leg
    OUT_FOR_DELIVERY -> driver has the device, en route to the customer
    DELIVERED        -> device is back at the owner's residence
"""
import sqlite3
import math
from datetime import datetime
from types import SimpleNamespace

from flask import g, current_app
from werkzeug.security import generate_password_hash

DB_PATH = "fixroute.db"

STATUS_FLOW = [
    ("PENDING_PAYMENT", "Awaiting payment", 0),
    ("AWAITING_PICKUP", "Order placed", 0),
    ("PICKUP_ASSIGNED", "Driver on the way", 1),
    ("PICKED_UP", "Picked up", 1),
    ("AT_STORE", "At repair store", 2),
    ("IN_REPAIR", "Repair in progress", 2),
    ("REPAIR_COMPLETE", "Repair complete", 3),
    ("DELIVERY_ASSIGNED", "Return driver on the way", 4),
    ("OUT_FOR_DELIVERY", "Out for delivery", 4),
    ("DELIVERED", "Delivered home", 5),
]
STATUS_LABELS = {code: label for code, label, _ in STATUS_FLOW}
STATUS_STAGE = {code: stage for code, _, stage in STATUS_FLOW}
STAGE_NAMES = ["Requested", "Picked up", "At store", "Repaired", "Returning", "Delivered"]

DEVICE_PRICES = {
    "Smartphone": 79.0,
    "Laptop": 129.0,
    "Tablet": 99.0,
    "Desktop PC": 149.0,
    "Game Console": 89.0,
    "Smartwatch": 59.0,
    "Other": 99.0,
}


def haversine_miles(lat1, lng1, lat2, lng2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ------------------------------------------------------------- connection --

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DB_PATH"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    phone TEXT,
    address TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repair_stores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    address TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    phone TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES users(id),
    store_id INTEGER NOT NULL REFERENCES repair_stores(id),
    pickup_driver_id INTEGER REFERENCES users(id),
    delivery_driver_id INTEGER REFERENCES users(id),
    device_type TEXT NOT NULL,
    issue_description TEXT NOT NULL,
    address TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING_PAYMENT',
    amount REAL NOT NULL,
    payment_status TEXT NOT NULL DEFAULT 'unpaid',
    card_last4 TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def init_db(app):
    with app.app_context():
        db = get_db()
        db.executescript(SCHEMA)
        db.commit()
        _seed_data(db)


def _seed_data(db):
    if db.execute("SELECT 1 FROM repair_stores LIMIT 1").fetchone() is None:
        stores = [
            ("FixRoute Euless Hub", "300 W Airport Fwy, Euless, TX", 32.8371, -97.0819, "(817) 555-0110"),
            ("FixRoute Bedford Depot", "1801 Airport Fwy, Bedford, TX", 32.8446, -97.1431, "(817) 555-0122"),
            ("FixRoute Hurst Station", "851 Grapevine Hwy, Hurst, TX", 32.8235, -97.1706, "(817) 555-0133"),
            ("FixRoute Arlington Center", "2401 E Lamar Blvd, Arlington, TX", 32.7357, -97.1081, "(817) 555-0144"),
        ]
        db.executemany(
            "INSERT INTO repair_stores (name, address, lat, lng, phone) VALUES (?,?,?,?,?)",
            stores,
        )

    if db.execute("SELECT 1 FROM users WHERE email=?", ("admin@fixroute.demo",)).fetchone() is None:
        db.execute(
            "INSERT INTO users (name, email, password_hash, role, phone, address, created_at) VALUES (?,?,?,?,?,?,?)",
            ("Ops Admin", "admin@fixroute.demo", generate_password_hash("admin123"),
             "admin", "(817) 555-0100", "HQ", datetime.utcnow().isoformat()),
        )
    if db.execute("SELECT 1 FROM users WHERE email=?", ("driver@fixroute.demo",)).fetchone() is None:
        db.execute(
            "INSERT INTO users (name, email, password_hash, role, phone, address, created_at) VALUES (?,?,?,?,?,?,?)",
            ("Demo Driver", "driver@fixroute.demo", generate_password_hash("driver123"),
             "driver", "(817) 555-0199", "Euless, TX", datetime.utcnow().isoformat()),
        )
    db.commit()


# ------------------------------------------------------------------ users --

def create_user(name, email, password_hash, role, phone, address):
    db = get_db()
    cur = db.execute(
        "INSERT INTO users (name, email, password_hash, role, phone, address, created_at) VALUES (?,?,?,?,?,?,?)",
        (name, email, password_hash, role, phone, address, datetime.utcnow().isoformat()),
    )
    db.commit()
    return cur.lastrowid


def get_user_by_email(email):
    db = get_db()
    return db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()


def get_user_by_id(user_id):
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


# ----------------------------------------------------------------- stores --

def get_all_stores():
    db = get_db()
    return db.execute("SELECT * FROM repair_stores").fetchall()


def get_store(store_id):
    db = get_db()
    return db.execute("SELECT * FROM repair_stores WHERE id=?", (store_id,)).fetchone()


def nearest_store(lat, lng):
    stores = get_all_stores()
    if not stores:
        return None
    return min(stores, key=lambda s: haversine_miles(lat, lng, s["lat"], s["lng"]))


def create_store(name, address, phone, lat, lng):
    db = get_db()
    db.execute(
        "INSERT INTO repair_stores (name, address, lat, lng, phone) VALUES (?,?,?,?,?)",
        (name, address, lat, lng, phone),
    )
    db.commit()


# ----------------------------------------------------------------- orders --

def _order_view(row):
    """Wrap a raw orders row with joined customer/store/driver info and
    convenience properties, so templates can use dot-notation like an ORM."""
    if row is None:
        return None
    o = SimpleNamespace(**dict(row))
    o.status_label = STATUS_LABELS.get(o.status, o.status)
    o.stage = STATUS_STAGE.get(o.status, 0)
    o.created_at = datetime.fromisoformat(o.created_at)
    o.updated_at = datetime.fromisoformat(o.updated_at)

    customer = get_user_by_id(o.customer_id)
    o.customer = SimpleNamespace(**dict(customer)) if customer else None

    store = get_store(o.store_id)
    o.store = SimpleNamespace(**dict(store)) if store else None

    o.pickup_driver = None
    if o.pickup_driver_id:
        d = get_user_by_id(o.pickup_driver_id)
        o.pickup_driver = SimpleNamespace(**dict(d)) if d else None

    o.delivery_driver = None
    if o.delivery_driver_id:
        d = get_user_by_id(o.delivery_driver_id)
        o.delivery_driver = SimpleNamespace(**dict(d)) if d else None

    return o


def create_order(customer_id, store_id, device_type, issue_description, address, lat, lng, amount):
    db = get_db()
    now = datetime.utcnow().isoformat()
    cur = db.execute(
        """INSERT INTO orders
           (customer_id, store_id, device_type, issue_description, address, lat, lng,
            status, amount, payment_status, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?, 'PENDING_PAYMENT', ?, 'unpaid', ?, ?)""",
        (customer_id, store_id, device_type, issue_description, address, lat, lng, amount, now, now),
    )
    db.commit()
    return cur.lastrowid


def get_order(order_id):
    db = get_db()
    row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    return _order_view(row)


def list_orders_by_customer(customer_id):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM orders WHERE customer_id=? ORDER BY created_at DESC", (customer_id,)
    ).fetchall()
    return [_order_view(r) for r in rows]


def list_orders_all():
    db = get_db()
    rows = db.execute("SELECT * FROM orders ORDER BY created_at DESC").fetchall()
    return [_order_view(r) for r in rows]


def list_pickup_jobs():
    db = get_db()
    rows = db.execute(
        "SELECT * FROM orders WHERE status='AWAITING_PICKUP' ORDER BY created_at"
    ).fetchall()
    return [_order_view(r) for r in rows]


def list_delivery_jobs():
    db = get_db()
    rows = db.execute(
        "SELECT * FROM orders WHERE status='REPAIR_COMPLETE' ORDER BY updated_at"
    ).fetchall()
    return [_order_view(r) for r in rows]


def list_my_active_jobs(driver_id):
    db = get_db()
    rows = db.execute(
        """SELECT * FROM orders
           WHERE (pickup_driver_id=? AND status IN
                    ('PICKUP_ASSIGNED','PICKED_UP','AT_STORE','IN_REPAIR'))
              OR (delivery_driver_id=? AND status IN ('DELIVERY_ASSIGNED','OUT_FOR_DELIVERY'))
           ORDER BY updated_at DESC""",
        (driver_id, driver_id),
    ).fetchall()
    return [_order_view(r) for r in rows]


def _touch_order(db, order_id, **fields):
    fields["updated_at"] = datetime.utcnow().isoformat()
    cols = ", ".join(f"{k}=?" for k in fields)
    db.execute(f"UPDATE orders SET {cols} WHERE id=?", (*fields.values(), order_id))
    db.commit()


def mark_paid(order_id, card_last4):
    db = get_db()
    _touch_order(db, order_id, payment_status="paid", card_last4=card_last4, status="AWAITING_PICKUP")


def claim_pickup(order_id, driver_id):
    db = get_db()
    _touch_order(db, order_id, pickup_driver_id=driver_id, status="PICKUP_ASSIGNED")


def claim_delivery(order_id, driver_id):
    db = get_db()
    _touch_order(db, order_id, delivery_driver_id=driver_id, status="DELIVERY_ASSIGNED")


def set_status(order_id, status):
    db = get_db()
    _touch_order(db, order_id, status=status)
