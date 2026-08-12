"""Админ-панель: расписание, ручные записи, CRM, статистика, рассылки."""
from __future__ import annotations

import csv
import io
import logging
from datetime import date, datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, Message)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import db
import keyboards as kb
import utils
from handlers.client import notify_waitlist

router = Router()
router.message.filter(F.from_user.id.in_(config.ADMIN_IDS))
router.callback_query.filter(F.from_user.id.in_(config.ADMIN_IDS))

log = logging.getLogger(__name__)
DFMT = "%Y%m%d"


class Await(StatesGroup):
    value = State()


def _d(s: str) -> date:
    return datetime.strptime(s, DFMT).date()


async def _edit(cq: CallbackQuery, text: str, markup=None) -> None:
    try:
        await cq.message.edit_text(text, reply_markup=markup)
    except Exception:
        await cq.message.answer(text, reply_markup=markup)


async def _ask(target, state: FSMContext, action: str, prompt: str, **data) -> None:
    await state.set_state(Await.value)
    await state.update_data(action=action, **data)
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="✖️ Отмена", callback_data="ad:menu"))
    if isinstance(target, CallbackQuery):
        await _edit(target, prompt, b.as_markup())
    else:
        await target.answer(prompt, reply_markup=b.as_markup())


# ============================================================= menu

MENU_TEXT = "🛠 <b>Админ-панель</b>\nВыберите раздел:"


@router.message(Command("admin"))
@router.message(F.text == kb.BTN_ADMIN)
async def admin_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(MENU_TEXT, reply_markup=kb.admin_menu_kb())


@router.callback_query(F.data == "ad:menu")
async def admin_menu_cb(cq: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _edit(cq, MENU_TEXT, kb.admin_menu_kb())
    await cq.answer()


# ============================================================= day / week view

def _day_text(day: date) -> tuple[str, InlineKeyboardBuilder]:
    lines = [f"🗓 <b>{utils.human_day(day).capitalize()}</b>"]
    b = InlineKeyboardBuilder()
    total = 0.0
    for m in db.masters():
        apps = db.day_appointments(m["id"], day)
        lines.append(f"\n👩‍🎨 <b>{m['name']}</b>")
        if not utils.working_intervals(m["id"], day):
            lines.append("   выходной / не работает")
        if not apps:
            lines.append("   — записей нет")
        for a in apps:
            st = utils.parse_dt(a["start_at"])
            en = utils.parse_dt(a["end_at"])
            total += float(a["price"] or 0)
            src = utils.SOURCE_RU.get(a["source"], a["source"])
            phone = utils.app_client_contact(a)
            lines.append(f"   {st:%H:%M}–{en:%H:%M} · {a['service_name'] or '—'} · "
                         f"{utils.app_client_name(a)}" + (f" ({phone})" if phone else "") + f" · {src}")
            b.row(InlineKeyboardButton(
                text=f"{st:%H:%M} {utils.app_client_name(a)[:18]} · {(a['service_name'] or '')[:16]}",
                callback_data=f"ada:show:{a['id']}"))
        free = utils.free_windows_text(m["id"], day)
        lines.append(f"   🕳 Свободно: {free}")
    if total:
        lines.append(f"\n💰 Плановая выручка дня: {utils.money(total)}")

    ds = day.strftime(DFMT)
    b.row(InlineKeyboardButton(text="‹ пред.", callback_data=f"ad:date:{(day - timedelta(days=1)).strftime(DFMT)}"),
          InlineKeyboardButton(text="след. ›", callback_data=f"ad:date:{(day + timedelta(days=1)).strftime(DFMT)}"))
    b.row(InlineKeyboardButton(text="➕ Добавить запись", callback_data=f"adn:start:{ds}"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    return "\n".join(lines), b


@router.callback_query(F.data.startswith("ad:day:"))
async def ad_day(cq: CallbackQuery) -> None:
    offset = int(cq.data.split(":")[2])
    day = config.now().date() + timedelta(days=offset)
    text, b = _day_text(day)
    await _edit(cq, text, b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("ad:date:"))
async def ad_date(cq: CallbackQuery) -> None:
    day = _d(cq.data.split(":")[2])
    text, b = _day_text(day)
    await _edit(cq, text, b.as_markup())
    await cq.answer()


@router.callback_query(F.data == "ad:week")
async def ad_week(cq: CallbackQuery) -> None:
    start = config.now().date()
    lines = ["🗓 <b>Ближайшие 7 дней</b>\n"]
    b = InlineKeyboardBuilder()
    for i in range(7):
        day = start + timedelta(days=i)
        apps = []
        for m in db.masters():
            apps += db.day_appointments(m["id"], day)
        money = sum(float(a["price"] or 0) for a in apps)
        lines.append(f"<b>{config.WEEKDAYS_RU[day.weekday()]} {day:%d.%m}</b> — "
                     f"{len(apps)} зап. · {utils.money(money) if money else '—'}")
        for a in sorted(apps, key=lambda x: x["start_at"])[:12]:
            st = utils.parse_dt(a["start_at"])
            lines.append(f"   {st:%H:%M} {utils.app_client_name(a)} · {a['service_name'] or '—'}")
        b.row(InlineKeyboardButton(text=f"{config.WEEKDAYS_RU[day.weekday()]} {day:%d.%m}",
                                   callback_data=f"ad:date:{day.strftime(DFMT)}"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "\n".join(lines), b.as_markup())
    await cq.answer()


@router.callback_query(F.data == "ad:pickday")
async def ad_pickday(cq: CallbackQuery, state: FSMContext) -> None:
    await _ask(cq, state, "pick_day", "Введите дату (например 05.08.2026 или «завтра»):")
    await cq.answer()


# ============================================================= appointment card

@router.callback_query(F.data.startswith("ada:show:"))
async def app_show(cq: CallbackQuery) -> None:
    app = db.appointment(int(cq.data.split(":")[2]))
    if not app:
        await cq.answer("Запись не найдена", show_alert=True)
        return
    text = ("📋 <b>Запись #%d</b>\n\n" % app["id"]) + utils.describe_appointment(app, with_client=True)
    text += f"\n\nСтатус: {utils.STATUS_RU.get(app['status'], app['status'])}"
    await _edit(cq, text, kb.admin_appointment_kb(app["id"]))
    await cq.answer()


@router.callback_query(F.data.startswith("ada:done:"))
async def app_done(cq: CallbackQuery) -> None:
    app_id = int(cq.data.split(":")[2])
    db.set_status(app_id, "done")
    await cq.answer("Отмечено как выполненная")
    await app_show(cq.model_copy(update={"data": f"ada:show:{app_id}"}))


@router.callback_query(F.data.startswith("ada:noshow:"))
async def app_noshow(cq: CallbackQuery) -> None:
    app_id = int(cq.data.split(":")[2])
    db.set_status(app_id, "no_show")
    await cq.answer("Отмечено: не пришёл")
    await app_show(cq.model_copy(update={"data": f"ada:show:{app_id}"}))


@router.callback_query(F.data.startswith("ada:cancel:"))
async def app_cancel(cq: CallbackQuery, bot: Bot) -> None:
    app_id = int(cq.data.split(":")[2])
    app = db.appointment(app_id)
    if not app:
        await cq.answer("Не найдено", show_alert=True)
        return
    db.set_status(app_id, "cancelled")
    if app["client_tg"]:
        await utils.safe_send(bot, app["client_tg"],
                              "❌ Ваша запись отменена салоном:\n\n"
                              + utils.describe_appointment(app)
                              + "\n\nПожалуйста, выберите другое время или свяжитесь с нами.",
                              kb.back_kb("bk:start", "📅 Записаться заново"))
    await notify_waitlist(bot, app)
    await cq.answer("Запись отменена")
    await app_show(cq.model_copy(update={"data": f"ada:show:{app_id}"}))


@router.callback_query(F.data.startswith("ada:price:"))
async def app_price(cq: CallbackQuery, state: FSMContext) -> None:
    app_id = int(cq.data.split(":")[2])
    await _ask(cq, state, "app_price", "Введите итоговую сумму (число):", app_id=app_id)
    await cq.answer()


@router.callback_query(F.data.startswith("ada:note:"))
async def app_note(cq: CallbackQuery, state: FSMContext) -> None:
    app_id = int(cq.data.split(":")[2])
    await _ask(cq, state, "app_note", "Введите комментарий к записи:", app_id=app_id)
    await cq.answer()


@router.callback_query(F.data.startswith("ada:card:"))
async def app_card(cq: CallbackQuery) -> None:
    app = db.appointment(int(cq.data.split(":")[2]))
    if not app or not app["client_id"]:
        await cq.answer("У записи нет карточки клиента (внешний клиент)", show_alert=True)
        return
    await _show_client_card(cq, app["client_id"])
    await cq.answer()


@router.callback_query(F.data.startswith("ada:move:"))
async def app_move(cq: CallbackQuery, state: FSMContext) -> None:
    app_id = int(cq.data.split(":")[2])
    await _ask(cq, state, "app_move", "Введите новую дату и время в формате «05.08.2026 14:30»:",
               app_id=app_id)
    await cq.answer()


# ============================================================= new appointment

@router.callback_query(F.data == "ad:new")
async def new_app(cq: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _pick_master(cq, config.now().date())


@router.callback_query(F.data.startswith("adn:start:"))
async def new_app_day(cq: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _pick_master(cq, _d(cq.data.split(":")[2]))


async def _pick_master(cq: CallbackQuery, day: date) -> None:
    ms = db.masters()
    ds = day.strftime(DFMT)
    if len(ms) == 1:
        await _pick_service(cq, ms[0]["id"], day)
        return
    await _edit(cq, "Кому записываем? Выберите мастера:",
                kb.masters_kb(ms, lambda i: f"adn:m:{i}:{ds}", back_cb="ad:menu"))
    await cq.answer()


@router.callback_query(F.data.startswith("adn:m:"))
async def new_app_master(cq: CallbackQuery) -> None:
    _, _, mid, ds = cq.data.split(":")
    await _pick_service(cq, int(mid), _d(ds))


async def _pick_service(cq: CallbackQuery, master_id: int, day: date) -> None:
    ds = day.strftime(DFMT)
    await _edit(cq, "Выберите услугу:",
                kb.services_kb(db.services(), lambda i: f"adn:s:{master_id}:{i}:{ds}",
                               back_cb="ad:menu"))
    await cq.answer()


@router.callback_query(F.data.startswith("adn:s:"))
async def new_app_service(cq: CallbackQuery) -> None:
    _, _, mid, sid, ds = cq.data.split(":")
    await _new_calendar(cq, int(mid), int(sid), _d(ds).replace(day=1))


@router.callback_query(F.data.startswith("adn:cal:"))
async def new_app_cal(cq: CallbackQuery) -> None:
    _, _, mid, sid, ds = cq.data.split(":")
    await _new_calendar(cq, int(mid), int(sid), _d(ds))


async def _new_calendar(cq: CallbackQuery, master_id: int, service_id: int, month_first: date) -> None:
    await _edit(cq, "Выберите дату (админ может ставить запись на любой день, даже вне графика):",
                kb.calendar_kb(month_first, set(),
                               day_cb=lambda d: f"adn:d:{master_id}:{service_id}:{d.strftime(DFMT)}",
                               nav_cb=lambda d: f"adn:cal:{master_id}:{service_id}:{d.strftime(DFMT)}",
                               back_cb="ad:menu", mark_all=True))
    await cq.answer()


@router.callback_query(F.data.startswith("adn:d:"))
async def new_app_day_slots(cq: CallbackQuery) -> None:
    _, _, mid, sid, ds = cq.data.split(":")
    master_id, service_id, day = int(mid), int(sid), _d(ds)
    srv = db.service(service_id)
    slots = utils.free_slots(master_id, srv, day)
    extra = [InlineKeyboardButton(text="⌨️ Ввести время вручную",
                                  callback_data=f"adn:manual:{master_id}:{service_id}:{ds}")]
    text = (f"{utils.human_day(day).capitalize()} · {srv['name']} ({srv['duration_min']} мин)\n\n"
            + ("Свободные слоты:" if slots else "Свободных слотов нет — можно поставить вручную."))
    await _edit(cq, text, kb.slots_kb(
        slots, lambda s: f"adn:t:{master_id}:{service_id}:{ds}:{s.strftime('%H%M')}",
        back_cb=f"adn:cal:{master_id}:{service_id}:{day.replace(day=1).strftime(DFMT)}",
        extra=extra))
    await cq.answer()


@router.callback_query(F.data.startswith("adn:manual:"))
async def new_app_manual(cq: CallbackQuery, state: FSMContext) -> None:
    _, _, mid, sid, ds = cq.data.split(":")
    await _ask(cq, state, "new_time", "Введите время начала (например 14:30):",
               master_id=int(mid), service_id=int(sid), day=ds)
    await cq.answer()


@router.callback_query(F.data.startswith("adn:t:"))
async def new_app_time(cq: CallbackQuery, state: FSMContext) -> None:
    _, _, mid, sid, ds, ts = cq.data.split(":")
    await _ask(cq, state, "new_name",
               "Имя клиента (или «-», если без имени):",
               master_id=int(mid), service_id=int(sid), day=ds, time=ts)
    await cq.answer()


def _source_kb() -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    codes = ["phone", "whatsapp", "viber", "telegram", "instagram", "booksy", "walkin", "admin"]
    row: list[InlineKeyboardButton] = []
    for c in codes:
        row.append(InlineKeyboardButton(text=utils.SOURCE_RU[c], callback_data=f"adn:src:{c}"))
        if len(row) == 2:
            b.row(*row)
            row = []
    if row:
        b.row(*row)
    return b


@router.callback_query(F.data.startswith("adn:src:"))
async def new_app_source(cq: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    source = cq.data.split(":")[2]
    data = await state.get_data()
    await state.clear()

    master_id = data["master_id"]
    service_id = data["service_id"]
    day = _d(data["day"])
    hh, mm = int(data["time"][:2]), int(data["time"][2:])
    srv = db.service(service_id)
    start = datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm)
    end = start + timedelta(minutes=srv["duration_min"])

    overlap = [a for a in db.day_appointments(master_id, day)
               if utils.parse_dt(a["start_at"]) < end and start < utils.parse_dt(a["end_at"])]

    app_id = db.create_appointment(
        client_id=None, master_id=master_id, service_id=service_id,
        start_at=start, end_at=end, source=source, price=srv["price"],
        client_name=data.get("client_name") or "Клиент",
        client_phone=data.get("client_phone") or "",
        created_by=cq.from_user.id)

    app = db.appointment(app_id)
    warn = "\n\n⚠️ Внимание: пересекается с другой записью!" if overlap else ""
    await _edit(cq, "✅ <b>Запись создана</b>\nСлот теперь недоступен в боте.\n\n"
                + utils.describe_appointment(app, with_client=True) + warn,
                kb.admin_appointment_kb(app_id))
    await cq.answer("Создано")


# ============================================================= block time / day off

@router.callback_query(F.data == "ad:block")
async def block_menu(cq: CallbackQuery) -> None:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🚫 Выходной (один день)", callback_data="adb:kind:dayoff"))
    b.row(InlineKeyboardButton(text="🏖 Отпуск (диапазон дат)", callback_data="adb:kind:vacation"))
    b.row(InlineKeyboardButton(text="⏸ Перерыв / блок времени", callback_data="adb:kind:break"))
    b.row(InlineKeyboardButton(text="🕘 Особый график на день", callback_data="adb:kind:custom"))
    b.row(InlineKeyboardButton(text="📋 Список исключений", callback_data="adb:list"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "Что нужно закрыть в расписании?", b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("adb:kind:"))
async def block_kind(cq: CallbackQuery, state: FSMContext) -> None:
    kind = cq.data.split(":")[2]
    prompts = {
        "dayoff": "Введите дату выходного (например 12.08.2026):",
        "vacation": "Введите диапазон дат отпуска: «12.08.2026 - 20.08.2026»",
        "break": "Введите дату и интервал: «12.08.2026 13:00-14:00»",
        "custom": "Введите дату и рабочие часы на этот день: «12.08.2026 12:00-16:00»",
    }
    master_id = db.masters()[0]["id"] if len(db.masters()) == 1 else 0
    if master_id == 0:
        await _edit(cq, "Выберите мастера:",
                    kb.masters_kb(db.masters(), lambda i: f"adb:m:{kind}:{i}", back_cb="ad:block"))
        await cq.answer()
        return
    await _ask(cq, state, "block", prompts[kind], kind=kind, master_id=master_id)
    await cq.answer()


@router.callback_query(F.data.startswith("adb:m:"))
async def block_master(cq: CallbackQuery, state: FSMContext) -> None:
    _, _, kind, mid = cq.data.split(":")
    prompts = {
        "dayoff": "Введите дату выходного (например 12.08.2026):",
        "vacation": "Введите диапазон дат отпуска: «12.08.2026 - 20.08.2026»",
        "break": "Введите дату и интервал: «12.08.2026 13:00-14:00»",
        "custom": "Введите дату и рабочие часы на этот день: «12.08.2026 12:00-16:00»",
    }
    await _ask(cq, state, "block", prompts[kind], kind=kind, master_id=int(mid))
    await cq.answer()


@router.callback_query(F.data == "adb:list")
async def block_list(cq: CallbackQuery) -> None:
    b = InlineKeyboardBuilder()
    lines = ["<b>Исключения в расписании</b>\n"]
    empty = True
    for m in db.masters():
        for e in db.upcoming_exceptions(m["id"]):
            empty = False
            kind = {"dayoff": "выходной", "vacation": "отпуск", "break": "перерыв",
                    "custom": "особый график"}.get(e["kind"], e["kind"])
            span = f" {e['start_time']}–{e['end_time']}" if e["start_time"] else ""
            lines.append(f"• {m['name']}: {e['day']} — {kind}{span}")
            b.row(InlineKeyboardButton(text=f"🗑 {e['day']} {kind}", callback_data=f"adb:del:{e['id']}"))
    if empty:
        lines.append("Пусто.")
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data="ad:block"))
    await _edit(cq, "\n".join(lines), b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("adb:del:"))
async def block_del(cq: CallbackQuery) -> None:
    db.delete_exception(int(cq.data.split(":")[2]))
    await cq.answer("Удалено")
    await block_list(cq)


# ============================================================= clients / CRM

@router.callback_query(F.data == "ad:clients")
async def clients_menu(cq: CallbackQuery, state: FSMContext) -> None:
    total = len(db.all_clients())
    churn = db.churn_clients()
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🔎 Найти клиента", callback_data="adc:search"))
    b.row(InlineKeyboardButton(text=f"😴 Давно не были ({len(churn)})", callback_data="adc:churn"))
    b.row(InlineKeyboardButton(text="📋 Последние клиенты", callback_data="adc:recent"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, f"👥 <b>База клиентов</b>\nВсего: {total}\n"
                    f"Не были больше {config.CHURN_DAYS} дней: {len(churn)}", b.as_markup())
    await cq.answer()


@router.callback_query(F.data == "adc:search")
async def clients_search(cq: CallbackQuery, state: FSMContext) -> None:
    await _ask(cq, state, "search_client", "Введите имя, телефон или @username клиента:")
    await cq.answer()


def _clients_list_kb(rows, back: str = "ad:clients"):
    b = InlineKeyboardBuilder()
    for c in rows[:30]:
        label = c["name"] or c["phone"] or f"id{c['id']}"
        b.row(InlineKeyboardButton(text=f"👤 {label}", callback_data=f"adc:card:{c['id']}"))
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=back))
    return b.as_markup()


@router.callback_query(F.data == "adc:churn")
async def clients_churn(cq: CallbackQuery) -> None:
    rows = db.churn_clients()
    text = (f"😴 Не были больше {config.CHURN_DAYS} дней — {len(rows)} чел.\n"
            "Хороший сегмент для рассылки по пустым окнам." if rows else "Таких клиентов нет 👌")
    await _edit(cq, text, _clients_list_kb(rows))
    await cq.answer()


@router.callback_query(F.data == "adc:recent")
async def clients_recent(cq: CallbackQuery) -> None:
    rows = list(reversed(db.all_clients()))[:30]
    await _edit(cq, "📋 Последние клиенты:", _clients_list_kb(rows))
    await cq.answer()


async def _show_client_card(cq: CallbackQuery, client_id: int) -> None:
    c = db.client(client_id)
    if not c:
        await cq.answer("Клиент не найден", show_alert=True)
        return
    st = db.client_stats(client_id)
    last = utils.parse_dt(st["last"]) if st["last"] else None
    days_ago = (config.now() - last).days if last else None
    status = "новый"
    if days_ago is not None:
        status = "активный" if days_ago <= config.CHURN_DAYS else f"отвалился ({days_ago} дн.)"

    lines = [f"👤 <b>{c['name'] or 'Без имени'}</b>"]
    if c["phone"]:
        lines.append(f"📞 {c['phone']}")
    if c["username"]:
        lines.append(f"✈️ @{c['username']}")
    lines.append(f"\n📊 Визитов: {st['visits']} · Сумма: {utils.money(st['total'])} · "
                 f"Средний чек: {utils.money(st['avg'])}")
    lines.append(f"🏷 Статус: {status}")
    if last:
        lines.append(f"🗓 Последний визит: {utils.human_day(last.date())}")
    if c["notes"]:
        lines.append(f"\n📝 <b>Заметки мастера:</b>\n{c['notes']}")

    hist = db.client_appointments(client_id, upcoming=False, limit=10)
    upcoming = db.client_appointments(client_id, upcoming=True)
    if upcoming:
        lines.append("\n<b>Предстоящие:</b>")
        for a in upcoming:
            lines.append(f"• {utils.human_dt(utils.parse_dt(a['start_at']))} — {a['service_name']}")
    if hist:
        lines.append("\n<b>История:</b>")
        for a in hist:
            d = utils.parse_dt(a["start_at"])
            lines.append(f"• {d:%d.%m.%Y} — {a['service_name'] or '—'} · "
                         f"{utils.money(a['price'])} · {utils.STATUS_RU.get(a['status'], '')}")

    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📝 Заметки мастера", callback_data=f"adc:note:{client_id}"))
    b.row(InlineKeyboardButton(text="✉️ Написать клиенту", callback_data=f"adc:msg:{client_id}"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "\n".join(lines), b.as_markup())


@router.callback_query(F.data.startswith("adc:card:"))
async def client_card(cq: CallbackQuery) -> None:
    await _show_client_card(cq, int(cq.data.split(":")[2]))
    await cq.answer()


@router.callback_query(F.data.startswith("adc:note:"))
async def client_note(cq: CallbackQuery, state: FSMContext) -> None:
    cid = int(cq.data.split(":")[2])
    c = db.client(cid)
    await _ask(cq, state, "client_note",
               "Введите заметки (формула окраски, длина, аллергии, пожелания).\n"
               f"Текущие:\n<code>{c['notes'] or '—'}</code>", client_id=cid)
    await cq.answer()


@router.callback_query(F.data.startswith("adc:msg:"))
async def client_msg(cq: CallbackQuery, state: FSMContext) -> None:
    cid = int(cq.data.split(":")[2])
    await _ask(cq, state, "client_msg", "Введите текст сообщения клиенту:", client_id=cid)
    await cq.answer()


# ============================================================= stats / export

@router.callback_query(F.data == "ad:stats")
async def ad_stats(cq: CallbackQuery) -> None:
    s = db.stats(30)
    lines = [f"📊 <b>Статистика за {s['days']} дней</b>\n",
             f"Записей всего: {s['total']}",
             f"Выполнено: {s['done']}",
             f"Выручка: {utils.money(s['revenue'])}",
             f"Средний чек: {utils.money(s['avg_check'])}",
             f"Отмен: {s['cancelled']} · Не пришли: {s['no_show']}",
             f"Новых клиентов: {s['new_clients']}"]
    if s["by_source"]:
        lines.append("\n<b>Источники записи:</b>")
        for r in s["by_source"]:
            lines.append(f"• {utils.SOURCE_RU.get(r['source'], r['source'])}: {r['n']}")
    if s["top_services"]:
        lines.append("\n<b>Топ услуг:</b>")
        for r in s["top_services"]:
            lines.append(f"• {r['name'] or '—'}: {r['n']} · {utils.money(r['sum'])}")
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📤 Экспорт CSV", callback_data="ad:export"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "\n".join(lines), b.as_markup())
    await cq.answer()


@router.callback_query(F.data == "ad:export")
async def ad_export(cq: CallbackQuery) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["id", "дата", "начало", "конец", "клиент", "телефон", "услуга", "мастер",
                "статус", "источник", "сумма", "комментарий"])
    for a in db.export_rows():
        st = utils.parse_dt(a["start_at"])
        w.writerow([a["id"], st.strftime("%Y-%m-%d"), st.strftime("%H:%M"),
                    utils.parse_dt(a["end_at"]).strftime("%H:%M"),
                    utils.app_client_name(a), utils.app_client_contact(a),
                    a["service_name"] or "", a["master_name"] or "",
                    a["status"], a["source"], a["price"] or "", a["comment"] or ""])
    data = "\ufeff" + buf.getvalue()  # BOM, чтобы Excel корректно открыл UTF-8
    fname = f"appointments_{config.now():%Y%m%d_%H%M}.csv"
    await cq.message.answer_document(
        BufferedInputFile(data.encode("utf-8"), filename=fname),
        caption="Выгрузка всех записей. Открывается в Excel / Google Sheets.")
    await cq.answer()


# ============================================================= dead slots

@router.callback_query(F.data == "ad:dead")
async def dead_slots(cq: CallbackQuery) -> None:
    day = config.now().date() + timedelta(days=1)
    await _dead_screen(cq, day)
    await cq.answer()


@router.callback_query(F.data.startswith("ad:deadday:"))
async def dead_slots_day(cq: CallbackQuery) -> None:
    await _dead_screen(cq, _d(cq.data.split(":")[2]))
    await cq.answer()


async def _dead_screen(cq: CallbackQuery, day: date) -> None:
    lines = [f"📣 <b>Пустые окна · {utils.human_day(day)}</b>\n"]
    any_free = False
    for m in db.masters():
        windows = utils.merge_free_windows(m["id"], day)
        if windows:
            any_free = True
        lines.append(f"👩‍🎨 {m['name']}: " +
                     (", ".join(f"{a:%H:%M}–{b:%H:%M}" for a, b in windows) if windows else "всё занято"))
    segment = db.churn_clients()
    lines.append(f"\nСегмент для рассылки: {len(segment)} клиентов, "
                 f"которые не были больше {config.CHURN_DAYS} дней "
                 f"(отправим максимум {config.DEAD_SLOT_LIMIT}).")

    b = InlineKeyboardBuilder()
    ds = day.strftime(DFMT)
    if any_free and segment:
        b.row(InlineKeyboardButton(text=f"📤 Разослать {min(len(segment), config.DEAD_SLOT_LIMIT)} клиентам",
                                   callback_data=f"ad:deadsend:{ds}"))
    b.row(InlineKeyboardButton(text="‹ пред. день", callback_data=f"ad:deadday:{(day - timedelta(days=1)).strftime(DFMT)}"),
          InlineKeyboardButton(text="след. день ›", callback_data=f"ad:deadday:{(day + timedelta(days=1)).strftime(DFMT)}"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "\n".join(lines), b.as_markup())


@router.callback_query(F.data.startswith("ad:deadsend:"))
async def dead_send(cq: CallbackQuery, bot: Bot) -> None:
    day = _d(cq.data.split(":")[2])
    sent = await broadcast_dead_slots(bot, day)
    await cq.answer(f"Отправлено: {sent}", show_alert=True)
    await _dead_screen(cq, day)


async def broadcast_dead_slots(bot: Bot, day: date) -> int:
    """Рассылка по сегменту «давно не были» о свободных окнах."""
    windows_by_master = {}
    for m in db.masters():
        w = utils.merge_free_windows(m["id"], day)
        if w:
            windows_by_master[m["name"]] = w
    if not windows_by_master:
        return 0

    text_windows = "\n".join(
        f"👩‍🎨 {name}: " + ", ".join(f"{a:%H:%M}–{b:%H:%M}" for a, b in w)
        for name, w in windows_by_master.items())

    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📅 Записаться", callback_data="bk:start"))
    markup = b.as_markup()

    sent = 0
    for c in db.churn_clients():
        if sent >= config.DEAD_SLOT_LIMIT:
            break
        if db.was_sent("deadslot", client_id=c["id"], within_days=14):
            continue
        ok = await utils.safe_send(
            bot, c["tg_id"],
            f"Здравствуйте, {c['name']}! ✂️\n\n"
            f"На {utils.human_day(day)} освободилось время:\n{text_windows}\n\n"
            "Если давно собирались обновить стрижку — отличный момент. "
            "Нажмите «Записаться», чтобы выбрать удобное время.",
            markup)
        if ok:
            db.mark_sent("deadslot", client_id=c["id"])
            sent += 1
    return sent


# ============================================================= waitlist

@router.callback_query(F.data == "ad:waitlist")
async def ad_waitlist(cq: CallbackQuery) -> None:
    rows = db.active_waitlist()
    b = InlineKeyboardBuilder()
    lines = ["⏳ <b>Лист ожидания</b>\n"]
    if not rows:
        lines.append("Пусто.")
    for w in rows:
        lines.append(f"• {w['client_name']} — {w['service_name'] or 'любая услуга'} · "
                     f"{w['day'] or 'любой день'}")
        b.row(InlineKeyboardButton(text=f"🗑 {w['client_name']} {w['day'] or ''}",
                                   callback_data=f"adw:del:{w['id']}"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "\n".join(lines), b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("adw:del:"))
async def waitlist_del(cq: CallbackQuery) -> None:
    db.close_waitlist(int(cq.data.split(":")[2]))
    await cq.answer("Удалено")
    await ad_waitlist(cq)


# ============================================================= services

@router.callback_query(F.data == "ad:services")
async def ad_services(cq: CallbackQuery) -> None:
    b = InlineKeyboardBuilder()
    lines = ["💇 <b>Услуги</b>\n(длительность · буфер · цена · напоминание «пора подстричься»)\n"]
    for s in db.services(active_only=False):
        flag = "" if s["is_active"] else " ⛔️"
        lines.append(f"• {s['name']}{flag} — {s['duration_min']} мин · +{s['buffer_min']} мин · "
                     f"{utils.money(s['price'])} · {s['remind_after_days']} дн.")
        b.row(InlineKeyboardButton(text=f"✏️ {s['name']}", callback_data=f"ads:edit:{s['id']}"))
    b.row(InlineKeyboardButton(text="➕ Добавить услугу", callback_data="ads:new"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "\n".join(lines), b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("ads:edit:"))
async def service_edit(cq: CallbackQuery) -> None:
    sid = int(cq.data.split(":")[2])
    s = db.service(sid)
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text=f"⏱ Длительность: {s['duration_min']} мин",
                               callback_data=f"ads:f:{sid}:duration_min"))
    b.row(InlineKeyboardButton(text=f"➕ Буфер: {s['buffer_min']} мин",
                               callback_data=f"ads:f:{sid}:buffer_min"))
    b.row(InlineKeyboardButton(text=f"💰 Цена: {utils.money(s['price'])}",
                               callback_data=f"ads:f:{sid}:price"))
    b.row(InlineKeyboardButton(text=f"🔔 Напомнить через: {s['remind_after_days']} дн.",
                               callback_data=f"ads:f:{sid}:remind_after_days"))
    b.row(InlineKeyboardButton(text=f"✏️ Название", callback_data=f"ads:f:{sid}:name"))
    b.row(InlineKeyboardButton(text="⛔️ Скрыть" if s["is_active"] else "✅ Показать",
                               callback_data=f"ads:toggle:{sid}"))
    b.row(InlineKeyboardButton(text="⬅️ К списку", callback_data="ad:services"))
    await _edit(cq, f"💇 <b>{s['name']}</b>", b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("ads:toggle:"))
async def service_toggle(cq: CallbackQuery) -> None:
    sid = int(cq.data.split(":")[2])
    s = db.service(sid)
    db.update_service(sid, is_active=0 if s["is_active"] else 1)
    await cq.answer("Готово")
    await service_edit(cq)


@router.callback_query(F.data.startswith("ads:f:"))
async def service_field(cq: CallbackQuery, state: FSMContext) -> None:
    _, _, sid, field = cq.data.split(":")
    titles = {"duration_min": "длительность в минутах", "buffer_min": "буфер в минутах",
              "price": "цену", "remind_after_days": "интервал напоминания в днях",
              "name": "новое название"}
    await _ask(cq, state, "svc_field", f"Введите {titles[field]}:", sid=int(sid), field=field)
    await cq.answer()


@router.callback_query(F.data == "ads:new")
async def service_new(cq: CallbackQuery, state: FSMContext) -> None:
    await _ask(cq, state, "svc_new",
               "Введите новую услугу одной строкой:\n"
               "<code>Название; длительность; цена; буфер; напомнить через дней</code>\n\n"
               "Например: <code>Ботокс для волос; 90; 300; 15; 60</code>")
    await cq.answer()


# ============================================================= work schedule

@router.callback_query(F.data == "ad:schedule")
async def ad_schedule(cq: CallbackQuery) -> None:
    b = InlineKeyboardBuilder()
    lines = ["🕘 <b>График работы</b>\n"]
    for m in db.masters():
        lines.append(f"👩‍🎨 <b>{m['name']}</b>")
        for w in db.week_schedule(m["id"]):
            val = f"{w['start_time']}–{w['end_time']}" if w["is_working"] else "выходной"
            lines.append(f"   {config.WEEKDAYS_RU[w['weekday']]}: {val}")
            b.row(InlineKeyboardButton(
                text=f"{m['name'][:10]} · {config.WEEKDAYS_RU[w['weekday']]} · {val}",
                callback_data=f"adw:day:{m['id']}:{w['weekday']}"))
    b.row(InlineKeyboardButton(text="🚫 Выходные и отпуска", callback_data="ad:block"))
    b.row(InlineKeyboardButton(text="⬅️ В меню", callback_data="ad:menu"))
    await _edit(cq, "\n".join(lines), b.as_markup())
    await cq.answer()


@router.callback_query(F.data.startswith("adw:day:"))
async def schedule_day(cq: CallbackQuery, state: FSMContext) -> None:
    _, _, mid, wd = cq.data.split(":")
    await _ask(cq, state, "sched_day",
               f"Рабочие часы на {config.WEEKDAYS_RU[int(wd)]}:\n"
               "введите «10:00-19:00» или слово «выходной»",
               master_id=int(mid), weekday=int(wd))
    await cq.answer()


# ============================================================= text input router

@router.message(Await.value)
async def handle_input(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    action = data.get("action")
    text = (message.text or "").strip()

    async def back_to_menu(msg: str) -> None:
        await state.clear()
        await message.answer(msg, reply_markup=kb.admin_menu_kb())

    # ---- выбор произвольного дня
    if action == "pick_day":
        d = utils.parse_user_date(text)
        if not d:
            await message.answer("Не понял дату. Пример: 05.08.2026")
            return
        await state.clear()
        body, b = _day_text(d)
        await message.answer(body, reply_markup=b.as_markup())
        return

    # ---- новая запись: время вручную
    if action == "new_time":
        t = utils.parse_user_time(text)
        if not t:
            await message.answer("Не понял время. Пример: 14:30")
            return
        await _ask(message, state, "new_name", "Имя клиента (или «-»):",
                   master_id=data["master_id"], service_id=data["service_id"],
                   day=data["day"], time=f"{t.hour:02d}{t.minute:02d}")
        return

    if action == "new_name":
        await _ask(message, state, "new_phone", "Телефон клиента (или «-»):",
                   client_name=("Клиент" if text == "-" else text))
        return

    if action == "new_phone":
        await state.update_data(client_phone=("" if text == "-" else text))
        await state.set_state(Await.value)
        await state.update_data(action="new_source")
        await message.answer("Откуда пришла запись?", reply_markup=_source_kb().as_markup())
        return

    # ---- блокировки расписания
    if action == "block":
        kind = data["kind"]
        master_id = data["master_id"]
        if kind == "dayoff":
            d = utils.parse_user_date(text)
            if not d:
                await message.answer("Не понял дату. Пример: 12.08.2026")
                return
            db.add_exception(master_id, d, "dayoff")
            await back_to_menu(f"🚫 {d:%d.%m.%Y} отмечен как выходной. Слоты в боте закрыты.")
            return
        if kind == "vacation":
            parts = [p.strip() for p in text.replace("—", "-").split("-") if p.strip()]
            if len(parts) < 2:
                await message.answer("Нужен диапазон: «12.08.2026 - 20.08.2026»")
                return
            d1, d2 = utils.parse_user_date(parts[0]), utils.parse_user_date(parts[1])
            if not d1 or not d2 or d2 < d1:
                await message.answer("Не понял даты. Пример: 12.08.2026 - 20.08.2026")
                return
            n = 0
            d = d1
            while d <= d2:
                db.add_exception(master_id, d, "dayoff", comment="отпуск")
                d += timedelta(days=1)
                n += 1
            await back_to_menu(f"🏖 Отпуск на {n} дн. ({d1:%d.%m}–{d2:%d.%m}) внесён.")
            return
        # break / custom: «12.08.2026 13:00-14:00»
        chunks = text.split()
        if len(chunks) < 2:
            await message.answer("Формат: «12.08.2026 13:00-14:00»")
            return
        d = utils.parse_user_date(chunks[0])
        span = chunks[1].replace("—", "-").split("-")
        if not d or len(span) != 2:
            await message.answer("Формат: «12.08.2026 13:00-14:00»")
            return
        t1, t2 = utils.parse_user_time(span[0]), utils.parse_user_time(span[1])
        if not t1 or not t2 or t2 <= t1:
            await message.answer("Не понял интервал времени.")
            return
        db.add_exception(master_id, d, kind, f"{t1:%H:%M}", f"{t2:%H:%M}")
        label = "Перерыв" if kind == "break" else "Особый график"
        await back_to_menu(f"✅ {label} {d:%d.%m.%Y} {t1:%H:%M}–{t2:%H:%M} сохранён.")
        return

    if action == "sched_day":
        mid, wd = data["master_id"], data["weekday"]
        if text.lower().startswith("вых"):
            db.set_day_schedule(mid, wd, "10:00", "19:00", 0)
            await back_to_menu(f"{config.WEEKDAYS_RU[wd]} — выходной.")
            return
        span = text.replace("—", "-").split("-")
        t1 = utils.parse_user_time(span[0]) if len(span) == 2 else None
        t2 = utils.parse_user_time(span[1]) if len(span) == 2 else None
        if not t1 or not t2 or t2 <= t1:
            await message.answer("Формат: «10:00-19:00» или «выходной»")
            return
        db.set_day_schedule(mid, wd, f"{t1:%H:%M}", f"{t2:%H:%M}", 1)
        await back_to_menu(f"{config.WEEKDAYS_RU[wd]}: {t1:%H:%M}–{t2:%H:%M} сохранено.")
        return

    # ---- клиенты
    if action == "search_client":
        rows = db.search_clients(text)
        await state.clear()
        if not rows:
            await message.answer("Никого не нашёл.", reply_markup=kb.admin_menu_kb())
            return
        await message.answer(f"Найдено: {len(rows)}", reply_markup=_clients_list_kb(rows))
        return

    if action == "client_note":
        db.set_client_notes(data["client_id"], text)
        await back_to_menu("📝 Заметки сохранены.")
        return

    if action == "client_msg":
        c = db.client(data["client_id"])
        if not c or not c["tg_id"]:
            await back_to_menu("У клиента нет Telegram — напишите ему в другом канале.")
            return
        ok = await utils.safe_send(bot, c["tg_id"], text)
        await back_to_menu("✉️ Отправлено." if ok else "Не удалось отправить (клиент заблокировал бота).")
        return

    # ---- записи
    if action == "app_price":
        try:
            value = float(text.replace(",", "."))
        except ValueError:
            await message.answer("Нужно число, например 150")
            return
        db.update_appointment(data["app_id"], price=value)
        await back_to_menu(f"💰 Сумма {utils.money(value)} сохранена.")
        return

    if action == "app_note":
        db.update_appointment(data["app_id"], comment=text)
        await back_to_menu("📝 Комментарий сохранён.")
        return

    if action == "app_move":
        chunks = text.split()
        d = utils.parse_user_date(chunks[0]) if chunks else None
        t = utils.parse_user_time(chunks[1]) if len(chunks) > 1 else None
        if not d or not t:
            await message.answer("Формат: «05.08.2026 14:30»")
            return
        app = db.appointment(data["app_id"])
        srv = db.service(app["service_id"]) if app["service_id"] else None
        dur = srv["duration_min"] if srv else 60
        start = datetime.combine(d, datetime.min.time()).replace(hour=t.hour, minute=t.minute)
        db.move_appointment(app["id"], start, start + timedelta(minutes=dur))
        new_app = db.appointment(app["id"])
        if app["client_tg"]:
            await utils.safe_send(bot, app["client_tg"],
                                  "🔄 Ваша запись перенесена салоном:\n\n"
                                  + utils.describe_appointment(new_app),
                                  kb.appointment_kb(app["id"], with_confirm=True))
        await notify_waitlist(bot, app)
        await back_to_menu("🔄 Запись перенесена, клиент уведомлён.")
        return

    # ---- услуги
    if action == "svc_field":
        field = data["field"]
        if field == "name":
            db.update_service(data["sid"], name=text)
        else:
            try:
                value = float(text.replace(",", ".")) if field == "price" else int(text)
            except ValueError:
                await message.answer("Нужно число.")
                return
            db.update_service(data["sid"], **{field: value})
        await back_to_menu("✅ Сохранено.")
        return

    if action == "svc_new":
        parts = [p.strip() for p in text.split(";")]
        if len(parts) < 3:
            await message.answer("Формат: Название; длительность; цена; буфер; напомнить через дней")
            return
        try:
            name = parts[0]
            duration = int(parts[1])
            price = float(parts[2].replace(",", "."))
            buffer_ = int(parts[3]) if len(parts) > 3 and parts[3] else config.DEFAULT_BUFFER_MIN
            remind = int(parts[4]) if len(parts) > 4 and parts[4] else 30
        except ValueError:
            await message.answer("Числа не распознаны. Пример: Ботокс; 90; 300; 15; 60")
            return
        db.add_service(name, duration, price, buffer_, remind)
        await back_to_menu(f"✅ Услуга «{name}» добавлена.")
        return

    await back_to_menu("Не понял. Возвращаю в меню.")
