"""Фоновые задачи: напоминания за 24ч и 2ч, «пора подстричься», пустые окна."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta

from aiogram import Bot
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardButton

import config
import db
import keyboards as kb
import utils

log = logging.getLogger(__name__)
TICK_SECONDS = 60


async def _send_visit_reminder(bot: Bot, app, kind: str) -> None:
    if not app["client_tg"]:
        return
    start = utils.parse_dt(app["start_at"])
    if kind == "24h":
        head = "🔔 <b>Напоминание: завтра визит</b>"
        tail = (f"\n\nПодтвердите, пожалуйста, или перенесите — так мастер сможет "
                "предложить время другому клиенту.")
    else:
        head = "⏰ <b>Через 2 часа ваш визит</b>"
        tail = "\n\nЖдём вас!"
    text = f"{head}\n\n{utils.describe_appointment(app)}{tail}"
    ok = await utils.safe_send(bot, app["client_tg"], text,
                               kb.appointment_kb(app["id"], with_confirm=True))
    if ok:
        db.mark_sent(kind, appointment_id=app["id"], client_id=app["client_id"])
        log.info("Напоминание %s отправлено по записи #%s", kind, app["id"])


async def visit_reminders(bot: Bot) -> None:
    now = config.now()
    horizon = now + timedelta(hours=25)
    for app in db.appointments_between(now, horizon):
        start = utils.parse_dt(app["start_at"])
        left = start - now
        if timedelta(hours=3) <= left <= timedelta(hours=24):
            if not db.was_sent("24h", appointment_id=app["id"]):
                await _send_visit_reminder(bot, app, "24h")
        if timedelta(minutes=15) <= left <= timedelta(hours=2):
            if not db.was_sent("2h", appointment_id=app["id"]):
                await _send_visit_reminder(bot, app, "2h")


async def revisit_reminders(bot: Bot) -> None:
    """«Пора подстричься» — через интервал, зависящий от услуги."""
    if utils.quiet_hours():
        return
    now = config.now()
    for c in db.all_clients():
        if not c["tg_id"] or c["is_blocked"]:
            continue
        last = db.last_done_appointment(c["id"])
        if not last or not last["service_id"]:
            continue
        if db.client_appointments(c["id"], upcoming=True):
            continue  # уже записан
        days = last["remind_after_days"] or 30
        due = utils.parse_dt(last["start_at"]) + timedelta(days=days)
        if now < due:
            continue
        if db.was_sent("revisit", appointment_id=last["id"]):
            continue
        b = InlineKeyboardBuilder()
        b.row(InlineKeyboardButton(text="📅 Записаться", callback_data="bk:start"))
        b.row(InlineKeyboardButton(text="🔁 Как в прошлый раз",
                                   callback_data=f"bk:svc:{last['service_id']}"))
        ok = await utils.safe_send(
            bot, c["tg_id"],
            f"Привет, {c['name']}! ✂️\n\n"
            f"Прошло {days} дней с визита «{last['service_name']}» — обычно самое время обновиться.\n"
            "Могу показать свободное время на ближайшие дни.",
            b.as_markup())
        if ok:
            db.mark_sent("revisit", appointment_id=last["id"], client_id=c["id"])


async def dead_slot_digest(bot: Bot) -> None:
    """Раз в день предлагаем админу разослать по пустым окнам на завтра."""
    now = config.now()
    if now.hour != config.DEAD_SLOT_HOUR:
        return
    key = f"deadslot_digest_{now.date().isoformat()}"
    if db.setting(key):
        return
    tomorrow = now.date() + timedelta(days=1)

    lines = [f"📣 <b>Окна на завтра ({utils.human_day(tomorrow)})</b>\n"]
    any_free = False
    for m in db.masters():
        windows = utils.merge_free_windows(m["id"], tomorrow)
        if windows:
            any_free = True
        lines.append(f"👩‍🎨 {m['name']}: " +
                     (", ".join(f"{a:%H:%M}–{b:%H:%M}" for a, b in windows) if windows else "всё занято"))
    db.set_setting(key, "1")
    if not any_free:
        return
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📤 Разослать по сегменту «давно не были»",
                               callback_data=f"ad:deadsend:{tomorrow.strftime('%Y%m%d')}"))
    b.row(InlineKeyboardButton(text="📋 Подробнее", callback_data="ad:dead"))
    lines.append("\nМожно предложить эти окна тем, кто давно не заходил.")
    await utils.notify_admins(bot, "\n".join(lines), b.as_markup())


async def scheduler_loop(bot: Bot) -> None:
    log.info("Планировщик запущен (тик %s c)", TICK_SECONDS)
    while True:
        try:
            db.finish_past_appointments()
            await visit_reminders(bot)
            await revisit_reminders(bot)
            await dead_slot_digest(bot)
        except Exception:
            log.exception("Ошибка в планировщике")
        await asyncio.sleep(TICK_SECONDS)
