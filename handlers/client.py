"""Клиентская часть бота: запись, мои записи, перенос/отмена, лист ожидания."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton, KeyboardButton, Message,
                           ReplyKeyboardMarkup, ReplyKeyboardRemove)

import config
import db
import keyboards as kb
import utils

router = Router()
log = logging.getLogger(__name__)

DFMT = "%Y%m%d"


class Phone(StatesGroup):
    waiting = State()


def _d(s: str) -> date:
    return datetime.strptime(s, DFMT).date()


def _t(s: str) -> tuple[int, int]:
    return int(s[:2]), int(s[2:])


async def _edit(cq: CallbackQuery, text: str, markup=None) -> None:
    try:
        await cq.message.edit_text(text, reply_markup=markup)
    except Exception:
        await cq.message.answer(text, reply_markup=markup)


def _client(msg_or_cq) -> db.sqlite3.Row:
    u = msg_or_cq.from_user
    name = " ".join(x for x in [u.first_name, u.last_name] if x) or "Клиент"
    return db.get_or_create_client(u.id, name, u.username or "")


# ============================================================= start / menu

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    c = _client(message)
    text = (f"Здравствуйте, {c['name']}! 👋\n\n"
            f"Это бот онлайн-записи <b>{config.SALON_NAME}</b>.\n"
            "Здесь можно за пару касаний посмотреть свободное время, записаться, "
            "перенести или отменить визит — без звонков и переписки.\n\n"
            "Нажмите «📅 Записаться», чтобы начать.")
    await message.answer(text, reply_markup=kb.main_menu(config.is_admin(message.from_user.id)))


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "<b>Что умеет бот</b>\n"
        "📅 Записаться — выбрать услугу, день и время\n"
        "🗂 Мои записи — перенести или отменить визит\n"
        "🔁 Как в прошлый раз — повтор последней услуги в один тап\n"
        "💇 Услуги и цены — прайс и длительность\n\n"
        f"Отменить или перенести самостоятельно можно не позднее чем за "
        f"{config.CANCEL_DEADLINE_HOURS} ч до визита.\n"
        "Напоминания приходят за 24 часа и за 2 часа до визита.",
        reply_markup=kb.main_menu(config.is_admin(message.from_user.id)))


@router.message(F.text == kb.BTN_INFO)
async def about(message: Message) -> None:
    lines = [f"<b>{config.SALON_NAME}</b>"]
    if config.SALON_ADDRESS:
        lines.append(f"📍 {config.SALON_ADDRESS}")
    if config.SALON_PHONE:
        lines.append(f"📞 {config.SALON_PHONE}")
    lines.append("")
    for m in db.masters():
        sched = []
        for w in db.week_schedule(m["id"]):
            if w["is_working"]:
                sched.append(f"{config.WEEKDAYS_RU[w['weekday']]} {w['start_time']}–{w['end_time']}")
            else:
                sched.append(f"{config.WEEKDAYS_RU[w['weekday']]} выходной")
        lines.append(f"💇 <b>{m['name']}</b>")
        lines.append("🕘 " + "; ".join(sched))
    await message.answer("\n".join(lines))


@router.message(F.text == kb.BTN_PRICES)
async def prices(message: Message) -> None:
    lines = ["<b>Услуги и цены</b>\n"]
    for s in db.services():
        lines.append(f"• {s['name']} — {s['duration_min']} мин · {utils.money(s['price'])}")
    lines.append("\nЦена может уточняться мастером в зависимости от длины и густоты волос.")
    await message.answer("\n".join(lines))


@router.callback_query(F.data == kb.NOOP)
async def noop(cq: CallbackQuery) -> None:
    await cq.answer()


# ============================================================= booking flow

def _services_screen():
    srv = db.services()
    return ("Выберите услугу:", kb.services_kb(srv, lambda i: f"bk:svc:{i}"))


@router.message(F.text == kb.BTN_BOOK)
async def start_booking(message: Message, state: FSMContext) -> None:
    await state.clear()
    _client(message)
    if not db.services():
        await message.answer("Услуги пока не настроены. Напишите администратору.")
        return
    text, markup = _services_screen()
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "bk:start")
async def back_to_services(cq: CallbackQuery) -> None:
    text, markup = _services_screen()
    await _edit(cq, text, markup)
    await cq.answer()


@router.callback_query(F.data.startswith("bk:svc:"))
async def pick_service(cq: CallbackQuery) -> None:
    sid = int(cq.data.split(":")[2])
    ms = db.masters()
    if len(ms) <= 1:
        mid = ms[0]["id"] if ms else 0
        await _show_calendar(cq, sid, mid, config.now().date().replace(day=1))
        return
    srv = db.service(sid)
    await _edit(cq, f"Услуга: <b>{srv['name']}</b>\nВыберите мастера:",
                kb.masters_kb(ms, lambda i: f"bk:m:{sid}:{i}", back_cb="bk:start",
                              any_cb=f"bk:m:{sid}:0"))
    await cq.answer()


@router.callback_query(F.data.startswith("bk:m:"))
async def pick_master(cq: CallbackQuery) -> None:
    _, _, sid, mid = cq.data.split(":")
    await _show_calendar(cq, int(sid), int(mid), config.now().date().replace(day=1))
    await cq.answer()


@router.callback_query(F.data.startswith("bk:cal:"))
async def nav_calendar(cq: CallbackQuery) -> None:
    _, _, sid, mid, ym = cq.data.split(":")
    await _show_calendar(cq, int(sid), int(mid), _d(ym))
    await cq.answer()


def _target_masters(mid: int):
    return db.masters() if mid == 0 else [db.master(mid)]


async def _show_calendar(cq: CallbackQuery, sid: int, mid: int, month_first: date) -> None:
    srv = db.service(sid)
    if not srv:
        await _edit(cq, "Услуга больше недоступна.", None)
        return
    today, horizon = utils.booking_horizon()
    first = max(month_first, today)
    last = min((month_first + timedelta(days=32)).replace(day=1) - timedelta(days=1), horizon)

    available: set[date] = set()
    for m in _target_masters(mid):
        if m:
            available |= utils.days_with_slots(m["id"], srv, first, last)

    back = f"bk:svc:{sid}" if len(db.masters()) > 1 else "bk:start"
    header = f"Услуга: <b>{srv['name']}</b> ({srv['duration_min']} мин)\n"
    if mid:
        header += f"Мастер: {db.master(mid)['name']}\n"
    header += "\nВыберите день (✖️ — свободных окон нет):"
    await _edit(cq, header, kb.calendar_kb(
        month_first, available,
        day_cb=lambda d: f"bk:day:{sid}:{mid}:{d.strftime(DFMT)}",
        nav_cb=lambda d: f"bk:cal:{sid}:{mid}:{d.strftime(DFMT)}",
        back_cb=back))


@router.callback_query(F.data.startswith("bk:day:"))
async def pick_day(cq: CallbackQuery) -> None:
    _, _, sid, mid, ds = cq.data.split(":")
    sid, mid, day = int(sid), int(mid), _d(ds)
    srv = db.service(sid)

    # слот -> мастер (для режима «любой мастер» берём первого свободного)
    slot_master: dict[datetime, int] = {}
    for m in _target_masters(mid):
        if not m:
            continue
        for s in utils.free_slots(m["id"], srv, day):
            slot_master.setdefault(s, m["id"])

    slots = sorted(slot_master)
    month_first = day.replace(day=1)
    back = f"bk:cal:{sid}:{mid}:{month_first.strftime(DFMT)}"

    if not slots:
        extra = [InlineKeyboardButton(text="⏳ Встать в лист ожидания",
                                      callback_data=f"wl:add:{sid}:{mid}:{ds}")]
        await _edit(cq, f"На {utils.human_day(day)} свободных окон нет.\n\n"
                        "Можно встать в лист ожидания — я напишу, как только окно освободится.",
                    kb.slots_kb([], lambda s: "", back_cb=back, extra=extra))
        await cq.answer()
        return

    text = (f"<b>{srv['name']}</b> · {srv['duration_min']} мин\n"
            f"🗓 {utils.human_day(day)}\n\nВыберите время начала:")
    await _edit(cq, text, kb.slots_kb(
        slots, lambda s: f"bk:slot:{sid}:{slot_master[s]}:{ds}:{s.strftime('%H%M')}",
        back_cb=back,
        extra=[InlineKeyboardButton(text="⏳ Лист ожидания на этот день",
                                    callback_data=f"wl:add:{sid}:{mid}:{ds}")]))
    await cq.answer()


@router.callback_query(F.data.startswith("bk:slot:"))
async def confirm_screen(cq: CallbackQuery) -> None:
    _, _, sid, mid, ds, ts = cq.data.split(":")
    sid, mid, day = int(sid), int(mid), _d(ds)
    h, mi = _t(ts)
    srv = db.service(sid)
    start = datetime.combine(day, datetime.min.time()).replace(hour=h, minute=mi)
    end = start + timedelta(minutes=srv["duration_min"])
    m = db.master(mid)

    text = ("<b>Проверьте запись</b>\n\n"
            f"💇 Услуга: {srv['name']}\n"
            f"👩‍🎨 Мастер: {m['name']}\n"
            f"🗓 Дата: {utils.human_day(day)}\n"
            f"🕐 Время: {start.strftime('%H:%M')}–{end.strftime('%H:%M')}\n"
            f"💰 Стоимость: {utils.money(srv['price'])}\n\n"
            f"Отменить или перенести можно самостоятельно не позднее чем за "
            f"{config.CANCEL_DEADLINE_HOURS} ч до визита.")
    await _edit(cq, text, kb.confirm_kb(f"bk:ok:{sid}:{mid}:{ds}:{ts}",
                                        f"bk:day:{sid}:{mid}:{ds}"))
    await cq.answer()


@router.callback_query(F.data.startswith("bk:ok:"))
async def do_book(cq: CallbackQuery, state: FSMContext) -> None:
    _, _, sid, mid, ds, ts = cq.data.split(":")
    sid, mid, day = int(sid), int(mid), _d(ds)
    h, mi = _t(ts)
    srv = db.service(sid)
    start = datetime.combine(day, datetime.min.time()).replace(hour=h, minute=mi)
    end = start + timedelta(minutes=srv["duration_min"])
    c = _client(cq)

    if not utils.slot_is_free(mid, srv, start):
        await _edit(cq, "Увы, это время только что заняли. Выберите другое:", None)
        await pick_day(cq.model_copy(update={"data": f"bk:day:{sid}:{mid}:{ds}"}))
        return

    app_id = db.create_appointment(
        client_id=c["id"], master_id=mid, service_id=sid, start_at=start, end_at=end,
        source="bot", price=srv["price"], client_name=c["name"], client_phone=c["phone"])

    # закрываем лист ожидания клиента на этот день
    for w in db.client_waitlist(c["id"]):
        if not w["day"] or w["day"] == day.isoformat():
            db.close_waitlist(w["id"])

    m = db.master(mid)
    await _edit(cq, "✅ <b>Вы записаны!</b>\n\n"
                    f"💇 {srv['name']}\n"
                    f"👩‍🎨 {m['name']}\n"
                    f"🗓 {utils.human_day(day)}\n"
                    f"🕐 {start.strftime('%H:%M')}–{end.strftime('%H:%M')}\n"
                    f"💰 {utils.money(srv['price'])}\n\n"
                    "Напомню за 24 часа и за 2 часа до визита.",
                kb.appointment_kb(app_id))

    await utils.notify_admins(
        cq.bot,
        f"🆕 <b>Новая запись через бота</b>\n\n"
        f"👤 {c['name']}" + (f" · {c['phone']}" if c["phone"] else "") +
        (f" · @{c['username']}" if c["username"] else "") +
        f"\n💇 {srv['name']}\n👩‍🎨 {m['name']}\n🗓 {utils.human_dt(start)}",
        kb.admin_appointment_kb(app_id))

    if not c["phone"]:
        await state.set_state(Phone.waiting)
        await cq.message.answer(
            "Оставьте, пожалуйста, номер телефона — на случай если нужно будет срочно связаться.",
            reply_markup=ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="📱 Отправить номер", request_contact=True)],
                          [KeyboardButton(text="Пропустить")]],
                resize_keyboard=True, one_time_keyboard=True))
    await cq.answer("Записано")


@router.message(Phone.waiting, F.contact)
async def got_contact(message: Message, state: FSMContext) -> None:
    c = _client(message)
    db.set_client_phone(c["id"], message.contact.phone_number)
    await state.clear()
    await message.answer("Спасибо, номер сохранён 🙌",
                         reply_markup=kb.main_menu(config.is_admin(message.from_user.id)))


@router.message(Phone.waiting)
async def skip_contact(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    c = _client(message)
    if text and text.lower() not in ("пропустить", "/skip") and any(ch.isdigit() for ch in text):
        db.set_client_phone(c["id"], text)
        answer = "Спасибо, номер сохранён 🙌"
    else:
        answer = "Хорошо, без номера."
    await state.clear()
    await message.answer(answer, reply_markup=kb.main_menu(config.is_admin(message.from_user.id)))


# ============================================================= repeat last

@router.message(F.text == kb.BTN_REPEAT)
async def repeat_last(message: Message) -> None:
    c = _client(message)
    last = db.last_done_appointment(c["id"])
    if not last or not last["service_id"]:
        await message.answer("Пока нет прошлых визитов — давайте запишемся впервые 🙂")
        text, markup = _services_screen()
        await message.answer(text, reply_markup=markup)
        return
    srv = db.service(last["service_id"])
    if not srv or not srv["is_active"]:
        await message.answer("Прошлая услуга сейчас недоступна, выберите другую:")
        text, markup = _services_screen()
        await message.answer(text, reply_markup=markup)
        return
    today, horizon = utils.booking_horizon()
    month_first = today.replace(day=1)
    available = utils.days_with_slots(last["master_id"], srv, today,
                                      min(horizon, (month_first + timedelta(days=32)).replace(day=1) - timedelta(days=1)))
    await message.answer(
        f"Повторяем как в прошлый раз:\n<b>{srv['name']}</b> у мастера {last['master_name']}\n\n"
        "Выберите день:",
        reply_markup=kb.calendar_kb(
            month_first, available,
            day_cb=lambda d: f"bk:day:{srv['id']}:{last['master_id']}:{d.strftime(DFMT)}",
            nav_cb=lambda d: f"bk:cal:{srv['id']}:{last['master_id']}:{d.strftime(DFMT)}",
            back_cb="bk:start"))


# ============================================================= my appointments

def _my_list_markup(c_id: int):
    apps = db.client_appointments(c_id, upcoming=True)
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    b = InlineKeyboardBuilder()
    for a in apps:
        st = utils.parse_dt(a["start_at"])
        b.row(InlineKeyboardButton(
            text=f"{st.strftime('%d.%m %H:%M')} · {a['service_name'] or 'услуга'}",
            callback_data=f"my:show:{a['id']}"))
    b.row(InlineKeyboardButton(text="📅 Записаться ещё", callback_data="bk:start"))
    return apps, b.as_markup()


@router.message(F.text == kb.BTN_MY)
async def my_appointments(message: Message) -> None:
    c = _client(message)
    apps, markup = _my_list_markup(c["id"])
    wl = db.client_waitlist(c["id"])
    if not apps:
        text = "У вас нет предстоящих записей."
        if wl:
            text += f"\n\n⏳ Вы в листе ожидания ({len(wl)} шт.) — напишу, как только освободится окно."
        await message.answer(text, reply_markup=markup)
        return
    lines = ["<b>Ваши записи</b>\n"]
    for a in apps:
        st = utils.parse_dt(a["start_at"])
        lines.append(f"• {utils.human_dt(st)} — {a['service_name']} ({a['master_name']}) "
                     f"{utils.STATUS_RU.get(a['status'], '')}")
    if wl:
        lines.append(f"\n⏳ Лист ожидания: {len(wl)} запрос(ов)")
    lines.append("\nНажмите на запись, чтобы перенести или отменить.")
    await message.answer("\n".join(lines), reply_markup=markup)


@router.callback_query(F.data == "my:list")
async def my_list_cb(cq: CallbackQuery) -> None:
    c = _client(cq)
    apps, markup = _my_list_markup(c["id"])
    await _edit(cq, "<b>Ваши записи</b>" if apps else "У вас нет предстоящих записей.", markup)
    await cq.answer()


@router.callback_query(F.data.startswith("my:show:"))
async def my_show(cq: CallbackQuery) -> None:
    app = db.appointment(int(cq.data.split(":")[2]))
    if not app:
        await cq.answer("Запись не найдена", show_alert=True)
        return
    text = utils.describe_appointment(app) + f"\n\nСтатус: {utils.STATUS_RU.get(app['status'], '')}"
    if not utils.can_self_manage(app):
        text += (f"\n\n⚠️ До визита меньше {config.CANCEL_DEADLINE_HOURS} ч — "
                 "изменить запись можно только через администратора.")
    await _edit(cq, text, kb.appointment_kb(app["id"], with_confirm=app["status"] == "booked"))
    await cq.answer()


@router.callback_query(F.data.startswith("rm:conf:"))
async def confirm_visit(cq: CallbackQuery) -> None:
    app_id = int(cq.data.split(":")[2])
    db.set_status(app_id, "confirmed")
    app = db.appointment(app_id)
    await _edit(cq, utils.describe_appointment(app) + "\n\n✅ Спасибо, визит подтверждён!",
                kb.appointment_kb(app_id))
    await cq.answer("Подтверждено")


@router.callback_query(F.data.startswith("my:cancel:"))
async def my_cancel_ask(cq: CallbackQuery) -> None:
    app = db.appointment(int(cq.data.split(":")[2]))
    if not app or app["status"] in ("cancelled", "done"):
        await cq.answer("Запись уже неактивна", show_alert=True)
        return
    if not utils.can_self_manage(app):
        await cq.answer(f"До визита меньше {config.CANCEL_DEADLINE_HOURS} ч. "
                        "Пожалуйста, свяжитесь с администратором.", show_alert=True)
        await utils.notify_admins(cq.bot, "⚠️ Клиент пытался отменить запись позже дедлайна:\n\n"
                                  + utils.describe_appointment(app, with_client=True),
                                  kb.admin_appointment_kb(app["id"]))
        return
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="❌ Да, отменить", callback_data=f"my:cxok:{app['id']}"))
    b.row(InlineKeyboardButton(text="↩️ Нет, оставить", callback_data=f"my:show:{app['id']}"))
    await _edit(cq, "Отменить запись?\n\n" + utils.describe_appointment(app), b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("my:cxok:"))
async def my_cancel_do(cq: CallbackQuery) -> None:
    app_id = int(cq.data.split(":")[2])
    app = db.appointment(app_id)
    if not app:
        await cq.answer("Запись не найдена", show_alert=True)
        return
    db.set_status(app_id, "cancelled")
    await _edit(cq, "Запись отменена. Будем рады видеть вас в другой раз!",
                kb.back_kb("bk:start", "📅 Записаться заново"))
    await utils.notify_admins(cq.bot, "❌ <b>Клиент отменил запись</b>\n\n"
                              + utils.describe_appointment(app, with_client=True))
    await notify_waitlist(cq.bot, app)
    await cq.answer("Отменено")


# ------------------------------------------------------------- reschedule

@router.callback_query(F.data.startswith("my:resch:"))
async def resch_start(cq: CallbackQuery) -> None:
    app = db.appointment(int(cq.data.split(":")[2]))
    if not app:
        await cq.answer("Запись не найдена", show_alert=True)
        return
    if not utils.can_self_manage(app):
        await cq.answer(f"До визита меньше {config.CANCEL_DEADLINE_HOURS} ч. "
                        "Перенос — через администратора.", show_alert=True)
        return
    await _show_resch_calendar(cq, app["id"], config.now().date().replace(day=1))
    await cq.answer()


@router.callback_query(F.data.startswith("rs:cal:"))
async def resch_nav(cq: CallbackQuery) -> None:
    _, _, aid, ym = cq.data.split(":")
    await _show_resch_calendar(cq, int(aid), _d(ym))
    await cq.answer()


async def _show_resch_calendar(cq: CallbackQuery, app_id: int, month_first: date) -> None:
    app = db.appointment(app_id)
    srv = db.service(app["service_id"]) if app["service_id"] else None
    today, horizon = utils.booking_horizon()
    first = max(month_first, today)
    last = min((month_first + timedelta(days=32)).replace(day=1) - timedelta(days=1), horizon)
    available = utils.days_with_slots(app["master_id"], srv, first, last, exclude_app=app_id)
    await _edit(cq, f"Перенос записи «{app['service_name']}»\n"
                    f"Текущее время: {utils.human_dt(utils.parse_dt(app['start_at']))}\n\n"
                    "Выберите новый день:",
                kb.calendar_kb(month_first, available,
                               day_cb=lambda d: f"rs:day:{app_id}:{d.strftime(DFMT)}",
                               nav_cb=lambda d: f"rs:cal:{app_id}:{d.strftime(DFMT)}",
                               back_cb=f"my:show:{app_id}"))


@router.callback_query(F.data.startswith("rs:day:"))
async def resch_day(cq: CallbackQuery) -> None:
    _, _, aid, ds = cq.data.split(":")
    app_id, day = int(aid), _d(ds)
    app = db.appointment(app_id)
    srv = db.service(app["service_id"])
    slots = utils.free_slots(app["master_id"], srv, day, exclude_app=app_id)
    back = f"rs:cal:{app_id}:{day.replace(day=1).strftime(DFMT)}"
    if not slots:
        await _edit(cq, f"На {utils.human_day(day)} свободных окон нет.", kb.back_kb(back))
        await cq.answer()
        return
    await _edit(cq, f"Новое время на {utils.human_day(day)}:",
                kb.slots_kb(slots, lambda s: f"rs:ok:{app_id}:{ds}:{s.strftime('%H%M')}", back_cb=back))
    await cq.answer()


@router.callback_query(F.data.startswith("rs:ok:"))
async def resch_do(cq: CallbackQuery) -> None:
    _, _, aid, ds, ts = cq.data.split(":")
    app_id, day = int(aid), _d(ds)
    h, mi = _t(ts)
    app = db.appointment(app_id)
    srv = db.service(app["service_id"])
    start = datetime.combine(day, datetime.min.time()).replace(hour=h, minute=mi)
    end = start + timedelta(minutes=srv["duration_min"])
    if not utils.slot_is_free(app["master_id"], srv, start, exclude_app=app_id):
        await cq.answer("Это время уже заняли, выберите другое", show_alert=True)
        return
    old = utils.parse_dt(app["start_at"])
    db.move_appointment(app_id, start, end)
    new_app = db.appointment(app_id)
    await _edit(cq, "🔄 <b>Запись перенесена</b>\n\n" + utils.describe_appointment(new_app),
                kb.appointment_kb(app_id))
    await utils.notify_admins(cq.bot, f"🔄 <b>Клиент перенёс запись</b>\n"
                              f"Было: {utils.human_dt(old)}\n\n"
                              + utils.describe_appointment(new_app, with_client=True))
    await notify_waitlist(cq.bot, app)
    await cq.answer("Перенесено")


# ============================================================= waitlist

@router.callback_query(F.data.startswith("wl:add:"))
async def waitlist_add(cq: CallbackQuery) -> None:
    _, _, sid, mid, ds = cq.data.split(":")
    c = _client(cq)
    day = _d(ds)
    db.add_waitlist(c["id"], int(mid) or None, int(sid), day)
    await _edit(cq, f"⏳ Вы в листе ожидания на {utils.human_day(day)}.\n\n"
                    "Как только кто-то отменит визит, я сразу напишу вам — успеете занять окно первым.",
                kb.back_kb("bk:start", "📅 Посмотреть другие дни"))
    await cq.answer("Добавлено в лист ожидания")


async def notify_waitlist(bot, freed_app) -> None:
    """Оповестить лист ожидания об освободившемся окне."""
    day = utils.parse_dt(freed_app["start_at"]).date()
    entries = db.waitlist_for(freed_app["master_id"], day)
    if not entries:
        return
    for w in entries[:5]:
        srv = db.service(w["service_id"]) if w["service_id"] else db.service(freed_app["service_id"])
        if not srv:
            continue
        slots = utils.free_slots(freed_app["master_id"], srv, day)
        if not slots:
            continue
        times = ", ".join(s.strftime("%H:%M") for s in slots[:8])
        from aiogram.utils.keyboard import InlineKeyboardBuilder
        b = InlineKeyboardBuilder()
        b.row(InlineKeyboardButton(
            text="📅 Занять окно",
            callback_data=f"bk:day:{srv['id']}:{freed_app['master_id']}:{day.strftime(DFMT)}"))
        ok = await utils.safe_send(
            bot, w["tg_id"],
            f"⏳ Освободилось окно на {utils.human_day(day)}!\n\n"
            f"💇 {srv['name']}\n🕐 Свободно: {times}\n\nУспейте записаться — кто первый, тот и занял.",
            b.as_markup())
        if ok:
            db.mark_sent("waitlist", appointment_id=freed_app["id"], client_id=w["client_id"])
