"""Ядро записи на сессии: база, расписание, уведомления и напоминания.

Всё взаимодействие клиентов и психолога происходит в мини-аппе (webapp.py).
Бот в чате только присылает уведомления и напоминания и открывает приложение кнопкой.
Хранится только: Telegram ID, имя в Telegram, @username и время записи.
"""
import asyncio
import json
import secrets
import logging
import os
import sqlite3
from datetime import date, datetime, time as dtime, timedelta, timezone
from html import escape
from zoneinfo import ZoneInfo

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from dotenv import load_dotenv

load_dotenv()

import robokassa as gateway  # noqa: E402  (читает ключи из окружения, поэтому после load_dotenv)

TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Moscow"))
REMIND = [int(x) for x in os.getenv("REMIND_MINUTES", "1440,60").split(",") if x.strip()]
MIN_LEAD = int(os.getenv("MIN_LEAD_MINUTES", "120"))
HORIZON = int(os.getenv("HORIZON_DAYS", "14"))
MAX_ACTIVE = int(os.getenv("MAX_ACTIVE_PER_CLIENT", "2"))
DB_PATH = os.getenv("DB_PATH", "bot.db")
# Если к сервису подключён том Railway (Volume), база всегда лежит на нём: иначе она стирается при каждом деплое.
_vol = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
if _vol and DB_PATH != ":memory:" and not os.path.isabs(DB_PATH):
    DB_PATH = os.path.join(_vol, os.path.basename(DB_PATH))
DB_PERSISTENT = DB_PATH == ":memory:" or os.path.isabs(DB_PATH)
_railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "")
WEBAPP_URL = (os.getenv("WEBAPP_URL") or _railway_domain or "").strip().rstrip("/")
if WEBAPP_URL and not WEBAPP_URL.startswith(("http://", "https://")):
    WEBAPP_URL = "https://" + WEBAPP_URL  # Telegram принимает только https

# Чеки: если подключены «Робочеки СМЗ» (чек формируется автоматически), напоминания про «Мой налог» не нужны.
RECEIPTS_AUTO = os.getenv("RECEIPTS_AUTO", "").strip().lower() in ("1", "true", "yes")


def receipt_note(amount) -> str:
    return "" if RECEIPTS_AUTO else f"\nСформируйте чек в «Мой налог» на {amount} ₽."


# Оплата. Включается, только если заданы данные Робокассы и цена сессии.
PRICE = int(os.getenv("SESSION_PRICE_RUB", "0") or 0)  # базовая цена; значение из кабинета (таблица settings) главнее
WEBAPP_V2_URL = os.getenv("WEBAPP_V2_URL", "").strip().rstrip("/")  # адрес нового интерфейса (Vercel)
# Основное приложение для клиентов: новый интерфейс, если задан WEBAPP_V2_URL, иначе прежний. Данные и API общие.
APP_URL = WEBAPP_V2_URL or WEBAPP_URL
PREPAID_SESSIONS = int(os.getenv("PREPAID_SESSIONS", "3"))  # первые N сессий нового клиента оплачиваются заранее
PREPAY_ALL = os.getenv("PREPAY_ALL", "1").strip().lower() not in ("0", "false", "no", "")  # предоплата за каждую сессию (переключается в кабинете)
HOLD_MINUTES = int(os.getenv("PAYMENT_HOLD_MINUTES", "15"))  # сколько держим слот, пока клиент платит
REFUND_HOURS = int(os.getenv("REFUND_HOURS", "24"))  # отмена не позже чем за N часов: автоматический возврат
OFFER_URL = os.getenv("OFFER_URL", "").strip()
PRIVACY_URL = os.getenv("PRIVACY_URL", "").strip()

WD = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
DEFAULT_SCHEDULE = {"days": [0, 1, 2, 3, 4], "start": "10:00", "end": "18:00", "step": 60}

# ───────────────────────── база данных ─────────────────────────

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript(
    """
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS days_off (day TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS client_prices (key TEXT PRIMARY KEY, price INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS client_names (key TEXT PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS prepay_exempt (key TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS price_links (
        code TEXT PRIMARY KEY, label TEXT NOT NULL, price INTEGER NOT NULL, created_utc TEXT NOT NULL,
        claimed_by INTEGER, claimed_name TEXT, claimed_username TEXT, claimed_utc TEXT
    );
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


def _migrate() -> None:
    """Добавляет колонки оплаты в уже существующую базу (на томе Railway)."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(bookings)")}
    for name, ddl in [
        ("pay_status", "TEXT"),  # NULL: оплата не отслеживается | pending (слот держится, идёт предоплата) | unpaid (запись подтверждена, оплата позже) | paying (оплата позже начата) | paid | refunded
        ("payment_id", "TEXT"),
        ("pay_url", "TEXT"),
        ("amount", "INTEGER"),
        ("hold_until", "TEXT"),
        ("receipt_done", "INTEGER NOT NULL DEFAULT 0"),
        ("consent_utc", "TEXT"),
        ("pay_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ]:
        if name not in cols:
            db.execute(f"ALTER TABLE bookings ADD COLUMN {name} {ddl}")
    db.execute("CREATE INDEX IF NOT EXISTS idx_bookings_payment ON bookings(payment_id)")
    db.commit()


_migrate()


def _load_base_price() -> None:
    """Базовая цена, заданная в кабинете, главнее переменной SESSION_PRICE_RUB."""
    global PRICE
    row = db.execute("SELECT value FROM settings WHERE key='base_price'").fetchone()
    if row is not None:
        PRICE = int(row["value"])


def set_base_price(n: int) -> None:
    global PRICE
    db.execute(
        "INSERT INTO settings(key, value) VALUES('base_price', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(int(n)),),
    )
    db.commit()
    PRICE = int(n)


_load_base_price()


def _load_prepay_all() -> None:
    """Режим предоплаты, выбранный в кабинете, главнее переменной PREPAY_ALL."""
    global PREPAY_ALL
    row = db.execute("SELECT value FROM settings WHERE key='prepay_all'").fetchone()
    if row is not None:
        PREPAY_ALL = row["value"] == "1"


def set_prepay_all(on: bool) -> None:
    global PREPAY_ALL
    db.execute(
        "INSERT INTO settings(key, value) VALUES('prepay_all', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        ("1" if on else "0",),
    )
    db.commit()
    PREPAY_ALL = bool(on)


_load_prepay_all()


def _exempt_keys(client_id: int, username) -> list[str]:
    keys = []
    if client_id:
        keys.append(f"id:{client_id}")
    if username and client_id:
        keys.append("@" + str(username).lower())
    return keys


def is_prepay_exempt(client_id: int, username=None) -> bool:
    """Клиент, которому психолог разрешил записываться без предоплаты (оплата потом кнопкой «Оплатить»)."""
    keys = _exempt_keys(client_id, username)
    if not keys:
        return False
    marks = ",".join("?" * len(keys))
    return db.execute(f"SELECT 1 FROM prepay_exempt WHERE key IN ({marks})", keys).fetchone() is not None


def set_prepay_exempt(key: str, on: bool) -> None:
    if on:
        db.execute("INSERT OR IGNORE INTO prepay_exempt(key) VALUES(?)", (key,))
    else:
        db.execute("DELETE FROM prepay_exempt WHERE key=?", (key,))
    db.commit()


def payments_enabled() -> bool:
    return gateway.configured() and PRICE > 0 and bool(WEBAPP_URL)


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


def create_manual_booking(name: str, contact: str, local_dt: datetime, amount: int | None = None):
    """Запись, которую психолог внёс вручную. client_id=0: у такого клиента нет Telegram,
    поэтому уведомления получает только психолог. Возвращает id или None, если время занято."""
    try:
        cur = db.execute(
            "INSERT INTO bookings(client_id, client_name, username, start_utc, created_utc, amount) "
            "VALUES(0,?,?,?,?,?)",
            (name, contact or None, to_utc_str(local_dt), utc_now().isoformat(timespec="seconds"), amount),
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


def create_booking(user, local_dt: datetime, pending: bool = False, consent: bool = False):
    """Возвращает id записи или None, если слот уже занят.
    pending=True: слот удерживается HOLD_MINUTES, пока клиент платит."""
    now = utc_now()
    try:
        cur = db.execute(
            "INSERT INTO bookings(client_id, client_name, username, start_utc, created_utc, "
            "pay_status, amount, hold_until, consent_utc) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                user.id,
                user.full_name,
                user.username,
                to_utc_str(local_dt),
                now.isoformat(timespec="seconds"),
                "pending" if pending else ("unpaid" if (payments_enabled() and user.id != ADMIN_ID) else None),
                price_for(user.id, user.username) if pending else None,
                (now + timedelta(minutes=HOLD_MINUTES)).isoformat(timespec="seconds") if pending else None,
                now.isoformat(timespec="seconds") if (pending and consent) else None,
            ),
        )
        db.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def prepaid_needed(client_id: int, username=None) -> bool:
    """Нужна ли клиенту предоплата. В режиме «за все сессии» нужна всегда, кроме клиентов без предоплаты.
    Иначе: пока у него меньше PREPAID_SESSIONS оплаченных, ожидающих оплаты
    или уже проведённых сессий. Поздняя отмена без возврата считается использованной сессией."""
    if not payments_enabled() or client_id in (0, ADMIN_ID) or price_for(client_id, username) <= 0:
        return False
    if is_prepay_exempt(client_id, username):
        return False
    if PREPAY_ALL:
        return True
    n = db.execute(
        "SELECT COUNT(*) FROM bookings WHERE client_id=? AND ("
        " pay_status='paid'"
        " OR (pay_status='pending' AND status='active')"
        " OR (COALESCE(pay_status,'unpaid') IN ('unpaid','paying') AND status='active' AND start_utc<=?))",
        (client_id, utc_now().isoformat(timespec="minutes")),
    ).fetchone()[0]
    return n < PREPAID_SESSIONS


def set_amount(bid: int, amount: int | None) -> bool:
    """Стоимость конкретной записи (None: цена по умолчанию, 0: бесплатно). Менять можно, пока оплата не начата.
    Запись клиента, у которой оплата раньше не отслеживалась, становится доступной для оплаты."""
    b = _booking(bid)
    if not b or b["pay_status"] not in (None, "unpaid"):
        return False
    status = b["pay_status"]
    if status is None and b["client_id"] != 0 and amount and payments_enabled():
        status = "unpaid"
    db.execute("UPDATE bookings SET amount=?, pay_status=? WHERE id=?", (amount, status, bid))
    db.commit()
    return True


def price_key(raw: str):
    """«@anna», «anna» или числовой Telegram ID → ключ в таблице особых цен. None, если формат неверный."""
    raw = raw.strip().lstrip("@")
    if raw.isdigit():
        return f"id:{int(raw)}"
    if 3 <= len(raw) <= 32 and all(ch.isalnum() and ch.isascii() or ch == "_" for ch in raw):
        return "@" + raw.lower()
    return None


def client_price(client_id: int, username) -> int | None:
    """Особая цена клиента, заданная психологом, или None (действует базовая)."""
    keys = []
    if client_id:
        keys.append(f"id:{client_id}")
    if username and client_id:
        keys.append("@" + str(username).lower())
    if not keys:
        return None
    marks = ",".join("?" * len(keys))
    row = db.execute(
        f"SELECT price FROM client_prices WHERE key IN ({marks}) ORDER BY key LIKE 'id:%' DESC LIMIT 1", keys
    ).fetchone()
    return row[0] if row else None


def create_price_link(label: str, price: int) -> str:
    """Персональная ссылка с зашитой ценой. Код случайный, ссылка одноразовая (первый открывший её клиент)."""
    code = "p" + secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")
    db.execute(
        "INSERT INTO price_links(code, label, price, created_utc) VALUES(?,?,?,?)",
        (code, label, price, utc_now().isoformat(timespec="seconds")),
    )
    db.commit()
    return code


def claim_price_link(code: str, user) -> tuple[str, sqlite3.Row | None]:
    """Привязывает цену из ссылки к Telegram-аккаунту клиента.
    Возвращает ('ok', ссылка) | ('again', ссылка) если тот же клиент открыл повторно | ('used', None) | ('missing', None)."""
    cur = db.execute(
        "UPDATE price_links SET claimed_by=?, claimed_name=?, claimed_username=?, claimed_utc=? WHERE code=? AND claimed_by IS NULL",
        (user.id, user.full_name, user.username, utc_now().isoformat(timespec="seconds"), code),
    )
    row = db.execute("SELECT * FROM price_links WHERE code=?", (code,)).fetchone()
    if not row:
        return "missing", None
    if cur.rowcount == 0 and row["claimed_by"] != user.id:
        return "used", None
    db.execute(
        "INSERT INTO client_prices(key, price) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET price=excluded.price",
        (f"id:{user.id}", row["price"]),
    )
    db.commit()
    return ("ok" if cur.rowcount == 1 else "again"), row


def price_for(client_id: int, username=None) -> int:
    p = client_price(client_id, username)
    return PRICE if p is None else p


def booking_amount(b) -> int:
    """Стоимость конкретной записи: заданная вручную или цена по умолчанию (SESSION_PRICE_RUB)."""
    return b["amount"] if b["amount"] is not None else price_for(b["client_id"], b["username"])


def payable(b) -> bool:
    """Можно ли клиенту оплатить запись сейчас кнопкой «Оплатить» (оплата после сессии)."""
    return (
        payments_enabled()
        and b["status"] == "active"
        and b["client_id"] != 0
        and b["pay_status"] in ("unpaid", "paying")
        and booking_amount(b) > 0
    )


def client_link(b) -> str:
    name = escape(b["client_name"])
    if b["client_id"] == 0:  # внесён вручную, Telegram-профиля нет
        return f"{name} ({escape(b['username'])})" if b["username"] else name
    link = f'<a href="tg://user?id={b["client_id"]}">{name}</a>'
    return link + (f" (@{b['username']})" if b["username"] else "")


def app_markup():
    """Единственная кнопка бота: открыть мини-апп. None, если адрес приложения не задан."""
    if not APP_URL:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Запустить приложение", web_app=WebAppInfo(url=APP_URL))]]
    )


async def notify_admin_new(bot, bid: int) -> None:
    b = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    when = fmt_dt(from_utc_str(b["start_utc"]))
    await bot.send_message(ADMIN_ID, f"🆕 Новая запись: <b>{when}</b>\n{client_link(b)}", reply_markup=app_markup())


async def notify_client_booked(bot, bid: int) -> None:
    """Клиенту в чат бота: запись подтверждена (для записей без предоплаты; после оплаты уходит своё сообщение)."""
    b = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    if not b or b["client_id"] in (0, ADMIN_ID):
        return
    when = fmt_dt(from_utc_str(b["start_utc"]))
    text = f"✅ Вы записаны на сессию: <b>{when}</b>."
    if b["pay_status"] == "unpaid" and payable(b):
        text += f"\nОплатить её можно в приложении, в разделе «Мои записи»: {booking_amount(b)} ₽."
    if REMIND:
        text += "\nПеред сессией я пришлю напоминание. Перенести или отменить запись можно в приложении."
    try:
        await bot.send_message(b["client_id"], text, reply_markup=app_markup())
    except Exception:
        logging.warning("Не удалось отправить клиенту %s подтверждение записи (бот не запускали?)", b["client_id"])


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


# ───────────────────────── оплата ─────────────────────────


def _booking(bid: int):
    return db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()


async def start_payment(bid: int) -> str:
    """Готовит платёж в Робокассе для записи в ожидании оплаты, возвращает ссылку на оплату.
    Если платёж создать не удалось, слот освобождается."""
    b = _booking(bid)
    when = fmt_dt(from_utc_str(b["start_utc"]))
    try:
        p = await gateway.create_payment(b["amount"], f"Сессия {when}", f"{WEBAPP_URL}/pay/return", bid)
    except Exception:
        logging.exception("Не удалось создать платёж для записи %s", bid)
        db.execute("UPDATE bookings SET status='cancelled', pay_status=NULL WHERE id=?", (bid,))
        db.commit()
        raise
    db.execute("UPDATE bookings SET payment_id=?, pay_url=? WHERE id=?", (p["id"], p["confirmation_url"], bid))
    db.commit()
    return p["confirmation_url"]


async def start_later_payment(bid: int) -> str | None:
    """Платёж за подтверждённую запись (оплата после сессии). Возвращает ссылку на оплату
    или None, если запись уже оплачена. Запись при ошибке не отменяется."""
    b = _booking(bid)
    if not b or not payable(b):
        raise ValueError("not payable")
    if b["pay_status"] == "paying" and b["payment_id"]:
        p = await gateway.get_payment(b["payment_id"])
        if p["status"] == "succeeded":
            return None  # оплата прошла, статус обновит sync_payment
        if p["status"] == "pending" and b["pay_url"]:
            return b["pay_url"]
    amount = booking_amount(b)
    attempt = b["pay_attempts"] + 1
    when = fmt_dt(from_utc_str(b["start_utc"]))
    p = await gateway.create_payment(amount, f"Сессия {when}", f"{WEBAPP_URL}/pay/return", bid, attempt=attempt)
    until = (utc_now() + timedelta(hours=3)).isoformat(timespec="seconds")  # сколько опрашиваем статус платежа
    db.execute(
        "UPDATE bookings SET pay_status='paying', payment_id=?, pay_url=?, amount=?, hold_until=?, pay_attempts=? WHERE id=?",
        (p["id"], p["confirmation_url"], amount, until, attempt, bid),
    )
    db.commit()
    return p["confirmation_url"]


async def _later_paid(bot, bid: int) -> None:
    """Платёж за запись (оплата после) получен. Если запись успели отменить, деньги возвращаются."""
    b = _booking(bid)
    when = fmt_dt(from_utc_str(b["start_utc"]))
    amount = b["amount"]
    db.execute("UPDATE bookings SET pay_status='paid', hold_until=NULL, receipt_done=? WHERE id=?", (int(RECEIPTS_AUTO), bid))
    db.commit()
    if b["status"] == "active":
        await _send(bot, ADMIN_ID, f"💳 Оплачено {amount} ₽ за сессию <b>{when}</b>\n{client_link(b)}{receipt_note(amount)}")
        await _send(bot, b["client_id"], f"✅ Оплата получена: сессия {when}, {amount} ₽. Спасибо!")
        return
    ok = await refund_booking(bid)
    await _send(bot, b["client_id"], f"Оплата за отменённую запись {when} пришла, " + ("деньги возвращены на карту." if ok else "психолог вернёт деньги и свяжется с вами."))
    await _send(bot, ADMIN_ID, f"⚠️ Оплата {amount} ₽ пришла за отменённую запись {when}.\n{client_link(b)}\n" + ("Деньги возвращены автоматически. Аннулируйте чек, если успели его выдать." if ok else "Автовозврат не удался: верните оплату в личном кабинете Робокассы."))


LAST_REFUND_ERROR = ""  # причина последнего неудачного автовозврата: попадает в сообщение психологу


async def refund_booking(bid: int) -> bool:
    """Полный возврат предоплаты. True, если Робокасса приняла возврат."""
    b = _booking(bid)
    if not b or not b["payment_id"] or b["pay_status"] != "paid":
        return False
    global LAST_REFUND_ERROR
    LAST_REFUND_ERROR = ""
    try:
        r = await gateway.refund(b["payment_id"], b["amount"], bid)
    except Exception as e:
        logging.exception("Не удалось вернуть оплату по записи %s", bid)
        LAST_REFUND_ERROR = str(e)[:200]
        return False
    if r["status"] in ("succeeded", "pending"):
        db.execute("UPDATE bookings SET pay_status='refunded' WHERE id=?", (bid,))
        db.commit()
        return True
    return False


async def _send(bot, chat_id: int, text: str) -> None:
    try:
        await bot.send_message(chat_id, text, reply_markup=app_markup())
    except Exception:
        logging.warning("Не удалось отправить сообщение %s", chat_id)


async def mark_paid(bot, bid: int) -> None:
    """Оплата получена. Идемпотентна: webhook и опрос могут сработать оба."""
    b = _booking(bid)
    if not b or b["pay_status"] != "pending":
        return
    when = fmt_dt(from_utc_str(b["start_utc"]))
    amount = b["amount"]
    if b["status"] == "active":
        db.execute("UPDATE bookings SET pay_status='paid', receipt_done=? WHERE id=?", (int(RECEIPTS_AUTO), bid))
        db.commit()
        await _send(bot, ADMIN_ID, f"💳 Оплачено {amount} ₽, новая запись: <b>{when}</b>\n{client_link(b)}{receipt_note(amount)}")
        await _send(bot, b["client_id"], f"✅ Оплата получена. Вы записаны на <b>{when}</b>.")
        return
    # Оплата пришла после того, как удержание слота истекло или запись отменили.
    local = from_utc_str(b["start_utc"])
    restored = False
    if local > datetime.now(TZ) and not has_conflict(local, exclude_id=bid):
        try:
            db.execute("UPDATE bookings SET status='active', pay_status='paid', receipt_done=? WHERE id=?", (int(RECEIPTS_AUTO), bid))
            db.commit()
            restored = True
        except sqlite3.IntegrityError:
            db.rollback()
    if restored:
        await _send(bot, ADMIN_ID, f"💳 Оплата {amount} ₽ пришла после истечения времени, запись восстановлена: <b>{when}</b>\n{client_link(b)}{receipt_note(amount)}")
        await _send(bot, b["client_id"], f"✅ Оплата получена. Вы записаны на <b>{when}</b>.")
        return
    db.execute("UPDATE bookings SET pay_status='paid' WHERE id=?", (bid,))
    db.commit()
    ok = await refund_booking(bid)
    await _send(bot, b["client_id"], f"Оплата пришла, когда время {when} уже было занято, поэтому запись не создана. " + ("Деньги возвращены на карту. Выберите другое время в приложении." if ok else "Психолог вернёт деньги и свяжется с вами."))
    await _send(bot, ADMIN_ID, f"⚠️ Оплата {amount} ₽ пришла за недоступное время {when}.\n{client_link(b)}\n" + ("Деньги возвращены автоматически. Аннулируйте чек, если успели его выдать." if ok else "Автовозврат не удался: верните оплату в личном кабинете Робокассы."))


async def sync_payment(bot, bid: int, known_status: str | None = None) -> None:
    """Сверяет запись со статусом платежа в Робокассе (запрос статуса по счёту)."""
    b = _booking(bid)
    if not b or not b["payment_id"] or b["pay_status"] not in ("pending", "paying"):
        return
    # known_status передаём, когда оплату подтвердило подписанное уведомление Робокассы (ResultURL)
    p = {"status": known_status} if known_status else await gateway.get_payment(b["payment_id"])
    if b["pay_status"] == "paying":
        if p["status"] == "succeeded":
            await _later_paid(bot, bid)
        elif p["status"] == "canceled":
            db.execute("UPDATE bookings SET pay_status='unpaid', payment_id=NULL, pay_url=NULL, hold_until=NULL WHERE id=?", (bid,))
            db.commit()
        return
    if p["status"] == "succeeded":
        await mark_paid(bot, bid)
    elif p["status"] == "canceled":
        db.execute("UPDATE bookings SET status='cancelled', pay_status=NULL WHERE id=?", (bid,))
        db.commit()


def _expire_holds() -> None:
    now = utc_now().isoformat(timespec="seconds")
    db.execute(
        "UPDATE bookings SET status='cancelled' WHERE status='active' AND pay_status='pending' AND hold_until<?",
        (now,),
    )
    db.commit()


async def settle_booking(bot, bid: int):
    """Актуализирует запись в ожидании оплаты и возвращает свежую строку."""
    try:
        await sync_payment(bot, bid)
    except Exception:
        logging.exception("Не удалось проверить платёж записи %s", bid)
    _expire_holds()
    return _booking(bid)


async def settle_expired(bot) -> None:
    """Фоновая проверка: истёкшие удержания освобождаем, но сначала сверяемся с Робокассой,
    чтобы не отменить оплаченную запись, если webhook не дошёл. Поздние оплаты ловим до 3 часов."""
    now = utc_now()
    rows = db.execute(
        "SELECT id FROM bookings WHERE payment_id IS NOT NULL AND ("
        " (pay_status='pending' AND ((status='active' AND hold_until<?) OR (status='cancelled' AND hold_until>?)))"
        " OR (pay_status='paying' AND hold_until>?))",
        (now.isoformat(timespec="seconds"), (now - timedelta(hours=3)).isoformat(timespec="seconds"), now.isoformat(timespec="seconds")),
    ).fetchall()
    for r in rows:
        try:
            await sync_payment(bot, r["id"])
        except Exception:
            logging.exception("Не удалось проверить платёж записи %s", r["id"])
    _expire_holds()


async def cancel_booking(bot, bid: int, actor_id: int):
    """Отменяет запись от имени клиента или администратора и уведомляет вторую сторону.
    Возвращает {'when', 'refund'} или None, если отменять нечего / нет прав.
    refund: None (не было оплаты) | 'done' | 'failed' | 'late' (поздняя отмена, возврат решает психолог)."""
    b = db.execute("SELECT * FROM bookings WHERE id=? AND status='active'", (bid,)).fetchone()
    if not b or actor_id not in (b["client_id"], ADMIN_ID):
        return None
    db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (bid,))
    db.commit()
    when = fmt_dt(from_utc_str(b["start_utc"]))
    by_client = actor_id == b["client_id"]
    refund = None
    if b["pay_status"] == "paid":
        hours_left = (datetime.fromisoformat(b["start_utc"]) - utc_now()).total_seconds() / 3600
        if not by_client or hours_left >= REFUND_HOURS:
            refund = "done" if await refund_booking(bid) else "failed"
        else:
            refund = "late"
    amount = b["amount"]
    try:
        if by_client and b["pay_status"] != "pending":
            text = f"❌ Клиент отменил запись на {when}:\n{client_link(b)}"
            if refund == "done":
                text += f"\nПредоплата {amount} ₽ возвращена. Аннулируйте чек в «Мой налог»."
            elif refund == "failed":
                text += f"\n⚠️ Автовозврат не удался{(' (' + LAST_REFUND_ERROR + ')') if LAST_REFUND_ERROR else ''}: верните предоплату в личном кабинете Робокассы и аннулируйте чек."
            elif refund == "late":
                text += f"\nОтмена менее чем за {REFUND_HOURS} ч: предоплата {amount} ₽ не возвращена. Если решите вернуть, сделайте это в личном кабинете Робокассы и аннулируйте чек."
            await bot.send_message(ADMIN_ID, text, reply_markup=app_markup())
        elif not by_client and b["client_id"] != 0:
            text = f"Ваша запись на {when} отменена."
            if refund == "done":
                text += " Предоплата возвращена на карту: возврат занимает от 10 минут, срок зачисления зависит от банка."
            elif refund == "failed":
                text += " С возвратом предоплаты психолог свяжется с вами."
            text += " Выбрать другое время можно в приложении."
            await bot.send_message(b["client_id"], text, reply_markup=app_markup())
    except Exception:
        logging.warning("Не удалось отправить уведомление об отмене записи %s", bid)
    return {"when": when, "refund": refund}


# ───────────────────────── чат: только кнопка приложения ─────────────────────────

router = Router()

WELCOME = (
    "Здравствуйте! Записаться на сессию, посмотреть или отменить запись можно в приложении.\n\n"
    "<i>Приложение хранит только ваше имя в Telegram и время записи.</i>"
)


@router.message(CommandStart())
async def start(m: Message, command: CommandObject):
    markup = app_markup()
    if markup is None:
        await m.answer("Приложение пока недоступно. Попробуйте позже.")
        return
    code = (command.args or "").strip()
    if code.startswith("p"):  # персональная ссылка с ценой
        state, link = claim_price_link(code, m.from_user)
        if state in ("ok", "again"):
            await m.answer(f"Здравствуйте! Стоимость сессии для вас: <b>{link['price']} ₽</b>. Записаться можно в приложении.", reply_markup=markup)
            if state == "ok":
                who = escape(m.from_user.full_name) + (f" (@{m.from_user.username})" if m.from_user.username else "")
                await _send(m.bot, ADMIN_ID, f"🔗 Ссылка «{escape(link['label'])}» активирована: {who}, ID <code>{m.from_user.id}</code>. Цена для клиента {link['price']} ₽.")
            return
        await m.answer("Эта ссылка уже использована или недействительна. Запишитесь в приложении, а если нужна особая цена, напишите психологу.", reply_markup=markup)
        return
    await m.answer(WELCOME, reply_markup=markup)


@router.message(Command("v2"))
async def open_v2(m: Message):
    """Новая версия интерфейса для проверки: кнопка только у психолога, пока задан WEBAPP_V2_URL."""
    if m.from_user.id != ADMIN_ID:
        return
    if not WEBAPP_V2_URL:
        await m.answer("Адрес новой версии не задан. Добавьте переменную WEBAPP_V2_URL в Railway.")
        return
    await m.answer(
        "Новая версия приложения (тест):",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Открыть новую версию", web_app=WebAppInfo(url=WEBAPP_V2_URL))]]
        ),
    )


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Ваш Telegram ID: <code>{m.from_user.id}</code>")


# ───────────────────────── напоминания ─────────────────────────


async def check_reminders(bot: Bot):
    now = utc_now()
    rows = db.execute(
        "SELECT * FROM bookings WHERE status='active' AND (pay_status IS NULL OR pay_status IN ('paid','unpaid','paying')) AND start_utc>?",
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
        try:
            await settle_expired(bot)
        except Exception:
            logging.exception("Ошибка при проверке оплат")
        await asyncio.sleep(30)
