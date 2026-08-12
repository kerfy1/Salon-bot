"""Настройки бота. Все значения читаются из файла .env"""
from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS: set[int] = {
    int(p) for p in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if p.strip("-").isdigit()
}

TZ_NAME: str = os.getenv("TZ", "Europe/Warsaw")
TZ = ZoneInfo(TZ_NAME)

DB_PATH: str = os.getenv("DB_PATH", "salon.db")

SALON_NAME: str = os.getenv("SALON_NAME", "Салон красоты")
SALON_ADDRESS: str = os.getenv("SALON_ADDRESS", "")
SALON_PHONE: str = os.getenv("SALON_PHONE", "")
CURRENCY: str = os.getenv("CURRENCY", "zł")

# Шаг сетки слотов в минутах (10/15/30)
SLOT_STEP_MIN: int = _int("SLOT_STEP_MIN", 15)
# Буфер между клиентами по умолчанию (для новых услуг)
DEFAULT_BUFFER_MIN: int = _int("DEFAULT_BUFFER_MIN", 10)
# За сколько часов до визита клиент ещё может сам отменить/перенести
CANCEL_DEADLINE_HOURS: int = _int("CANCEL_DEADLINE_HOURS", 4)
# На сколько дней вперёд открыта запись
BOOKING_HORIZON_DAYS: int = _int("BOOKING_HORIZON_DAYS", 45)
# Минимальный запас времени до ближайшего слота (минуты)
MIN_LEAD_MIN: int = _int("MIN_LEAD_MIN", 60)
# Через сколько дней без визита клиент считается "отвалившимся"
CHURN_DAYS: int = _int("CHURN_DAYS", 60)
# Во сколько часов бот предлагает админу разослать "мёртвые окна" на завтра
DEAD_SLOT_HOUR: int = _int("DEAD_SLOT_HOUR", 18)
# Максимум клиентов в одной рассылке по мёртвым окнам
DEAD_SLOT_LIMIT: int = _int("DEAD_SLOT_LIMIT", 15)
# Не беспокоить рассылками раньше / позже (часы)
QUIET_FROM: int = _int("QUIET_FROM", 21)
QUIET_TO: int = _int("QUIET_TO", 9)

WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS_RU = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
]


def now() -> datetime:
    """Текущее локальное время салона (naive datetime в таймзоне салона)."""
    return datetime.now(TZ).replace(tzinfo=None, microsecond=0)


def is_admin(user_id: int | None) -> bool:
    return user_id is not None and user_id in ADMIN_IDS
