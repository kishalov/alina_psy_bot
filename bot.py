"""Telegram-бот записи на сессии с напоминаниями.

Клиент: выбирает день и время из свободных слотов, видит и отменяет свои записи.
Психолог (ADMIN_ID): получает уведомления о записях/отменах и напоминания,
управляет расписанием командами (/admin).
Хранится только: Telegram ID, имя в Telegram, @username и время записи.
"""
import asyncio
import json
import logging
import os
import sqlite3
from datetime import date, datetime, time as dtime, timedelta, timezone
from html import escape
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Moscow"))
REMIND = [int(x) for x in os.getenv("REMIND_MINUTES", "1440,60").split(",") if x.strip()]
MIN_LEAD = int(os.getenv("MIN_LEAD_MINUTES", "120"))
HORIZON = int(os.getenv("HORIZON_DAYS", "14"))
MAX_ACTIVE = int(os.getenv("MAX_ACTIVE_PER_CLIENT", "2"))
DB_PATH = os.getenv("DB_PATH", "bot.db")
_railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "")
WEBAPP_URL = (os.getenv("WEBAPP_URL") or _railway_domain or "").strip().rstrip("/")
if WEBAPP_URL and not WEBAPP_URL.startswith(("http://", "https://")):
    WEBAPP_URL = "https://" + WEBAPP_URL  # Telegram принимает только https

WD = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
DEFAULT_SCHEDULE = {"days": [0, 1, 2, 3, 4], "start": "10:00", "end": "18:00", "step": 60}

# ───────────────────────── база данных ─────────────────────────

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript(
    """
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS days_off (day TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS bookings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id INTEGER NOT NULL,
        client_name TEXT NOT NULL,
        username TEXT,
        start_utc TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        created_utc TEXT NOT NULL
    );
    -- на одно время не может быть двух активных записей
    CREATE UNIQUE INDEX IF NOT EXISTS uniq_active_slot
        ON bookings(start_utc) WHERE status = 'active';
    CREATE TABLE IF NOT EXISTS reminders_sent (
        booking_id INTEGER NOT NULL,
        minutes INTEGER NOT NULL,
        PRIMARY KEY (booking_id, minutes)
    );
    """
)


def get_schedule() -> dict:
    row = db.execute("SELECT value FROM settings WHERE key='schedule'").fetchone()
    return json.loads(row["value"]) if row else dict(DEFAULT_SCHEDULE)


def set_schedule(sch: dict) -> None:
    db.execute(
        "INSERT INTO settings(key, value) VALUES('schedule', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (json.dumps(sch),),
    )
    db.commit()


# ───────────────────────── время ─────────────────────────


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_utc_str(local_dt: datetime) -> str:
    return local_dt.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="minutes")


def from_utc_str(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).astimezone(TZ)


def fmt_dt(dt: datetime) -> str:
    return f"{WD[dt.weekday()]} {dt:%d.%m} в {dt:%H:%M}"


def humanize(minutes: int) -> str:
    if minutes >= 1440 and minutes % 1440 == 0:
        return "завтра" if minutes == 1440 else f"через {minutes // 1440} дн."
    if minutes >= 60 and minutes % 60 == 0:
        return "через час" if minutes == 60 else f"через {minutes // 60} ч"
    return f"через {minutes} мин"


# ───────────────────────── слоты ─────────────────────────


def free_slots(day: date) -> list[datetime]:
    sch = get_schedule()
    if day.weekday() not in sch["days"]:
        return []
    if db.execute("SELECT 1 FROM days_off WHERE day=?", (day.isoformat(),)).fetchone():
        return []
    sh, sm = map(int, sch["start"].split(":"))
    eh, em = map(int, sch["end"].split(":"))
    cur = datetime.combine(day, dtime(sh, sm), tzinfo=TZ)
    end = datetime.combine(day, dtime(eh, em), tzinfo=TZ)
    step = timedelta(minutes=sch["step"])
    earliest = datetime.now(TZ) + timedelta(minutes=MIN_LEAD)
    busy = [datetime.fromisoformat(r[0]) for r in db.execute("SELECT start_utc FROM bookings WHERE status='active'")]
    out = []
    while cur + step <= end:
        cur_utc = datetime.fromisoformat(to_utc_str(cur))
        if cur >= earliest and not any(abs(b - cur_utc) < step for b in busy):
            out.append(cur)
        cur += step
    return out


def has_conflict(local_dt: datetime) -> bool:
    """Есть ли активная запись, пересекающаяся по времени (один слот = текущий шаг расписания)."""
    step = timedelta(minutes=get_schedule()["step"])
    t = datetime.fromisoformat(to_utc_str(local_dt))
    return any(
        abs(datetime.fromisoformat(r[0]) - t) < step
        for r in db.execute("SELECT start_utc FROM bookings WHERE status='active'")
    )


def create_manual_booking(name: str, contact: str, local_dt: datetime):
    """Запись, которую психолог внёс вручную. client_id=0: у такого клиента нет Telegram,
    поэтому уведомления получает только психолог. Возвращает id или None, если время занято."""
    try:
        cur = db.execute(
            "INSERT INTO bookings(client_id, client_name, username, start_utc, created_utc) "
            "VALUES(0,?,?,?,?)",
            (name, contact or None, to_utc_str(local_dt), utc_now().isoformat(timespec="seconds")),
        )
        db.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def active_count(client_id: int) -> int:
    return db.execute(
        "SELECT COUNT(*) FROM bookings WHERE client_id=? AND status='active' AND start_utc>?",
        (client_id, utc_now().isoformat(timespec="minutes")),
    ).fetchone()[0]


def create_booking(user, local_dt: datetime):
    """Возвращает id записи или None, если слот уже занят."""
    try:
        cur = db.execute(
            "INSERT INTO bookings(client_id, client_name, username, start_utc, created_utc) "
            "VALUES(?,?,?,?,?)",
            (
                user.id,
                user.full_name,
                user.username,
                to_utc_str(local_dt),
                utc_now().isoformat(timespec="seconds"),
            ),
        )
        db.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def client_link(b) -> str:
    name = escape(b["client_name"])
    if b["client_id"] == 0:  # внесён вручную, Telegram-профиля нет
        return f"{name} ({escape(b['username'])})" if b["username"] else name
    link = f'<a href="tg://user?id={b["client_id"]}">{name}</a>'
    return link + (f" (@{b['username']})" if b["username"] else "")


async def notify_admin_new(bot, bid: int) -> None:
    b = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    when = fmt_dt(from_utc_str(b["start_utc"]))
    await bot.send_message(ADMIN_ID, f"🆕 Новая запись: <b>{when}</b>\n{client_link(b)}")


async def notify_admin_manual(bot, bid: int) -> None:
    b = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    when = fmt_dt(from_utc_str(b["start_utc"]))
    await bot.send_message(ADMIN_ID, f"📝 Вы добавили запись: <b>{when}</b>\n{client_link(b)}")


async def cancel_booking(bot, bid: int, actor_id: int):
    """Отменяет запись от имени клиента или администратора и уведомляет вторую сторону.
    Возвращает текст со временем записи или None, если отменять нечего / нет прав."""
    b = db.execute("SELECT * FROM bookings WHERE id=? AND status='active'", (bid,)).fetchone()
    if not b or actor_id not in (b["client_id"], ADMIN_ID):
        return None
    db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (bid,))
    db.commit()
    when = fmt_dt(from_utc_str(b["start_utc"]))
    try:
        if actor_id == b["client_id"]:
            await bot.send_message(ADMIN_ID, f"❌ Клиент отменил запись на {when}:\n{client_link(b)}")
        elif b["client_id"] != 0:
            await bot.send_message(
                b["client_id"],
                f"Ваша запись на {when} отменена. Можно выбрать другое время.",
                reply_markup=main_menu(),
            )
    except Exception:
        logging.warning("Не удалось отправить уведомление об отмене записи %s", bid)
    return when


# ───────────────────────── клавиатуры ─────────────────────────


def main_menu():
    kb = InlineKeyboardBuilder()
    if WEBAPP_URL:
        kb.button(text="📅 Открыть календарь", web_app=WebAppInfo(url=WEBAPP_URL))
        kb.button(text="💬 Записаться в чате", callback_data="book")
    else:
        kb.button(text="📅 Записаться", callback_data="book")
    kb.button(text="🗓 Мои записи", callback_data="my")
    kb.adjust(1)
    return kb.as_markup()


def back_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="← В меню", callback_data="menu")
    return kb.as_markup()


# ───────────────────────── клиентская часть ─────────────────────────

router = Router()

WELCOME = (
    "Здравствуйте! Здесь можно записаться на сессию и получить напоминание.\n\n"
    "<i>Бот хранит только ваше имя в Telegram и время записи.</i>"
)


@router.message(CommandStart())
async def start(m: Message):
    text = WELCOME
    if m.from_user.id == ADMIN_ID:
        text += "\n\nВы — администратор. Команды: /admin"
    await m.answer(text, reply_markup=main_menu())


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Ваш Telegram ID: <code>{m.from_user.id}</code>")


@router.callback_query(F.data == "menu")
async def menu(cb: CallbackQuery):
    await cb.message.edit_text(WELCOME, reply_markup=main_menu())
    await cb.answer()


@router.callback_query(F.data == "book")
async def choose_day(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID and active_count(cb.from_user.id) >= MAX_ACTIVE:
        await cb.answer(
            f"У вас уже {MAX_ACTIVE} активных записи. Отмените одну, чтобы выбрать другую.",
            show_alert=True,
        )
        return
    today = datetime.now(TZ).date()
    kb = InlineKeyboardBuilder()
    found = 0
    for i in range(HORIZON + 1):
        d = today + timedelta(days=i)
        if free_slots(d):
            kb.button(text=f"{WD[d.weekday()]} {d:%d.%m}", callback_data=f"day:{d.isoformat()}")
            found += 1
    kb.adjust(3)
    kb.row(*back_menu().inline_keyboard[0])
    text = "Выберите день:" if found else "Свободных окон пока нет. Загляните позже."
    await cb.message.edit_text(text, reply_markup=kb.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("day:"))
async def choose_time(cb: CallbackQuery):
    d = date.fromisoformat(cb.data[4:])
    slots = free_slots(d)
    kb = InlineKeyboardBuilder()
    for s in slots:
        kb.button(text=f"{s:%H:%M}", callback_data=f"slot:{s:%Y-%m-%dT%H:%M}")
    kb.adjust(4)
    kb.row(InlineKeyboardButton(text="← Другой день", callback_data="book"))
    text = f"{WD[d.weekday()]} {d:%d.%m}. Выберите время:" if slots else "На этот день окон не осталось."
    await cb.message.edit_text(text, reply_markup=kb.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("slot:"))
async def book(cb: CallbackQuery, bot: Bot):
    local_dt = datetime.fromisoformat(cb.data[5:]).replace(tzinfo=TZ)
    if cb.from_user.id != ADMIN_ID and active_count(cb.from_user.id) >= MAX_ACTIVE:
        await cb.answer("Лимит активных записей исчерпан.", show_alert=True)
        return
    if local_dt not in free_slots(local_dt.date()):
        await cb.answer("Это время только что заняли. Выберите другое.", show_alert=True)
        await choose_day(cb)
        return
    bid = create_booking(cb.from_user, local_dt)
    if bid is None:
        await cb.answer("Это время только что заняли. Выберите другое.", show_alert=True)
        await choose_day(cb)
        return
    kb = InlineKeyboardBuilder()
    kb.button(text="🗓 Мои записи", callback_data="my")
    await cb.message.edit_text(
        f"✅ Вы записаны: <b>{fmt_dt(local_dt)}</b>.\nНапомню заранее.",
        reply_markup=kb.as_markup(),
    )
    await cb.answer()
    await notify_admin_new(bot, bid)


@router.callback_query(F.data == "my")
async def my_bookings(cb: CallbackQuery):
    rows = db.execute(
        "SELECT * FROM bookings WHERE client_id=? AND status='active' AND start_utc>? ORDER BY start_utc",
        (cb.from_user.id, utc_now().isoformat(timespec="minutes")),
    ).fetchall()
    kb = InlineKeyboardBuilder()
    if not rows:
        text = "Активных записей нет."
    else:
        text = "Ваши записи:\n" + "\n".join(f"• {fmt_dt(from_utc_str(r['start_utc']))}" for r in rows)
        for r in rows:
            kb.button(
                text=f"❌ Отменить {fmt_dt(from_utc_str(r['start_utc']))}",
                callback_data=f"cancel:{r['id']}",
            )
    kb.button(text="← В меню", callback_data="menu")
    kb.adjust(1)
    await cb.message.edit_text(text, reply_markup=kb.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("cancel:"))
async def cancel(cb: CallbackQuery, bot: Bot):
    when = await cancel_booking(bot, int(cb.data[7:]), cb.from_user.id)
    if when is None:
        await cb.answer("Запись уже отменена или не найдена.", show_alert=True)
        return
    await cb.answer("Запись отменена")
    try:
        await cb.message.edit_text(f"Запись на {when} отменена.", reply_markup=back_menu())
    except Exception:
        pass


# ───────────────────────── команды психолога ─────────────────────────

admin = Router()
admin.message.filter(F.from_user.id == ADMIN_ID)

ADMIN_HELP = (
    "<b>Команды администратора</b>\n"
    "/today — записи на сегодня\n"
    "/upcoming — ближайшие записи (с кнопками отмены)\n"
    "/schedule — текущее расписание\n"
    "/setschedule 1-5 10:00 18:00 60 — дни недели (1=Пн), начало, конец, шаг в минутах\n"
    "/dayoff 2026-12-31 — закрыть день\n"
    "/dayon 2026-12-31 — снова открыть день"
)


@admin.message(Command("admin"))
async def admin_help(m: Message):
    await m.answer(ADMIN_HELP)


async def send_bookings(m: Message, start: datetime, end: datetime, empty: str):
    rows = db.execute(
        "SELECT * FROM bookings WHERE status='active' AND start_utc>=? AND start_utc<? ORDER BY start_utc",
        (to_utc_str(start), to_utc_str(end)),
    ).fetchall()
    if not rows:
        await m.answer(empty)
        return
    for r in rows:
        kb = InlineKeyboardBuilder()
        kb.button(text="❌ Отменить", callback_data=f"cancel:{r['id']}")
        await m.answer(f"<b>{fmt_dt(from_utc_str(r['start_utc']))}</b>\n{client_link(r)}", reply_markup=kb.as_markup())


@admin.message(Command("today"))
async def today(m: Message):
    d = datetime.now(TZ).date()
    start = datetime.combine(d, dtime(0, 0), tzinfo=TZ)
    await send_bookings(m, start, start + timedelta(days=1), "Сегодня записей нет.")


@admin.message(Command("upcoming"))
async def upcoming(m: Message):
    now = datetime.now(TZ)
    await send_bookings(m, now, now + timedelta(days=HORIZON + 1), "Ближайших записей нет.")


@admin.message(Command("schedule"))
async def show_schedule(m: Message):
    s = get_schedule()
    days = ", ".join(WD[d] for d in s["days"])
    off = [r[0] for r in db.execute("SELECT day FROM days_off ORDER BY day")]
    await m.answer(
        f"Дни: {days}\nВремя: {s['start']}–{s['end']}, шаг {s['step']} мин\n"
        f"Закрытые дни: {', '.join(off) if off else 'нет'}"
    )


def parse_days(text: str) -> list[int]:
    days = set()
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            days.update(range(int(a) - 1, int(b)))
        else:
            days.add(int(part) - 1)
    if not days or any(d < 0 or d > 6 for d in days):
        raise ValueError
    return sorted(days)


@admin.message(Command("setschedule"))
async def setschedule(m: Message, command: CommandObject):
    try:
        days_s, start, end, step_s = (command.args or "").split()
        days = parse_days(days_s)
        t1 = datetime.strptime(start, "%H:%M")
        t2 = datetime.strptime(end, "%H:%M")
        step = int(step_s)
        assert t2 > t1 and 15 <= step <= 240
    except Exception:
        await m.answer("Формат: /setschedule 1-5 10:00 18:00 60\n(дни: 1-5 или 1,3,5; 1 = понедельник)")
        return
    set_schedule({"days": days, "start": start, "end": end, "step": step})
    await show_schedule(m)


@admin.message(Command("dayoff"))
async def dayoff(m: Message, command: CommandObject):
    try:
        d = date.fromisoformat((command.args or "").strip())
    except ValueError:
        await m.answer("Формат: /dayoff 2026-12-31")
        return
    db.execute("INSERT OR IGNORE INTO days_off(day) VALUES(?)", (d.isoformat(),))
    db.commit()
    start = datetime.combine(d, dtime(0, 0), tzinfo=TZ)
    n = db.execute(
        "SELECT COUNT(*) FROM bookings WHERE status='active' AND start_utc>=? AND start_utc<?",
        (to_utc_str(start), to_utc_str(start + timedelta(days=1))),
    ).fetchone()[0]
    note = f"\n⚠️ На этот день уже есть записей: {n}. Они не отменены — проверьте /upcoming." if n else ""
    await m.answer(f"День {d:%d.%m.%Y} закрыт для записи.{note}")


@admin.message(Command("dayon"))
async def dayon(m: Message, command: CommandObject):
    try:
        d = date.fromisoformat((command.args or "").strip())
    except ValueError:
        await m.answer("Формат: /dayon 2026-12-31")
        return
    db.execute("DELETE FROM days_off WHERE day=?", (d.isoformat(),))
    db.commit()
    await m.answer(f"День {d:%d.%m.%Y} снова открыт.")


# ───────────────────────── напоминания ─────────────────────────


async def check_reminders(bot: Bot):
    now = utc_now()
    rows = db.execute(
        "SELECT * FROM bookings WHERE status='active' AND start_utc>?",
        (now.isoformat(timespec="minutes"),),
    ).fetchall()
    for b in rows:
        start = datetime.fromisoformat(b["start_utc"])
        created = datetime.fromisoformat(b["created_utc"])
        for m in REMIND:
            due = start - timedelta(minutes=m)
            if now < due:
                continue
            cur = db.execute(
                "INSERT OR IGNORE INTO reminders_sent(booking_id, minutes) VALUES(?,?)", (b["id"], m)
            )
            db.commit()
            if cur.rowcount == 0 or created > due or now - due > timedelta(minutes=10):
                continue  # уже отправляли / записались позже / напоминание безнадёжно устарело
            when = fmt_dt(from_utc_str(b["start_utc"]))
            kb = InlineKeyboardBuilder()
            kb.button(text="Отменить запись", callback_data=f"cancel:{b['id']}")
            if b["client_id"] != 0:
                try:
                    await bot.send_message(
                        b["client_id"],
                        f"⏰ Напоминание: {humanize(m)} у вас сессия — <b>{when}</b>.",
                        reply_markup=kb.as_markup(),
                    )
                except Exception:
                    logging.warning("Не удалось отправить напоминание клиенту %s", b["client_id"])
            try:
                await bot.send_message(ADMIN_ID, f"⏰ {humanize(m).capitalize()}: <b>{when}</b>\n{client_link(b)}")
            except Exception:
                logging.warning("Не удалось отправить напоминание администратору")


async def reminder_loop(bot: Bot):
    while True:
        try:
            await check_reminders(bot)
        except Exception:
            logging.exception("Ошибка в цикле напоминаний")
        await asyncio.sleep(30)


# ───────────────────────── запуск ─────────────────────────


async def main():
    logging.basicConfig(level=logging.INFO)
    if not TOKEN or not ADMIN_ID:
        raise SystemExit("Заполните BOT_TOKEN и ADMIN_ID в файле .env")
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(admin)
    dp.include_router(router)
    asyncio.create_task(reminder_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
