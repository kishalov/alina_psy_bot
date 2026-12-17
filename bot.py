"""Ядро записи на сессии: база, расписание, уведомления и напоминания.

Всё взаимодействие клиентов и психолога происходит в мини-аппе (webapp.py).
Бот в чате только присылает уведомления и напоминания и открывает приложение кнопкой.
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

from aiogram import Bot, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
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


def has_conflict(local_dt: datetime, exclude_id: int = 0) -> bool:
    """Есть ли активная запись, пересекающаяся по времени (один слот = текущий шаг расписания)."""
    step = timedelta(minutes=get_schedule()["step"])
    t = datetime.fromisoformat(to_utc_str(local_dt))
    return any(
        abs(datetime.fromisoformat(r[0]) - t) < step
        for r in db.execute("SELECT start_utc FROM bookings WHERE status='active' AND id!=?", (exclude_id,))
    )


def update_booking(bid: int, name: str, contact, local_dt: datetime):
    """Меняет активную запись. Возвращает (статус, старая строка): 'ok' | 'missing' | 'conflict'.
    При переносе напоминания пересчитываются заново."""
    old = db.execute("SELECT * FROM bookings WHERE id=? AND status='active'", (bid,)).fetchone()
    if not old:
        return "missing", None
    new_utc = to_utc_str(local_dt)
    moved = new_utc != old["start_utc"]
    if moved and has_conflict(local_dt, exclude_id=bid):
        return "conflict", old
    try:
        db.execute(
            "UPDATE bookings SET client_name=?, username=?, start_utc=?, created_utc=? WHERE id=?",
            (name, contact, new_utc, utc_now().isoformat(timespec="seconds") if moved else old["created_utc"], bid),
        )
        if moved:
            db.execute("DELETE FROM reminders_sent WHERE booking_id=?", (bid,))
        db.commit()
    except sqlite3.IntegrityError:
        return "conflict", old
    return "ok", old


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


def app_markup():
    """Единственная кнопка бота: открыть мини-апп. None, если адрес приложения не задан."""
    if not WEBAPP_URL:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Запустить приложение", web_app=WebAppInfo(url=WEBAPP_URL))]]
    )


async def notify_admin_new(bot, bid: int) -> None:
    b = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    when = fmt_dt(from_utc_str(b["start_utc"]))
    await bot.send_message(ADMIN_ID, f"🆕 Новая запись: <b>{when}</b>\n{client_link(b)}", reply_markup=app_markup())


async def notify_admin_manual(bot, bid: int) -> None:
    b = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    when = fmt_dt(from_utc_str(b["start_utc"]))
    await bot.send_message(ADMIN_ID, f"📝 Вы добавили запись: <b>{when}</b>\n{client_link(b)}", reply_markup=app_markup())


async def notify_booking_changed(bot, old, bid: int) -> None:
    """Психологу: что изменилось. Клиенту из Telegram: только если запись перенесли."""
    b = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    old_when = fmt_dt(from_utc_str(old["start_utc"]))
    new_when = fmt_dt(from_utc_str(b["start_utc"]))
    moved = old["start_utc"] != b["start_utc"]
    text = f"✏️ Запись изменена: <b>{new_when}</b>" + (f" (было {old_when})" if moved else "") + f"\n{client_link(b)}"
    try:
        await bot.send_message(ADMIN_ID, text, reply_markup=app_markup())
    except Exception:
        logging.warning("Не удалось уведомить администратора об изменении записи %s", bid)
    if moved and b["client_id"] != 0:
        try:
            await bot.send_message(
                b["client_id"],
                f"Ваша запись перенесена: было {old_when}, теперь <b>{new_when}</b>.",
                reply_markup=app_markup(),
            )
        except Exception:
            logging.warning("Не удалось уведомить клиента %s о переносе", b["client_id"])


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
            await bot.send_message(ADMIN_ID, f"❌ Клиент отменил запись на {when}:\n{client_link(b)}", reply_markup=app_markup())
        elif b["client_id"] != 0:
            await bot.send_message(
                b["client_id"],
                f"Ваша запись на {when} отменена. Выбрать другое время можно в приложении.",
                reply_markup=app_markup(),
            )
    except Exception:
        logging.warning("Не удалось отправить уведомление об отмене записи %s", bid)
    return when


# ───────────────────────── чат: только кнопка приложения ─────────────────────────

router = Router()

WELCOME = (
    "Здравствуйте! Записаться на сессию, посмотреть или отменить запись можно в приложении.\n\n"
    "<i>Приложение хранит только ваше имя в Telegram и время записи.</i>"
)


@router.message(CommandStart())
async def start(m: Message):
    markup = app_markup()
    if markup is None:
        await m.answer("Приложение пока недоступно. Попробуйте позже.")
        return
    await m.answer(WELCOME, reply_markup=markup)


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Ваш Telegram ID: <code>{m.from_user.id}</code>")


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
            if b["client_id"] != 0:
                try:
                    await bot.send_message(
                        b["client_id"],
                        f"⏰ Напоминание: {humanize(m)} у вас сессия — <b>{when}</b>.",
                        reply_markup=app_markup(),
                    )
                except Exception:
                    logging.warning("Не удалось отправить напоминание клиенту %s", b["client_id"])
            try:
                await bot.send_message(
                    ADMIN_ID, f"⏰ {humanize(m).capitalize()}: <b>{when}</b>\n{client_link(b)}", reply_markup=app_markup()
                )
            except Exception:
                logging.warning("Не удалось отправить напоминание администратору")


async def reminder_loop(bot: Bot):
    while True:
        try:
            await check_reminders(bot)
        except Exception:
            logging.exception("Ошибка в цикле напоминаний")
        await asyncio.sleep(30)
