"""Клавиатуры бота."""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Callable, Iterable, Sequence

from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
                           ReplyKeyboardMarkup)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import utils

BTN_BOOK = "📅 Записаться"
BTN_MY = "🗂 Мои записи"
BTN_REPEAT = "🔁 Как в прошлый раз"
BTN_PRICES = "💇 Услуги и цены"
BTN_INFO = "ℹ️ О салоне"
BTN_ADMIN = "🛠 Админ-панель"

NOOP = "noop"


def main_menu(is_admin: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=BTN_BOOK), KeyboardButton(text=BTN_MY)],
        [KeyboardButton(text=BTN_REPEAT)],
        [KeyboardButton(text=BTN_PRICES), KeyboardButton(text=BTN_INFO)],
    ]
    if is_admin:
        rows.append([KeyboardButton(text=BTN_ADMIN)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def services_kb(services: Sequence, cb: Callable[[int], str], back_cb: str | None = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in services:
        title = f"{s['name']} · {s['duration_min']} мин"
        if s["price"]:
            title += f" · {utils.money(s['price'])}"
        kb.row(InlineKeyboardButton(text=title, callback_data=cb(s["id"])))
    if back_cb:
        kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=back_cb))
    return kb.as_markup()


def masters_kb(masters: Sequence, cb: Callable[[int], str], back_cb: str | None = None,
               any_cb: str | None = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if any_cb:
        kb.row(InlineKeyboardButton(text="Любой свободный мастер", callback_data=any_cb))
    for m in masters:
        kb.row(InlineKeyboardButton(text=f"💇 {m['name']}", callback_data=cb(m["id"])))
    if back_cb:
        kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=back_cb))
    return kb.as_markup()


def calendar_kb(month_first: date, available: set[date],
                day_cb: Callable[[date], str], nav_cb: Callable[[date], str],
                back_cb: str | None = None, mark_all: bool = False) -> InlineKeyboardMarkup:
    """Месячный календарь. Доступные дни кликабельны, остальные — заглушки."""
    kb = InlineKeyboardBuilder()
    title = f"{config.MONTHS_RU[month_first.month - 1].capitalize()} {month_first.year}"

    today = config.now().date()
    horizon_end = today + timedelta(days=config.BOOKING_HORIZON_DAYS)
    prev_month = (month_first - timedelta(days=1)).replace(day=1)
    next_month = (month_first + timedelta(days=32)).replace(day=1)

    nav: list[InlineKeyboardButton] = []
    if prev_month >= today.replace(day=1):
        nav.append(InlineKeyboardButton(text="‹", callback_data=nav_cb(prev_month)))
    else:
        nav.append(InlineKeyboardButton(text=" ", callback_data=NOOP))
    nav.append(InlineKeyboardButton(text=title, callback_data=NOOP))
    if next_month <= horizon_end:
        nav.append(InlineKeyboardButton(text="›", callback_data=nav_cb(next_month)))
    else:
        nav.append(InlineKeyboardButton(text=" ", callback_data=NOOP))
    kb.row(*nav)

    kb.row(*[InlineKeyboardButton(text=w, callback_data=NOOP) for w in config.WEEKDAYS_RU])

    for week in calendar.Calendar(firstweekday=0).monthdatescalendar(month_first.year, month_first.month):
        row: list[InlineKeyboardButton] = []
        for d in week:
            if d.month != month_first.month:
                row.append(InlineKeyboardButton(text=" ", callback_data=NOOP))
            elif mark_all and today <= d <= horizon_end:
                row.append(InlineKeyboardButton(text=str(d.day), callback_data=day_cb(d)))
            elif d in available:
                mark = "·" if d == today else ""
                row.append(InlineKeyboardButton(text=f"{d.day}{mark}", callback_data=day_cb(d)))
            else:
                row.append(InlineKeyboardButton(text="✖️", callback_data=NOOP))
        kb.row(*row)

    if back_cb:
        kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=back_cb))
    return kb.as_markup()


def slots_kb(slots: Iterable[datetime], cb: Callable[[datetime], str],
             back_cb: str | None = None, extra: list[InlineKeyboardButton] | None = None,
             per_row: int = 4) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    buttons = [InlineKeyboardButton(text=s.strftime("%H:%M"), callback_data=cb(s)) for s in slots]
    for i in range(0, len(buttons), per_row):
        kb.row(*buttons[i:i + per_row])
    for b in (extra or []):
        kb.row(b)
    if back_cb:
        kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=back_cb))
    return kb.as_markup()


def confirm_kb(ok_cb: str, back_cb: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="✅ Подтвердить запись", callback_data=ok_cb))
    kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=back_cb))
    return kb.as_markup()


def appointment_kb(app_id: int, with_confirm: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if with_confirm:
        kb.row(InlineKeyboardButton(text="✅ Подтверждаю", callback_data=f"rm:conf:{app_id}"))
    kb.row(InlineKeyboardButton(text="🔄 Перенести", callback_data=f"my:resch:{app_id}"),
           InlineKeyboardButton(text="❌ Отменить", callback_data=f"my:cancel:{app_id}"))
    return kb.as_markup()


def back_kb(cb: str, text: str = "⬅️ Назад") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, callback_data=cb)]])


def admin_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="📅 Сегодня", callback_data="ad:day:0"),
           InlineKeyboardButton(text="📅 Завтра", callback_data="ad:day:1"))
    kb.row(InlineKeyboardButton(text="🗓 Неделя", callback_data="ad:week"),
           InlineKeyboardButton(text="🔎 Другой день", callback_data="ad:pickday"))
    kb.row(InlineKeyboardButton(text="➕ Новая запись", callback_data="ad:new"))
    kb.row(InlineKeyboardButton(text="🚫 Выходной / блок времени", callback_data="ad:block"))
    kb.row(InlineKeyboardButton(text="👥 Клиенты (CRM)", callback_data="ad:clients"))
    kb.row(InlineKeyboardButton(text="📊 Статистика", callback_data="ad:stats"),
           InlineKeyboardButton(text="📤 Экспорт CSV", callback_data="ad:export"))
    kb.row(InlineKeyboardButton(text="📣 Заполнить окна", callback_data="ad:dead"))
    kb.row(InlineKeyboardButton(text="⏳ Лист ожидания", callback_data="ad:waitlist"))
    kb.row(InlineKeyboardButton(text="💇 Услуги", callback_data="ad:services"),
           InlineKeyboardButton(text="🕘 График", callback_data="ad:schedule"))
    return kb.as_markup()


def admin_appointment_kb(app_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="🔄 Перенести", callback_data=f"ada:move:{app_id}"),
           InlineKeyboardButton(text="❌ Отменить", callback_data=f"ada:cancel:{app_id}"))
    kb.row(InlineKeyboardButton(text="☑️ Пришёл (выполнено)", callback_data=f"ada:done:{app_id}"),
           InlineKeyboardButton(text="🚫 Не пришёл", callback_data=f"ada:noshow:{app_id}"))
    kb.row(InlineKeyboardButton(text="💰 Указать сумму", callback_data=f"ada:price:{app_id}"),
           InlineKeyboardButton(text="📝 Комментарий", callback_data=f"ada:note:{app_id}"))
    kb.row(InlineKeyboardButton(text="👤 Карточка клиента", callback_data=f"ada:card:{app_id}"))
    kb.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    return kb.as_markup()
