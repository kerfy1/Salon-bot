"""Интеграционный прогон сценариев без сети (заглушка сессии Telegram)."""
from __future__ import annotations

import asyncio
import datetime as dt
import os

os.environ["DB_PATH"] = "itest.db"
os.environ["ADMIN_IDS"] = "777"
os.environ["BOT_TOKEN"] = "123456:AAHkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkk"

import config  # noqa: E402
import db  # noqa: E402
import utils  # noqa: E402

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402
from aiogram.types import CallbackQuery, Chat, Message, Update, User  # noqa: E402

from handlers import admin, client  # noqa: E402

CALLS: list[tuple[str, object]] = []


class FakeSession:
    async def __call__(self, bot, method, timeout=None):
        name = type(method).__name__
        CALLS.append((name, method))
        if name in ("SendMessage", "EditMessageText", "SendDocument"):
            return Message(message_id=len(CALLS) + 500, date=dt.datetime.now(),
                           chat=Chat(id=getattr(method, "chat_id", 1) or 1, type="private"),
                           text=getattr(method, "text", None) or "").as_(bot)
        return True

    async def close(self):
        pass


CLIENT = User(id=555, is_bot=False, first_name="Анна", username="anna")
ADMIN = User(id=777, is_bot=False, first_name="Хозяйка")

uid = [0]


def nxt() -> int:
    uid[0] += 1
    return uid[0]


def msg(user: User, text: str) -> Update:
    return Update(update_id=nxt(),
                  message=Message(message_id=nxt(), date=dt.datetime.now(),
                                  chat=Chat(id=user.id, type="private"),
                                  from_user=user, text=text))


def cb(user: User, data: str) -> Update:
    m = Message(message_id=nxt(), date=dt.datetime.now(),
                chat=Chat(id=user.id, type="private"), text="prev")
    return Update(update_id=nxt(),
                  callback_query=CallbackQuery(id=str(nxt()), from_user=user,
                                               chat_instance="ci", data=data, message=m))


def last_text() -> str:
    for name, m in reversed(CALLS):
        if name in ("SendMessage", "EditMessageText"):
            return (getattr(m, "text", "") or "")[:400]
    return ""


def last_markup():
    for name, m in reversed(CALLS):
        if name in ("SendMessage", "EditMessageText"):
            return getattr(m, "reply_markup", None)
    return None


def buttons() -> list[str]:
    mk = last_markup()
    if not mk or not getattr(mk, "inline_keyboard", None):
        return []
    return [b.callback_data for row in mk.inline_keyboard for b in row if b.callback_data]


async def main() -> None:
    if os.path.exists(config.DB_PATH):
        os.remove(config.DB_PATH)
    db.init_db()

    bot = Bot(token=config.BOT_TOKEN, session=FakeSession(),
              default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(admin.router)
    dp.include_router(client.router)

    async def feed(u: Update, label: str) -> None:
        CALLS.clear()
        await dp.feed_update(bot, u)
        print(f"— {label}: {len(CALLS)} вызов(ов) API")
        assert CALLS, f"нет ответа на {label}"

    # ---------- клиент ----------
    await feed(msg(CLIENT, "/start"), "/start")
    assert "Здравствуйте" in last_text()

    await feed(msg(CLIENT, "💇 Услуги и цены"), "прайс")
    await feed(msg(CLIENT, "ℹ️ О салоне"), "о салоне")
    await feed(msg(CLIENT, "📅 Записаться"), "меню услуг")
    svc_cb = [b for b in buttons() if b.startswith("bk:svc:")][0]

    await feed(cb(CLIENT, svc_cb), "выбор услуги → календарь")
    day_cb = [b for b in buttons() if b.startswith("bk:day:")][-1]

    await feed(cb(CLIENT, day_cb), "выбор дня → слоты")
    slot_cb = [b for b in buttons() if b.startswith("bk:slot:")][0]

    await feed(cb(CLIENT, slot_cb), "выбор времени → подтверждение")
    ok_cb = [b for b in buttons() if b.startswith("bk:ok:")][0]

    await feed(cb(CLIENT, ok_cb), "подтверждение записи")
    apps = db.q("SELECT * FROM appointments")
    assert len(apps) == 1, "запись не создана"
    app_id = apps[0]["id"]
    print(f"  создана запись #{app_id} на {apps[0]['start_at']}")

    await feed(msg(CLIENT, "+48123456789"), "телефон")
    assert db.client_by_tg(555)["phone"], "телефон не сохранён"

    await feed(msg(CLIENT, "🗂 Мои записи"), "мои записи")
    assert "Ваши записи" in last_text()

    await feed(cb(CLIENT, f"my:show:{app_id}"), "карточка записи")
    await feed(cb(CLIENT, f"rm:conf:{app_id}"), "подтверждение визита")
    assert db.appointment(app_id)["status"] == "confirmed"

    await feed(cb(CLIENT, f"my:resch:{app_id}"), "перенос: календарь")
    rday = [b for b in buttons() if b.startswith("rs:day:")][-1]
    await feed(cb(CLIENT, rday), "перенос: слоты")
    rok = [b for b in buttons() if b.startswith("rs:ok:")][0]
    await feed(cb(CLIENT, rok), "перенос: сохранение")
    print("  новое время:", db.appointment(app_id)["start_at"])

    # ---------- админ ----------
    await feed(msg(ADMIN, "/admin"), "админ-меню")
    await feed(cb(ADMIN, "ad:day:0"), "день сегодня")
    await feed(cb(ADMIN, "ad:week"), "неделя")
    await feed(cb(ADMIN, "ad:stats"), "статистика")
    await feed(cb(ADMIN, "ad:export"), "экспорт CSV")
    assert any(n == "SendDocument" for n, _ in CALLS), "CSV не отправлен"

    await feed(cb(ADMIN, "ad:clients"), "клиенты")
    await feed(cb(ADMIN, "adc:recent"), "последние клиенты")
    card = [b for b in buttons() if b.startswith("adc:card:")][0]
    await feed(cb(ADMIN, card), "карточка клиента")
    assert "Визитов" in last_text()

    await feed(cb(ADMIN, card.replace("card", "note")), "заметки: запрос")
    await feed(msg(ADMIN, "Окраска 7.1, аллергия на аммиак"), "заметки: сохранение")
    assert "аммиак" in (db.client_by_tg(555)["notes"] or "")

    # ручная запись из WhatsApp
    await feed(cb(ADMIN, "ad:new"), "новая запись: услуги")
    s_cb = [b for b in buttons() if b.startswith("adn:s:")][0]
    await feed(cb(ADMIN, s_cb), "новая запись: календарь")
    d_cb = [b for b in buttons() if b.startswith("adn:d:")][1]
    await feed(cb(ADMIN, d_cb), "новая запись: слоты")
    t_cb = [b for b in buttons() if b.startswith("adn:t:")][0]
    await feed(cb(ADMIN, t_cb), "новая запись: имя")
    await feed(msg(ADMIN, "Марина (WhatsApp)"), "новая запись: телефон")
    await feed(msg(ADMIN, "+48111222333"), "новая запись: источник")
    await feed(cb(ADMIN, "adn:src:whatsapp"), "новая запись: сохранение")
    ext = db.q("SELECT * FROM appointments WHERE source='whatsapp'")
    assert len(ext) == 1, "внешняя запись не создана"
    print("  внешняя запись:", ext[0]["start_at"], ext[0]["client_name"])

    # слот действительно занят
    start = utils.parse_dt(ext[0]["start_at"])
    srv = db.service(ext[0]["service_id"])
    assert not utils.slot_is_free(ext[0]["master_id"], srv, start), "слот не заблокирован"
    print("  слот заблокирован в боте ✔")

    # выходной
    await feed(cb(ADMIN, "ad:block"), "блокировки")
    await feed(cb(ADMIN, "adb:kind:dayoff"), "выходной: запрос даты")
    target = (config.now().date() + dt.timedelta(days=3))
    await feed(msg(ADMIN, target.strftime("%d.%m.%Y")), "выходной: сохранение")
    assert utils.free_slots(1, srv, target) == [], "выходной не сработал"
    print("  выходной закрывает день ✔")

    await feed(cb(ADMIN, "ad:dead"), "мёртвые окна")
    await feed(cb(ADMIN, "ad:waitlist"), "лист ожидания")
    await feed(cb(ADMIN, "ad:services"), "услуги")
    e_cb = [b for b in buttons() if b.startswith("ads:edit:")][0]
    await feed(cb(ADMIN, e_cb), "услуга: карточка")
    f_cb = [b for b in buttons() if b.startswith("ads:f:") and b.endswith("price")][0]
    await feed(cb(ADMIN, f_cb), "услуга: запрос цены")
    await feed(msg(ADMIN, "155"), "услуга: сохранение цены")
    assert db.services()[0]["price"] == 155

    await feed(cb(ADMIN, "ad:schedule"), "график")
    w_cb = [b for b in buttons() if b.startswith("adw:day:")][0]
    await feed(cb(ADMIN, w_cb), "график: запрос часов")
    await feed(msg(ADMIN, "09:00-20:00"), "график: сохранение")

    # админ отменяет запись → клиент получает уведомление
    await feed(cb(ADMIN, f"ada:show:{app_id}"), "админ: карточка записи")
    await feed(cb(ADMIN, f"ada:cancel:{app_id}"), "админ: отмена записи")
    assert db.appointment(app_id)["status"] == "cancelled"

    # лист ожидания
    await feed(msg(CLIENT, "📅 Записаться"), "клиент: снова услуги")
    await feed(cb(CLIENT, svc_cb), "клиент: календарь")
    dcb = [b for b in buttons() if b.startswith("bk:day:")][-1]
    await feed(cb(CLIENT, dcb), "клиент: слоты")
    wl = [b for b in buttons() if b.startswith("wl:add:")][0]
    await feed(cb(CLIENT, wl), "клиент: лист ожидания")
    assert db.active_waitlist(), "лист ожидания пуст"
    print("  лист ожидания работает ✔")

    # повтор как в прошлый раз
    db.set_status(app_id, "done")
    await feed(msg(CLIENT, "🔁 Как в прошлый раз"), "повтор последней услуги")

    # напоминания
    import scheduler
    upcoming = utils.parse_dt(ext[0]["start_at"])
    db.ex("UPDATE appointments SET client_id=1, start_at=?, end_at=?, status='booked' WHERE id=?",
          ((config.now() + dt.timedelta(hours=23)).strftime("%Y-%m-%d %H:%M"),
           (config.now() + dt.timedelta(hours=24)).strftime("%Y-%m-%d %H:%M"), ext[0]["id"]))
    CALLS.clear()
    await scheduler.visit_reminders(bot)
    assert db.was_sent("24h", appointment_id=ext[0]["id"]), "напоминание за 24ч не ушло"
    print("— напоминание за 24ч отправлено ✔")

    # оповещение листа ожидания об освободившемся окне
    from handlers.client import notify_waitlist
    freed = db.appointment(app_id)
    db.add_waitlist(db.client_by_tg(555)["id"], freed["master_id"], freed["service_id"],
                    utils.parse_dt(freed["start_at"]).date())
    CALLS.clear()
    await notify_waitlist(bot, freed)
    assert any(n == "SendMessage" for n, _ in CALLS), "лист ожидания не оповещён"
    print("— лист ожидания получил уведомление об окне ✔")

    # напоминание «пора подстричься»
    long_ago = (config.now() - dt.timedelta(days=120)).strftime("%Y-%m-%d %H:%M")
    db.ex("DELETE FROM appointments WHERE id<>?", (app_id,))
    db.ex("DELETE FROM notifications")
    db.ex("UPDATE appointments SET status='done', start_at=?, end_at=? WHERE id=?",
          (long_ago, long_ago, app_id))
    CALLS.clear()
    await scheduler.revisit_reminders(bot)
    assert db.was_sent("revisit", appointment_id=app_id), "напоминание «пора подстричься» не ушло"
    print("— напоминание «пора подстричься» отправлено ✔")

    os.remove(config.DB_PATH)
    print("\nИНТЕГРАЦИОННЫЙ ТЕСТ ПРОЙДЕН ✅")


if __name__ == "__main__":
    asyncio.run(main())
