"""Слой работы с SQLite: схема, начальные данные и все запросы."""
from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timedelta
from typing import Any, Optional, Sequence

import config

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None

ACTIVE_STATUSES = ("booked", "confirmed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS masters (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    tg_id       INTEGER,
    about       TEXT DEFAULT '',
    is_active   INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS services (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT NOT NULL,
    duration_min      INTEGER NOT NULL,
    buffer_min        INTEGER NOT NULL DEFAULT 10,
    price             REAL NOT NULL DEFAULT 0,
    remind_after_days INTEGER NOT NULL DEFAULT 30,
    sort_order        INTEGER NOT NULL DEFAULT 100,
    is_active         INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS clients (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id       INTEGER UNIQUE,
    name        TEXT,
    username    TEXT,
    phone       TEXT,
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TEXT,
    is_blocked  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS work_schedule (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id   INTEGER NOT NULL,
    weekday     INTEGER NOT NULL,          -- 0 = понедельник
    start_time  TEXT NOT NULL DEFAULT '10:00',
    end_time    TEXT NOT NULL DEFAULT '19:00',
    is_working  INTEGER NOT NULL DEFAULT 1,
    UNIQUE(master_id, weekday)
);

CREATE TABLE IF NOT EXISTS schedule_exceptions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id   INTEGER NOT NULL,
    day         TEXT NOT NULL,             -- YYYY-MM-DD
    kind        TEXT NOT NULL,             -- dayoff | custom | break
    start_time  TEXT,
    end_time    TEXT,
    comment     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_exc_day ON schedule_exceptions(master_id, day);

CREATE TABLE IF NOT EXISTS appointments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id    INTEGER,
    master_id    INTEGER NOT NULL,
    service_id   INTEGER,
    start_at     TEXT NOT NULL,            -- 'YYYY-MM-DD HH:MM'
    end_at       TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'booked',
    source       TEXT NOT NULL DEFAULT 'bot',
    price        REAL,
    comment      TEXT NOT NULL DEFAULT '',
    client_name  TEXT,
    client_phone TEXT,
    created_at   TEXT,
    created_by   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_app_start ON appointments(master_id, start_at);
CREATE INDEX IF NOT EXISTS idx_app_client ON appointments(client_id, start_at);

CREATE TABLE IF NOT EXISTS waitlist (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id   INTEGER NOT NULL,
    master_id   INTEGER,
    service_id  INTEGER,
    day         TEXT,                      -- желаемая дата (может быть NULL = любая)
    is_active   INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_id INTEGER,
    client_id      INTEGER,
    kind           TEXT NOT NULL,          -- 24h | 2h | revisit | deadslot | waitlist
    sent_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_notif ON notifications(appointment_id, kind);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

DEFAULT_SERVICES = [
    # name, duration, buffer, price, remind_after_days, sort
    ("Женская стрижка", 60, 10, 120, 45, 10),
    ("Мужская стрижка", 40, 10, 80, 28, 20),
    ("Детская стрижка", 30, 10, 60, 35, 30),
    ("Стрижка чёлки", 15, 5, 30, 21, 40),
    ("Окрашивание в один тон", 120, 15, 250, 45, 50),
    ("Мелирование", 180, 15, 400, 60, 60),
    ("Укладка", 45, 10, 100, 14, 70),
    ("Мытьё головы + уход", 30, 10, 70, 30, 80),
]


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
    return _conn


def q(sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
    with _lock:
        return conn().execute(sql, params).fetchall()


def q1(sql: str, params: Sequence[Any] = ()) -> Optional[sqlite3.Row]:
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql: str, params: Sequence[Any] = ()) -> int:
    with _lock:
        cur = conn().execute(sql, params)
        conn().commit()
        return cur.lastrowid or 0


def init_db() -> None:
    with _lock:
        conn().executescript(SCHEMA)
        conn().commit()

    if not q1("SELECT id FROM masters LIMIT 1"):
        mid = ex("INSERT INTO masters(name, about, is_active) VALUES(?,?,1)",
                 ("Мастер", "Парикмахер-стилист"))
        for wd in range(7):
            is_working = 0 if wd == 6 else 1  # воскресенье выходной
            ex("INSERT OR IGNORE INTO work_schedule(master_id, weekday, start_time, end_time, is_working)"
               " VALUES(?,?,?,?,?)", (mid, wd, "10:00", "19:00", is_working))

    if not q1("SELECT id FROM services LIMIT 1"):
        for name, dur, buf, price, rem, order_ in DEFAULT_SERVICES:
            ex("INSERT INTO services(name, duration_min, buffer_min, price, remind_after_days, sort_order)"
               " VALUES(?,?,?,?,?,?)", (name, dur, buf, price, rem, order_))


# ---------------------------------------------------------------- settings

def setting(key: str, default: str = "") -> str:
    row = q1("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    ex("INSERT INTO settings(key, value) VALUES(?,?) "
       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


# ---------------------------------------------------------------- masters

def masters(active_only: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM masters"
    if active_only:
        sql += " WHERE is_active=1"
    return q(sql + " ORDER BY id")


def master(master_id: int) -> Optional[sqlite3.Row]:
    return q1("SELECT * FROM masters WHERE id=?", (master_id,))


def add_master(name: str) -> int:
    mid = ex("INSERT INTO masters(name) VALUES(?)", (name,))
    for wd in range(7):
        ex("INSERT OR IGNORE INTO work_schedule(master_id, weekday, start_time, end_time, is_working)"
           " VALUES(?,?,?,?,?)", (mid, wd, "10:00", "19:00", 0 if wd == 6 else 1))
    return mid


# ---------------------------------------------------------------- services

def services(active_only: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM services"
    if active_only:
        sql += " WHERE is_active=1"
    return q(sql + " ORDER BY sort_order, id")


def service(service_id: int) -> Optional[sqlite3.Row]:
    return q1("SELECT * FROM services WHERE id=?", (service_id,))


def add_service(name: str, duration: int, price: float, buffer_min: int, remind_days: int) -> int:
    return ex("INSERT INTO services(name, duration_min, buffer_min, price, remind_after_days)"
              " VALUES(?,?,?,?,?)", (name, duration, buffer_min, price, remind_days))


def update_service(service_id: int, **fields) -> None:
    allowed = {"name", "duration_min", "buffer_min", "price", "remind_after_days", "is_active", "sort_order"}
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            vals.append(v)
    if sets:
        vals.append(service_id)
        ex(f"UPDATE services SET {', '.join(sets)} WHERE id=?", vals)


# ---------------------------------------------------------------- clients

def get_or_create_client(tg_id: int, name: str, username: str = "") -> sqlite3.Row:
    row = q1("SELECT * FROM clients WHERE tg_id=?", (tg_id,))
    if row:
        if (row["name"] or "") != name or (row["username"] or "") != username:
            ex("UPDATE clients SET name=?, username=? WHERE id=?", (name, username, row["id"]))
            row = q1("SELECT * FROM clients WHERE id=?", (row["id"],))
        return row
    ex("INSERT INTO clients(tg_id, name, username, created_at) VALUES(?,?,?,?)",
       (tg_id, name, username, config.now().isoformat(" ", "seconds")))
    return q1("SELECT * FROM clients WHERE tg_id=?", (tg_id,))


def client(client_id: int) -> Optional[sqlite3.Row]:
    return q1("SELECT * FROM clients WHERE id=?", (client_id,))


def client_by_tg(tg_id: int) -> Optional[sqlite3.Row]:
    return q1("SELECT * FROM clients WHERE tg_id=?", (tg_id,))


def set_client_phone(client_id: int, phone: str) -> None:
    ex("UPDATE clients SET phone=? WHERE id=?", (phone, client_id))


def set_client_notes(client_id: int, notes: str) -> None:
    ex("UPDATE clients SET notes=? WHERE id=?", (notes, client_id))


def search_clients(text: str, limit: int = 20) -> list[sqlite3.Row]:
    like = f"%{text.strip()}%"
    return q("SELECT * FROM clients WHERE name LIKE ? OR phone LIKE ? OR username LIKE ? "
             "ORDER BY id DESC LIMIT ?", (like, like, like, limit))


def all_clients() -> list[sqlite3.Row]:
    return q("SELECT * FROM clients ORDER BY id")


def client_stats(client_id: int) -> dict:
    row = q1(
        "SELECT COUNT(*) AS visits, COALESCE(SUM(COALESCE(price,0)),0) AS total, MAX(start_at) AS last "
        "FROM appointments WHERE client_id=? AND status IN ('done','confirmed','booked')",
        (client_id,))
    visits = row["visits"] or 0
    total = row["total"] or 0
    return {
        "visits": visits,
        "total": total,
        "avg": (total / visits) if visits else 0,
        "last": row["last"],
    }


# ---------------------------------------------------------------- schedule

def week_schedule(master_id: int) -> list[sqlite3.Row]:
    return q("SELECT * FROM work_schedule WHERE master_id=? ORDER BY weekday", (master_id,))


def day_schedule(master_id: int, weekday: int) -> Optional[sqlite3.Row]:
    return q1("SELECT * FROM work_schedule WHERE master_id=? AND weekday=?", (master_id, weekday))


def set_day_schedule(master_id: int, weekday: int, start: str, end: str, is_working: int) -> None:
    ex("INSERT INTO work_schedule(master_id, weekday, start_time, end_time, is_working) VALUES(?,?,?,?,?) "
       "ON CONFLICT(master_id, weekday) DO UPDATE SET start_time=excluded.start_time, "
       "end_time=excluded.end_time, is_working=excluded.is_working",
       (master_id, weekday, start, end, is_working))


def exceptions_for_day(master_id: int, day: date) -> list[sqlite3.Row]:
    return q("SELECT * FROM schedule_exceptions WHERE master_id=? AND day=?",
             (master_id, day.isoformat()))


def add_exception(master_id: int, day: date, kind: str, start: str | None = None,
                  end: str | None = None, comment: str = "") -> int:
    return ex("INSERT INTO schedule_exceptions(master_id, day, kind, start_time, end_time, comment)"
              " VALUES(?,?,?,?,?,?)", (master_id, day.isoformat(), kind, start, end, comment))


def delete_exception(exc_id: int) -> None:
    ex("DELETE FROM schedule_exceptions WHERE id=?", (exc_id,))


def upcoming_exceptions(master_id: int, limit: int = 20) -> list[sqlite3.Row]:
    return q("SELECT * FROM schedule_exceptions WHERE master_id=? AND day>=? ORDER BY day LIMIT ?",
             (master_id, config.now().date().isoformat(), limit))


# ---------------------------------------------------------------- appointments

APPOINTMENT_JOIN = """
SELECT a.*, s.name AS service_name, s.duration_min, s.remind_after_days,
       m.name AS master_name, c.tg_id AS client_tg, c.name AS client_db_name,
       c.phone AS client_db_phone
FROM appointments a
LEFT JOIN services s ON s.id = a.service_id
LEFT JOIN masters  m ON m.id = a.master_id
LEFT JOIN clients  c ON c.id = a.client_id
"""


def appointment(app_id: int) -> Optional[sqlite3.Row]:
    return q1(APPOINTMENT_JOIN + " WHERE a.id=?", (app_id,))


def appointments_between(start: datetime, end: datetime, master_id: int | None = None,
                         only_active: bool = True) -> list[sqlite3.Row]:
    sql = APPOINTMENT_JOIN + " WHERE a.start_at >= ? AND a.start_at < ?"
    params: list[Any] = [start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M")]
    if master_id:
        sql += " AND a.master_id=?"
        params.append(master_id)
    if only_active:
        sql += " AND a.status IN ('booked','confirmed')"
    return q(sql + " ORDER BY a.start_at", params)


def day_appointments(master_id: int, day: date, only_active: bool = True) -> list[sqlite3.Row]:
    sql = APPOINTMENT_JOIN + " WHERE a.master_id=? AND a.start_at LIKE ?"
    params: list[Any] = [master_id, f"{day.isoformat()}%"]
    if only_active:
        sql += " AND a.status IN ('booked','confirmed')"
    return q(sql + " ORDER BY a.start_at", params)


def create_appointment(*, client_id: int | None, master_id: int, service_id: int | None,
                       start_at: datetime, end_at: datetime, source: str = "bot",
                       price: float | None = None, comment: str = "",
                       client_name: str | None = None, client_phone: str | None = None,
                       created_by: int | None = None) -> int:
    return ex(
        "INSERT INTO appointments(client_id, master_id, service_id, start_at, end_at, status, source,"
        " price, comment, client_name, client_phone, created_at, created_by)"
        " VALUES(?,?,?,?,?,'booked',?,?,?,?,?,?,?)",
        (client_id, master_id, service_id,
         start_at.strftime("%Y-%m-%d %H:%M"), end_at.strftime("%Y-%m-%d %H:%M"),
         source, price, comment, client_name, client_phone,
         config.now().isoformat(" ", "seconds"), created_by))


def set_status(app_id: int, status: str) -> None:
    ex("UPDATE appointments SET status=? WHERE id=?", (status, app_id))


def move_appointment(app_id: int, start_at: datetime, end_at: datetime) -> None:
    ex("UPDATE appointments SET start_at=?, end_at=?, status='booked' WHERE id=?",
       (start_at.strftime("%Y-%m-%d %H:%M"), end_at.strftime("%Y-%m-%d %H:%M"), app_id))
    ex("DELETE FROM notifications WHERE appointment_id=? AND kind IN ('24h','2h')", (app_id,))


def update_appointment(app_id: int, **fields) -> None:
    allowed = {"price", "comment", "client_name", "client_phone", "service_id", "master_id", "status"}
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            vals.append(v)
    if sets:
        vals.append(app_id)
        ex(f"UPDATE appointments SET {', '.join(sets)} WHERE id=?", vals)


def client_appointments(client_id: int, upcoming: bool = True, limit: int = 20) -> list[sqlite3.Row]:
    nowstr = config.now().strftime("%Y-%m-%d %H:%M")
    if upcoming:
        return q(APPOINTMENT_JOIN + " WHERE a.client_id=? AND a.end_at>=? AND a.status IN ('booked','confirmed')"
                 " ORDER BY a.start_at LIMIT ?", (client_id, nowstr, limit))
    return q(APPOINTMENT_JOIN + " WHERE a.client_id=? AND a.start_at<? ORDER BY a.start_at DESC LIMIT ?",
             (client_id, nowstr, limit))


def last_done_appointment(client_id: int) -> Optional[sqlite3.Row]:
    return q1(APPOINTMENT_JOIN + " WHERE a.client_id=? AND a.status IN ('done','confirmed','booked')"
              " AND a.start_at < ? ORDER BY a.start_at DESC LIMIT 1",
              (client_id, config.now().strftime("%Y-%m-%d %H:%M")))


def finish_past_appointments() -> int:
    nowstr = config.now().strftime("%Y-%m-%d %H:%M")
    with _lock:
        cur = conn().execute(
            "UPDATE appointments SET status='done' WHERE end_at < ? AND status IN ('booked','confirmed')",
            (nowstr,))
        conn().commit()
        return cur.rowcount


# ---------------------------------------------------------------- waitlist

def add_waitlist(client_id: int, master_id: int | None, service_id: int | None, day: date | None) -> int:
    return ex("INSERT INTO waitlist(client_id, master_id, service_id, day, created_at) VALUES(?,?,?,?,?)",
              (client_id, master_id, service_id, day.isoformat() if day else None,
               config.now().isoformat(" ", "seconds")))


def waitlist_for(master_id: int, day: date) -> list[sqlite3.Row]:
    return q("SELECT w.*, c.tg_id, c.name AS client_name, s.name AS service_name "
             "FROM waitlist w JOIN clients c ON c.id=w.client_id "
             "LEFT JOIN services s ON s.id=w.service_id "
             "WHERE w.is_active=1 AND (w.master_id IS NULL OR w.master_id=?) "
             "AND (w.day IS NULL OR w.day=?) ORDER BY w.created_at",
             (master_id, day.isoformat()))


def active_waitlist() -> list[sqlite3.Row]:
    return q("SELECT w.*, c.tg_id, c.name AS client_name, s.name AS service_name "
             "FROM waitlist w JOIN clients c ON c.id=w.client_id "
             "LEFT JOIN services s ON s.id=w.service_id WHERE w.is_active=1 ORDER BY w.created_at")


def close_waitlist(wid: int) -> None:
    ex("UPDATE waitlist SET is_active=0 WHERE id=?", (wid,))


def client_waitlist(client_id: int) -> list[sqlite3.Row]:
    return q("SELECT w.*, s.name AS service_name FROM waitlist w LEFT JOIN services s ON s.id=w.service_id "
             "WHERE w.client_id=? AND w.is_active=1", (client_id,))


# ---------------------------------------------------------------- notifications

def was_sent(kind: str, appointment_id: int | None = None, client_id: int | None = None,
             within_days: int | None = None) -> bool:
    sql = "SELECT id FROM notifications WHERE kind=?"
    params: list[Any] = [kind]
    if appointment_id is not None:
        sql += " AND appointment_id=?"
        params.append(appointment_id)
    if client_id is not None:
        sql += " AND client_id=?"
        params.append(client_id)
    if within_days is not None:
        sql += " AND sent_at >= ?"
        params.append((config.now() - timedelta(days=within_days)).isoformat(" ", "seconds"))
    return q1(sql + " LIMIT 1", params) is not None


def mark_sent(kind: str, appointment_id: int | None = None, client_id: int | None = None) -> None:
    ex("INSERT INTO notifications(appointment_id, client_id, kind, sent_at) VALUES(?,?,?,?)",
       (appointment_id, client_id, kind, config.now().isoformat(" ", "seconds")))


# ---------------------------------------------------------------- analytics

def stats(days: int = 30) -> dict:
    since = (config.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
    total = q1("SELECT COUNT(*) n FROM appointments WHERE start_at>=?", (since,))["n"]
    done = q1("SELECT COUNT(*) n, COALESCE(SUM(COALESCE(price,0)),0) s FROM appointments "
              "WHERE start_at>=? AND status='done'", (since,))
    cancelled = q1("SELECT COUNT(*) n FROM appointments WHERE start_at>=? AND status='cancelled'", (since,))["n"]
    no_show = q1("SELECT COUNT(*) n FROM appointments WHERE start_at>=? AND status='no_show'", (since,))["n"]
    new_clients = q1("SELECT COUNT(*) n FROM clients WHERE created_at>=?", (since,))["n"]
    by_source = q("SELECT source, COUNT(*) n FROM appointments WHERE start_at>=? GROUP BY source ORDER BY n DESC",
                  (since,))
    top_services = q("SELECT s.name, COUNT(*) n, COALESCE(SUM(COALESCE(a.price,0)),0) sum "
                     "FROM appointments a LEFT JOIN services s ON s.id=a.service_id "
                     "WHERE a.start_at>=? AND a.status='done' GROUP BY a.service_id ORDER BY n DESC LIMIT 5",
                     (since,))
    revenue = done["s"] or 0
    dn = done["n"] or 0
    return {
        "days": days, "total": total, "done": dn, "revenue": revenue,
        "avg_check": (revenue / dn) if dn else 0,
        "cancelled": cancelled, "no_show": no_show, "new_clients": new_clients,
        "by_source": by_source, "top_services": top_services,
    }


def churn_clients(days: int | None = None, limit: int = 100) -> list[sqlite3.Row]:
    """Клиенты, которые давно не были (для рассылок по мёртвым окнам)."""
    days = days or config.CHURN_DAYS
    border = (config.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
    nowstr = config.now().strftime("%Y-%m-%d %H:%M")
    return q(
        "SELECT c.*, MAX(a.start_at) AS last_visit FROM clients c "
        "JOIN appointments a ON a.client_id=c.id AND a.status IN ('done','confirmed','booked') "
        "WHERE c.tg_id IS NOT NULL AND c.is_blocked=0 "
        "GROUP BY c.id HAVING MAX(a.start_at) < ? "
        "AND (SELECT COUNT(*) FROM appointments f WHERE f.client_id=c.id AND f.start_at>=? "
        "     AND f.status IN ('booked','confirmed'))=0 "
        "ORDER BY last_visit DESC LIMIT ?", (border, nowstr, limit))


def export_rows() -> list[sqlite3.Row]:
    return q(APPOINTMENT_JOIN + " ORDER BY a.start_at")
