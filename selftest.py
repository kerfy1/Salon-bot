"""Быстрая самопроверка логики без Telegram: python selftest.py"""
from __future__ import annotations

import os
from datetime import timedelta

os.environ.setdefault("DB_PATH", "selftest.db")

import config  # noqa: E402
import db  # noqa: E402
import utils  # noqa: E402
import keyboards  # noqa: E402
from handlers import admin, client  # noqa: E402,F401
import scheduler  # noqa: E402,F401


def main() -> None:
    if os.path.exists(config.DB_PATH):
        os.remove(config.DB_PATH)
    db.init_db()

    m = db.masters()[0]
    srv = db.services()[0]
    print(f"Мастер: {m['name']}, услуга: {srv['name']} ({srv['duration_min']} мин)")

    day = config.now().date() + timedelta(days=1)
    while not utils.working_intervals(m["id"], day):
        day += timedelta(days=1)

    slots = utils.free_slots(m["id"], srv, day)
    print(f"{day}: свободно слотов — {len(slots)}, первый {slots[0]:%H:%M}, последний {slots[-1]:%H:%M}")
    assert slots, "нет слотов в рабочий день"

    c = db.get_or_create_client(999, "Тестовый клиент", "test")
    start = slots[3]
    end = start + timedelta(minutes=srv["duration_min"])
    app_id = db.create_appointment(client_id=c["id"], master_id=m["id"], service_id=srv["id"],
                                   start_at=start, end_at=end, price=srv["price"])
    after = utils.free_slots(m["id"], srv, day)
    print(f"после записи на {start:%H:%M}: слотов {len(after)} (было {len(slots)})")
    assert start not in after, "слот не заблокировался"
    assert len(after) < len(slots)

    # буфер действительно работает
    buf = timedelta(minutes=srv["buffer_min"])
    for s in after:
        assert not (s < end + buf and start - buf < s + timedelta(minutes=srv["duration_min"])), \
            f"слот {s:%H:%M} нарушает буфер"
    print("буфер между клиентами соблюдается ✔")

    # выходной закрывает день
    db.add_exception(m["id"], day, "dayoff")
    assert utils.free_slots(m["id"], srv, day) == [], "выходной не закрыл слоты"
    print("выходной закрывает день ✔")
    db.ex("DELETE FROM schedule_exceptions WHERE day=?", (day.isoformat(),))

    # перерыв
    db.add_exception(m["id"], day, "break", "13:00", "14:00")
    for s in utils.free_slots(m["id"], srv, day):
        assert not (s.hour == 13 or (s + timedelta(minutes=srv["duration_min"])).hour == 14 and s.hour == 12
                    and s.minute > 0), "перерыв не заблокировал слоты"
    print("перерыв блокирует слоты ✔")

    print("свободные окна дня:", utils.free_windows_text(m["id"], day))

    db.set_status(app_id, "done")
    db.update_appointment(app_id, price=120)
    st = db.client_stats(c["id"])
    print("CRM:", st)
    print("Статистика:", {k: v for k, v in db.stats().items() if not isinstance(v, list)})
    print("Строк для экспорта:", len(db.export_rows()))

    # разбор пользовательского ввода
    assert utils.parse_user_date("05.08.2026").isoformat() == "2026-08-05"
    assert utils.parse_user_date("завтра") == config.now().date() + timedelta(days=1)
    assert utils.parse_user_time("14:30").hour == 14
    print("парсинг дат/времени ✔")

    # клавиатуры строятся без ошибок
    keyboards.calendar_kb(day.replace(day=1), {day}, lambda d: f"x:{d}", lambda d: f"y:{d}", "back")
    keyboards.slots_kb(slots[:5], lambda s: f"t:{s:%H%M}")
    keyboards.admin_menu_kb()
    keyboards.services_kb(db.services(), lambda i: f"s:{i}")
    print("клавиатуры строятся ✔")

    os.remove(config.DB_PATH)
    print("\nВСЁ ОК ✅")


if __name__ == "__main__":
    main()
