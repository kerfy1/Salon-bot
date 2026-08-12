"""Расчёт свободных слотов, форматирование и вспомогательные функции."""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta
from typing import Iterable, Optional

import config
import db

log = logging.getLogger(__name__)

DT_FMT = "%Y-%m-%d %H:%M"

STATUS_RU = {
    "booked": "🕐 записан",
    "confirmed": "✅ подтверждена",
    "done": "☑️ выполнена",
    "cancelled": "❌ отменена",
    "no_show": "🚫 не пришёл",
}

SOURCE_RU = {
    "bot": "Telegram-бот",
    "admin": "Админ",
    "phone": "Звонок",
    "whatsapp": "WhatsApp",
    "viber": "Viber",
    "telegram": "Личный Telegram",
    "instagram": "Instagram",
    "booksy": "Booksy",
    "walkin": "Пришёл без записи",
}


# ------------------------------------------------------------------ parsing

def parse_dt(s: str) -> datetime:
    return datetime.strptime(s[:16], DT_FMT)


def fmt_dt(dt: datetime) -> str:
    return dt.strftime(DT_FMT)


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def parse_user_date(text: str) -> Optional[date]:
    """Принимает 05.08.2026, 5.8.26, 2026-08-05, 'сегодня', 'завтра'."""
    t = text.strip().lower()
    today = config.now().date()
    if t in ("сегодня", "today"):
        return today
    if t in ("завтра", "tomorrow"):
        return today + timedelta(days=1)
    if t in ("послезавтра",):
        return today + timedelta(days=2)
    m = re.fullmatch(r"(\d{1,2})[.\-/](\d{1,2})(?:[.\-/](\d{2,4}))?", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        year = today.year if not y else (int(y) + 2000 if len(y) == 2 else int(y))
        try:
            return date(year, mo, d)
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse_user_time(text: str) -> Optional[time]:
    m = re.fullmatch(r"(\d{1,2})[:. ]?(\d{2})", text.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if 0 <= h < 24 and 0 <= mi < 60:
        return time(h, mi)
    return None


# ------------------------------------------------------------------ display

def human_day(d: date) -> str:
    today = config.now().date()
    prefix = ""
    if d == today:
        prefix = "сегодня, "
    elif d == today + timedelta(days=1):
        prefix = "завтра, "
    return f"{prefix}{d.day} {config.MONTHS_RU[d.month - 1]} ({config.WEEKDAYS_RU[d.weekday()]})"


def human_dt(dt: datetime) -> str:
    return f"{human_day(dt.date())} в {dt.strftime('%H:%M')}"


def money(value: float | None) -> str:
    if not value:
        return "—"
    v = float(value)
    s = f"{v:.0f}" if abs(v - round(v)) < 0.01 else f"{v:.2f}"
    return f"{s} {config.CURRENCY}"


def app_client_name(app) -> str:
    return (app["client_db_name"] or app["client_name"] or "Клиент").strip()


def app_client_contact(app) -> str:
    phone = app["client_db_phone"] or app["client_phone"] or ""
    return phone


def describe_appointment(app, with_master: bool = True, with_client: bool = False) -> str:
    start = parse_dt(app["start_at"])
    end = parse_dt(app["end_at"])
    lines = [f"<b>{app['service_name'] or 'Услуга'}</b>",
             f"🗓 {human_day(start.date())}",
             f"🕐 {start.strftime('%H:%M')}–{end.strftime('%H:%M')}"]
    if with_master:
        lines.append(f"💇 Мастер: {app['master_name']}")
    if app["price"]:
        lines.append(f"💰 {money(app['price'])}")
    if with_client:
        contact = app_client_contact(app)
        who = app_client_name(app)
        if contact:
            who += f" · {contact}"
        lines.append(f"👤 {who}")
        lines.append(f"📥 Источник: {SOURCE_RU.get(app['source'], app['source'])}")
    if app["comment"]:
        lines.append(f"📝 {app['comment']}")
    return "\n".join(lines)


# ------------------------------------------------------------------ slots

def working_intervals(master_id: int, day: date) -> list[tuple[datetime, datetime]]:
    """Рабочие интервалы мастера на день с учётом исключений."""
    excs = db.exceptions_for_day(master_id, day)
    if any(e["kind"] == "dayoff" for e in excs):
        return []

    custom = [e for e in excs if e["kind"] == "custom" and e["start_time"] and e["end_time"]]
    if custom:
        intervals = [(datetime.combine(day, parse_hhmm(e["start_time"])),
                      datetime.combine(day, parse_hhmm(e["end_time"]))) for e in custom]
    else:
        sched = db.day_schedule(master_id, day.weekday())
        if not sched or not sched["is_working"]:
            return []
        intervals = [(datetime.combine(day, parse_hhmm(sched["start_time"])),
                      datetime.combine(day, parse_hhmm(sched["end_time"])))]
    return [(a, b) for a, b in intervals if b > a]


def hard_blocks(master_id: int, day: date) -> list[tuple[datetime, datetime]]:
    """Перерывы/блокировки времени (без буфера)."""
    out = []
    for e in db.exceptions_for_day(master_id, day):
        if e["kind"] == "break" and e["start_time"] and e["end_time"]:
            out.append((datetime.combine(day, parse_hhmm(e["start_time"])),
                        datetime.combine(day, parse_hhmm(e["end_time"]))))
    return out


def busy_intervals(master_id: int, day: date, exclude_app: int | None = None) -> list[tuple[datetime, datetime]]:
    out = []
    for a in db.day_appointments(master_id, day):
        if exclude_app and a["id"] == exclude_app:
            continue
        out.append((parse_dt(a["start_at"]), parse_dt(a["end_at"])))
    return out


def _overlap(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> bool:
    return a0 < b1 and b0 < a1


def free_slots(master_id: int, service_row, day: date, exclude_app: int | None = None) -> list[datetime]:
    """Список доступных времён начала для услуги в конкретный день."""
    if service_row is None:
        return []
    duration = timedelta(minutes=int(service_row["duration_min"]))
    buffer_ = timedelta(minutes=int(service_row["buffer_min"] or 0))
    step = timedelta(minutes=config.SLOT_STEP_MIN)
    earliest = config.now() + timedelta(minutes=config.MIN_LEAD_MIN)

    blocks = hard_blocks(master_id, day)
    busy = busy_intervals(master_id, day, exclude_app=exclude_app)

    result: list[datetime] = []
    for ws, we in working_intervals(master_id, day):
        # выравниваем старт по шагу сетки
        t = ws
        while t + duration <= we:
            if t >= earliest:
                cand_s, cand_e = t, t + duration
                ok = not any(_overlap(cand_s, cand_e, b0, b1) for b0, b1 in blocks)
                if ok:
                    ok = not any(_overlap(cand_s - buffer_, cand_e + buffer_, b0, b1) for b0, b1 in busy)
                if ok:
                    result.append(t)
            t += step
    return result


def slot_is_free(master_id: int, service_row, start: datetime, exclude_app: int | None = None) -> bool:
    return start in free_slots(master_id, service_row, start.date(), exclude_app=exclude_app)


def days_with_slots(master_id: int, service_row, first: date, last: date,
                    exclude_app: int | None = None) -> set[date]:
    out: set[date] = set()
    d = first
    while d <= last:
        if free_slots(master_id, service_row, d, exclude_app=exclude_app):
            out.add(d)
        d += timedelta(days=1)
    return out


def free_windows_text(master_id: int, day: date) -> str:
    """Человекочитаемое описание свободных окон дня (для рассылок админу)."""
    windows = merge_free_windows(master_id, day)
    if not windows:
        return "нет свободных окон"
    return ", ".join(f"{a.strftime('%H:%M')}–{b.strftime('%H:%M')}" for a, b in windows)


def merge_free_windows(master_id: int, day: date, min_minutes: int = 30) -> list[tuple[datetime, datetime]]:
    """Непрерывные свободные промежутки в расписании дня."""
    occupied = sorted(busy_intervals(master_id, day) + hard_blocks(master_id, day))
    windows: list[tuple[datetime, datetime]] = []
    for ws, we in working_intervals(master_id, day):
        cursor = ws
        for b0, b1 in occupied:
            if b1 <= cursor or b0 >= we:
                continue
            if b0 > cursor:
                windows.append((cursor, min(b0, we)))
            cursor = max(cursor, b1)
        if cursor < we:
            windows.append((cursor, we))
    now = config.now()
    return [(a, b) for a, b in windows
            if (b - a) >= timedelta(minutes=min_minutes) and b > now]


def booking_horizon() -> tuple[date, date]:
    today = config.now().date()
    return today, today + timedelta(days=config.BOOKING_HORIZON_DAYS)


def can_self_manage(app) -> bool:
    """Можно ли клиенту самому отменить/перенести (политика отмены)."""
    return parse_dt(app["start_at"]) - config.now() >= timedelta(hours=config.CANCEL_DEADLINE_HOURS)


def quiet_hours() -> bool:
    h = config.now().hour
    if config.QUIET_FROM > config.QUIET_TO:
        return h >= config.QUIET_FROM or h < config.QUIET_TO
    return config.QUIET_FROM <= h < config.QUIET_TO


# ------------------------------------------------------------------ sending

async def safe_send(bot, chat_id: int, text: str, reply_markup=None) -> bool:
    try:
        await bot.send_message(chat_id, text, reply_markup=reply_markup)
        return True
    except Exception as e:  # заблокировал бота, удалил чат и т.п.
        log.warning("Не удалось отправить сообщение %s: %s", chat_id, e)
        return False


async def notify_admins(bot, text: str, reply_markup=None) -> None:
    for admin_id in config.ADMIN_IDS:
        await safe_send(bot, admin_id, text, reply_markup=reply_markup)
