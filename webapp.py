"""Веб-интерфейс (Telegram Mini App) поверх той же базы и логики, что и бот.

Каждый запрос к /api/* подписан Telegram (заголовок X-Init-Data). Подпись проверяется
по токену бота, поэтому подделать чужой user id нельзя.
"""
import base64
import collections
import hashlib
import hmac
import html as html_lib
import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlparse

from aiohttp import web

import bot as core
import pages

INDEX = Path(__file__).parent / "webapp" / "index.html"
INIT_DATA_MAX_AGE = 24 * 3600
SESSION_MAX_AGE = 30 * 24 * 3600  # вход через сайт держится 30 дней
PUBLIC_API = {"/api/public-config", "/api/site-info", "/api/login", "/api/login-password"}
REVIEW_USER_ID = -1  # тестовый покупатель для проверки сайта платёжным сервисом (вход по логину и паролю)
_review_attempts = collections.deque()  # времена попыток входа по паролю: ограничение перебора


def validate_init_data(init_data: str, token: str):
    """Возвращает dict пользователя Telegram или None, если подпись неверна."""
    if not init_data or not token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    their_hash = pairs.pop("hash", None)
    if not their_hash:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    mine = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mine, their_hash):
        return None
    try:
        if time.time() - int(pairs.get("auth_date", "0")) > INIT_DATA_MAX_AGE:
            return None
        return json.loads(pairs["user"])
    except (KeyError, ValueError):
        return None


def validate_login_widget(data: dict, token: str):
    """Проверка данных Telegram Login Widget (вход с обычного сайта).
    https://core.telegram.org/widgets/login#checking-authorization"""
    if not isinstance(data, dict) or not token:
        return None
    their_hash = str(data.get("hash", ""))
    pairs = {k: str(v) for k, v in data.items() if k != "hash" and v is not None}
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    mine = hmac.new(hashlib.sha256(token.encode()).digest(), check.encode(), hashlib.sha256).hexdigest()
    if not their_hash or not hmac.compare_digest(mine, their_hash):
        return None
    try:
        if time.time() - int(pairs.get("auth_date", "0")) > INIT_DATA_MAX_AGE:
            return None
        return {
            "id": int(pairs["id"]),
            "first_name": pairs.get("first_name", ""),
            "last_name": pairs.get("last_name", ""),
            "username": pairs.get("username") or None,
        }
    except (KeyError, ValueError):
        return None


def _session_key() -> bytes:
    return hashlib.sha256(b"web-session:" + core.TOKEN.encode()).digest()


def make_session(user: dict) -> str:
    """Подписанный токен без хранения на сервере: данные пользователя и срок действия."""
    payload = json.dumps(
        {"id": user["id"], "first_name": user.get("first_name", ""), "last_name": user.get("last_name", ""),
         "username": user.get("username"), "exp": int(time.time()) + SESSION_MAX_AGE},
        ensure_ascii=False, separators=(",", ":"),
    ).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    sig = hmac.new(_session_key(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def read_session(tok: str):
    if not tok or "." not in tok or not core.TOKEN:
        return None
    body, _, sig = tok.partition(".")
    mine = hmac.new(_session_key(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mine, sig):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return data if data["exp"] > time.time() and int(data["id"]) else None
    except (ValueError, KeyError, TypeError):
        return None


def err(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


@web.middleware
async def error_mw(request, handler):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except ValueError:
        return err("Некорректный запрос")
    except Exception:
        logging.exception("Ошибка в %s", request.path)
        return err("Что-то пошло не так. Попробуйте ещё раз.", 500)


# Адреса, с которых разрешено обращаться к API из браузера (новая версия интерфейса на Vercel).
# Задаются переменной CORS_ORIGINS через запятую: https://my-app.vercel.app, *.vercel.app. Пусто: CORS выключен.
CORS_ORIGINS = [x.strip().rstrip("/") for x in os.getenv("CORS_ORIGINS", "").split(",") if x.strip()]


def _cors_ok(origin: str) -> bool:
    if not origin or not CORS_ORIGINS:
        return False
    host = urlparse(origin).hostname or ""
    for p in CORS_ORIGINS:
        if p == origin:
            return True
        if p.startswith("*.") and origin.startswith("https://") and host.endswith(p[1:]):
            return True
    return False


@web.middleware
async def cors_mw(request, handler):
    origin = request.headers.get("Origin", "")
    if not _cors_ok(origin):
        return await handler(request)
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as ex:
            resp = ex
    resp.headers["Access-Control-Allow-Origin"] = origin
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Init-Data, X-Session"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Max-Age"] = "600"
    resp.headers["Vary"] = "Origin"
    return resp


@web.middleware
async def auth_mw(request, handler):
    if request.path.startswith("/api/") and request.path not in PUBLIC_API:
        user = validate_init_data(request.headers.get("X-Init-Data", ""), core.TOKEN) or read_session(
            request.headers.get("X-Session", "")
        )
        if user and user["id"] == REVIEW_USER_ID and not review_enabled():
            user = None  # тестовый вход выключен (убрали переменные REVIEW_LOGIN / REVIEW_PASSWORD)
        if not user:
            return err("Войдите через Telegram", 401)
        request["user"] = user
    return await handler(request)


def today_local() -> date:
    return datetime.now(core.TZ).date()


def booking_dict(r, with_url: bool = False) -> dict:
    local = core.from_utc_str(r["start_utc"])
    d = {
        "id": r["id"],
        "date": f"{local:%Y-%m-%d}",
        "time": f"{local:%H:%M}",
        "name": r["client_name"],
        "username": r["username"],
        "manual": r["client_id"] == 0,
        "pay_status": r["pay_status"],
        "amount": r["amount"],
        "past": r["start_utc"] <= core.utc_now().isoformat(timespec="minutes"),
        "pay_amount": core.booking_amount(r),
        "payable": core.payable(r),
        "receipt_done": bool(r["receipt_done"]),
        "hold_until": f"{core.from_utc_str(r['hold_until']):%H:%M}" if r["hold_until"] else None,
    }
    if with_url:
        d["pay_url"] = r["pay_url"]
    return d


def parse_amount(raw):
    """Стоимость из формы: пусто → None (цена по умолчанию), число 0..1 000 000 → int. Иначе ValueError."""
    if raw is None or str(raw).strip() == "":
        return None
    n = int(str(raw).strip().replace(" ", "").replace("\u00a0", ""))
    if n < 0 or n > 1_000_000:
        raise ValueError
    return n


def is_admin(request) -> bool:
    return request["user"]["id"] == core.ADMIN_ID


# ───────────────────────── клиент ─────────────────────────


def review_enabled() -> bool:
    return bool(os.getenv("REVIEW_LOGIN") and os.getenv("REVIEW_PASSWORD"))


async def api_public_config(request):
    return web.json_response(
        {"bot_username": request.app.get("bot_username", ""), "review_login": review_enabled()}
    )


async def api_site_info(request):
    """Публичные сведения для новой версии интерфейса: подвал (продавец, ИНН, ссылки) и описание услуги для браузера."""
    s = pages.seller()
    return web.json_response(
        {
            "seller_name": s["name"],
            "inn": s["inn"],
            "offer_url": pages.offer_url(),
            "privacy_url": pages.privacy_url(),
            "landing_html": pages.landing_html(),
        }
    )


async def api_login_password(request):
    """Вход тестового покупателя по логину и паролю (для проверки сайта платёжной системой). Включается переменными
    REVIEW_LOGIN и REVIEW_PASSWORD, после проверки их удаляют. Это обычный клиент без прав психолога."""
    if not review_enabled():
        return err("Вход по паролю не включён", 404)
    now = time.time()
    while _review_attempts and now - _review_attempts[0] > 60:
        _review_attempts.popleft()
    if len(_review_attempts) >= 10:
        return err("Слишком много попыток. Подождите минуту.", 429)
    _review_attempts.append(now)
    try:
        data = await request.json()
    except ValueError:
        return err("Некорректный запрос")
    ok_login = hmac.compare_digest(str(data.get("login", "")).encode(), os.environ["REVIEW_LOGIN"].encode())
    ok_pass = hmac.compare_digest(str(data.get("password", "")).encode(), os.environ["REVIEW_PASSWORD"].encode())
    if not (ok_login and ok_pass):
        return err("Неверный логин или пароль", 401)
    user = {"id": REVIEW_USER_ID, "first_name": "Тестовый", "last_name": "покупатель", "username": None}
    return web.json_response({"session": make_session(user)})


async def api_login(request):
    """Вход с сайта: проверяем подпись Telegram Login Widget и выдаём токен сессии."""
    try:
        data = await request.json()
    except ValueError:
        return err("Некорректный запрос")
    user = validate_login_widget(data, core.TOKEN)
    if not user:
        return err("Не удалось подтвердить вход через Telegram. Попробуйте ещё раз.", 401)
    return web.json_response({"session": make_session(user)})


async def api_me(request):
    t = today_local()
    return web.json_response(
        {
            "id": request["user"]["id"],
            "is_admin": is_admin(request),
            "tz": str(core.TZ),
            "today": t.isoformat(),
            "horizon_end": (t + timedelta(days=core.HORIZON)).isoformat(),
            "max_active": core.MAX_ACTIVE,
            "pay": {
                "enabled": core.payments_enabled(),
                "price": core.price_for(request["user"]["id"], request["user"].get("username")),
                "prepaid_sessions": core.PREPAID_SESSIONS,
                "prepay_all": core.PREPAY_ALL,
                "hold_minutes": core.HOLD_MINUTES,
                "refund_hours": core.REFUND_HOURS,
                "offer_url": pages.offer_url(),
                "privacy_url": pages.privacy_url(),
            },
        }
    )


async def api_slots(request):
    t = today_local()
    days = {}
    for i in range(core.HORIZON + 1):
        d = t + timedelta(days=i)
        slots = core.free_slots(d)
        if slots:
            days[d.isoformat()] = [f"{s:%H:%M}" for s in slots]
    return web.json_response({"days": days, "pay_needed": core.prepaid_needed(request["user"]["id"], request["user"].get("username"))})


async def api_book(request):
    u = request["user"]
    data = await request.json()
    local_dt = datetime.fromisoformat(str(data.get("slot", ""))).replace(tzinfo=core.TZ)
    if not is_admin(request) and core.active_count(u["id"]) >= core.MAX_ACTIVE:
        return err(
            f"У вас уже {core.MAX_ACTIVE} активных записи. Отмените одну, чтобы выбрать другую.", 409
        )
    taken = "Это время только что заняли. Выберите другое."
    if local_dt not in core.free_slots(local_dt.date()):
        return err(taken, 409)
    needs_pay = core.prepaid_needed(u["id"], u.get("username"))
    if needs_pay and not data.get("consent"):
        return err("Подтвердите согласие с офертой и политикой обработки данных")
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x) or "Клиент"
    user = SimpleNamespace(id=u["id"], full_name=name, username=u.get("username"))
    bid = core.create_booking(user, local_dt, pending=needs_pay, consent=bool(data.get("consent")))
    if bid is None:
        return err(taken, 409)
    if needs_pay:
        try:
            pay_url = await core.start_payment(bid)
        except Exception:
            return err("Не удалось создать оплату. Попробуйте ещё раз.", 502)
        row = core.db.execute("SELECT hold_until FROM bookings WHERE id=?", (bid,)).fetchone()
        return web.json_response(
            {"ok": True, "id": bid, "pay_url": pay_url, "hold_until": f"{core.from_utc_str(row['hold_until']):%H:%M}"}
        )
    try:
        await core.notify_admin_new(request.app["bot"], bid)
    except Exception:
        logging.warning("Не удалось уведомить администратора о записи %s", bid)
    await core.notify_client_booked(request.app["bot"], bid)
    return web.json_response({"ok": True, "id": bid})


async def api_my(request):
    now = core.utc_now()
    cut = now.isoformat(timespec="minutes")
    rows = core.db.execute(
        "SELECT * FROM bookings WHERE client_id=? AND status='active' AND start_utc>? "
        "AND (start_utc>? OR pay_status IN ('unpaid','paying')) ORDER BY start_utc",
        (request["user"]["id"], (now - timedelta(days=90)).isoformat(timespec="minutes"), cut),
    ).fetchall()
    out = []
    for r in rows:
        past = r["start_utc"] <= cut
        if past and not core.payable(r):
            continue  # прошедшие показываем, только если за них ещё можно заплатить
        d = booking_dict(r, with_url=True)
        d["past"] = past
        out.append(d)
    return web.json_response({"bookings": out})


async def api_pay_status(request):
    """Опрашивается приложением, пока клиент платит. Сам сверяется с Робокассой, поэтому работает и без уведомления на ResultURL."""
    bid = int(request.query.get("id", 0))
    row = core.db.execute(
        "SELECT * FROM bookings WHERE id=? AND client_id=?", (bid, request["user"]["id"])
    ).fetchone()
    if not row:
        return err("Запись не найдена", 404)
    if row["pay_status"] in ("pending", "paying"):
        row = await core.settle_booking(request.app["bot"], bid)
    if row["status"] == "active" and row["pay_status"] == "paid":
        status = "paid"
    elif row["status"] == "active" and row["pay_status"] in ("pending", "paying"):
        status = "pending"
    elif row["status"] == "active" and row["pay_status"] == "unpaid":
        status = "failed"  # оплата записи не прошла, запись осталась: можно оплатить ещё раз
    else:
        status = "expired"
    return web.json_response({"status": status})


async def api_pay(request):
    """Оплата подтверждённой записи (после сессии). Запись принадлежит клиенту, платёж создаёт сервер."""
    data = await request.json()
    bid = int(data.get("id", 0))
    row = core.db.execute(
        "SELECT * FROM bookings WHERE id=? AND client_id=?", (bid, request["user"]["id"])
    ).fetchone()
    if not row or not core.payable(row):
        return err("Эту запись оплатить нельзя", 404)
    try:
        url = await core.start_later_payment(bid)
    except Exception:
        logging.exception("Не удалось создать платёж для записи %s", bid)
        return err("Не удалось создать оплату. Попробуйте ещё раз.", 502)
    if url is None:
        await core.settle_booking(request.app["bot"], bid)
        return web.json_response({"ok": True, "paid": True})
    return web.json_response({"ok": True, "pay_url": url})


async def api_cancel(request):
    data = await request.json()
    res = await core.cancel_booking(request.app["bot"], int(data.get("id", 0)), request["user"]["id"])
    if res is None:
        return err("Запись уже отменена или не найдена.", 404)
    return web.json_response({"ok": True, "refund": res["refund"], "refund_hours": core.REFUND_HOURS})


# ───────────────────────── психолог ─────────────────────────


async def api_admin_state(request):
    if not is_admin(request):
        return err("Нет доступа", 403)
    now = core.utc_now()
    rows = core.db.execute(
        "SELECT * FROM bookings WHERE status='active' AND (start_utc>? "
        "OR (pay_status IN ('unpaid','paying') AND start_utc>?)) ORDER BY start_utc LIMIT 200",
        (now.isoformat(timespec="minutes"), (now - timedelta(days=30)).isoformat(timespec="minutes")),
    ).fetchall()
    days_off = [
        r[0]
        for r in core.db.execute(
            "SELECT day FROM days_off WHERE day>=? ORDER BY day", (today_local().isoformat(),)
        )
    ]
    return web.json_response(
        {"schedule": core.get_schedule(), "days_off": days_off, "bookings": [booking_dict(r) for r in rows]}
    )


async def api_admin_booking(request):
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    name = str(data.get("name", "")).strip()[:80]
    contact = str(data.get("contact", "")).strip()[:80]
    if not name:
        return err("Укажите имя клиента")
    local_dt = datetime.fromisoformat(str(data.get("slot", ""))).replace(tzinfo=core.TZ)
    if local_dt <= datetime.now(core.TZ):
        return err("Выберите время в будущем")
    if core.has_conflict(local_dt):
        return err("В это время уже есть запись. Выберите другое.", 409)
    try:
        amount = parse_amount(data.get("amount"))
    except ValueError:
        return err("Стоимость: укажите число рублей, например 3000")
    bid = core.create_manual_booking(name, contact, local_dt, amount)
    if bid is None:
        return err("В это время уже есть запись. Выберите другое.", 409)
    try:
        await core.notify_admin_manual(request.app["bot"], bid)
    except Exception:
        logging.warning("Не удалось отправить уведомление о записи %s", bid)
    return web.json_response({"ok": True, "id": bid})


async def api_admin_booking_update(request):
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    bid = int(data.get("id", 0))
    cur = core.db.execute("SELECT * FROM bookings WHERE id=? AND status='active'", (bid,)).fetchone()
    if not cur:
        return err("Запись уже отменена или не найдена.", 404)
    name, contact = cur["client_name"], cur["username"]
    if cur["client_id"] == 0:  # имя и контакт можно менять только у записей, внесённых вручную
        name = str(data.get("name", "")).strip()[:80]
        contact = str(data.get("contact", "")).strip()[:80] or None
        if not name:
            return err("Укажите имя клиента")
    local_dt = datetime.fromisoformat(str(data.get("slot", ""))).replace(tzinfo=core.TZ)
    moved = core.to_utc_str(local_dt) != cur["start_utc"]
    amount_given = "amount" in data
    amount = cur["amount"]
    amount_changed = False
    if amount_given:
        try:
            amount = parse_amount(data.get("amount"))
        except ValueError:
            return err("Стоимость: укажите число рублей, например 3000")
        amount_changed = amount != cur["amount"]
        if amount_changed and cur["pay_status"] not in (None, "unpaid"):
            return err("Стоимость нельзя изменить: оплата уже начата или получена.")
    details_changed = moved or name != cur["client_name"] or contact != cur["username"]
    if not details_changed and not amount_changed:
        return web.json_response({"ok": True, "changed": False})
    if moved and local_dt <= datetime.now(core.TZ):
        return err("Выберите время в будущем")
    if details_changed:
        status, old = core.update_booking(bid, name, contact, local_dt)
        if status == "missing":
            return err("Запись уже отменена или не найдена.", 404)
        if status == "conflict":
            return err("В это время уже есть запись. Выберите другое.", 409)
    if amount_changed:
        core.set_amount(bid, amount)
    if details_changed:
        await core.notify_booking_changed(request.app["bot"], old, bid)
    return web.json_response({"ok": True, "changed": True})


def _link_url(request, code: str) -> str:
    bot_name = request.app.get("bot_username", "")
    return f"https://t.me/{bot_name}?start={code}" if bot_name else ""


def _known_name(key: str):
    """Имя клиента из его записей, если своё имя не задано: по ID или по нику."""
    if key.startswith("id:"):
        r = core.db.execute("SELECT client_name FROM bookings WHERE client_id=? ORDER BY start_utc DESC LIMIT 1", (key[3:],)).fetchone()
    else:
        r = core.db.execute("SELECT client_name FROM bookings WHERE lower(username)=? AND client_id!=0 ORDER BY start_utc DESC LIMIT 1", (key.lstrip("@").lower(),)).fetchone()
    return r["client_name"] if r else None


async def api_admin_price_name(request):
    """Своё имя к нику/ID в списке цен: чтобы проще искать клиентов. Пустое имя убирает его."""
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    key = core.price_key(str(data.get("client", "")))
    if not key:
        return err("Укажите ник клиента в Telegram (например @anna) или его Telegram ID")
    name = str(data.get("name", "")).strip()[:80]
    if name:
        core.db.execute("INSERT INTO client_names(key, name) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET name=excluded.name", (key, name))
    else:
        core.db.execute("DELETE FROM client_names WHERE key=?", (key,))
    core.db.commit()
    return await api_admin_prices(request)


async def api_admin_prices(request):
    if not is_admin(request):
        return err("Нет доступа", 403)
    rows = core.db.execute("SELECT key, price FROM client_prices ORDER BY key").fetchall()
    links = core.db.execute("SELECT * FROM price_links ORDER BY created_utc DESC LIMIT 100").fetchall()
    labels = {f"id:{l['claimed_by']}": l["label"] for l in links if l["claimed_by"]}
    names = {r["key"]: r["name"] for r in core.db.execute("SELECT key, name FROM client_names").fetchall()}
    seen = core.db.execute(
        "SELECT client_id, client_name, username, MAX(start_utc) AS last FROM bookings "
        "WHERE client_id NOT IN (0, ?) GROUP BY client_id ORDER BY last DESC LIMIT 200",
        (core.ADMIN_ID,),
    ).fetchall()
    clients = [
        {
            "id": c["client_id"],
            "name": c["client_name"],
            "username": c["username"],
            "price": core.client_price(c["client_id"], c["username"]),
            "exempt": core.is_prepay_exempt(c["client_id"], c["username"]),
        }
        for c in seen
    ]
    return web.json_response(
        {
            "base": core.PRICE,
            "prepay_all": core.PREPAY_ALL,
            "exempt": [
                {"key": r["key"], "name": next((c["name"] for c in clients if f"id:{c['id']}" == r["key"]), None)}
                for r in core.db.execute("SELECT key FROM prepay_exempt ORDER BY key").fetchall()
            ],
            "clients": clients,
            "prices": [{"key": r["key"], "price": r["price"], "label": labels.get(r["key"]), "name": names.get(r["key"]) or _known_name(r["key"])} for r in rows],
            "links": [
                {
                    "code": l["code"],
                    "label": l["label"],
                    "price": l["price"],
                    "url": _link_url(request, l["code"]),
                    "claimed": bool(l["claimed_by"]),
                    "claimed_by": (l["claimed_name"] or "") + (f" (@{l['claimed_username']})" if l["claimed_username"] else "") if l["claimed_by"] else None,
                }
                for l in links
            ],
        }
    )


async def api_admin_link(request):
    """Создать персональную ссылку с ценой (action=create) или удалить неиспользованную (action=delete)."""
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    if data.get("action") == "delete":
        core.db.execute("DELETE FROM price_links WHERE code=? AND claimed_by IS NULL", (str(data.get("code", "")),))
        core.db.commit()
        return await api_admin_prices(request)
    label = str(data.get("label", "")).strip()[:60]
    if not label:
        return err("Напишите, для кого ссылка (заметка видна только вам)")
    try:
        price = parse_amount(data.get("price"))
    except ValueError:
        price = None
    if price is None:
        return err("Цена: укажите число рублей, например 3000")
    if not request.app.get("bot_username"):
        return err("Не удалось определить имя бота. Перезапустите сервис.", 500)
    core.create_price_link(label, price)
    return await api_admin_prices(request)


async def api_admin_base_price(request):
    """Базовая цена первых сессий. Переживает перезапуски (хранится в базе)."""
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    try:
        price = parse_amount(data.get("price"))
    except ValueError:
        price = None
    if price is None or price <= 0:
        return err("Цена: укажите число рублей больше нуля, например 1500")
    core.set_base_price(price)
    return await api_admin_prices(request)


async def api_admin_prepay_all(request):
    """Переключатель: предоплата за каждую сессию или только за первые PREPAID_SESSIONS."""
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    core.set_prepay_all(bool(data.get("on")))
    return await api_admin_prices(request)


async def api_admin_prepay_exempt(request):
    """Клиент без предоплаты: по @нику или Telegram ID. Он записывается без оплаты и платит кнопкой «Оплатить» позже."""
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    key = core.price_key(str(data.get("client", "")))
    if not key:
        return err("Укажите ник клиента в Telegram (например @anna) или его Telegram ID")
    core.set_prepay_exempt(key, bool(data.get("on")))
    return await api_admin_prices(request)


async def api_admin_price(request):
    """Особая цена клиента по @нику или Telegram ID. Пустая цена убирает особую цену."""
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    key = core.price_key(str(data.get("client", "")))
    if not key:
        return err("Укажите ник клиента в Telegram (например @anna) или его Telegram ID")
    if data.get("price") is None or str(data.get("price")).strip() == "":
        core.db.execute("DELETE FROM client_prices WHERE key=?", (key,))
    else:
        try:
            price = parse_amount(data.get("price"))
        except ValueError:
            return err("Цена: укажите число рублей, например 3000")
        core.db.execute("INSERT INTO client_prices(key, price) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET price=excluded.price", (key, price))
        nm = str(data.get("name", "")).strip()[:80]
        if nm:
            core.db.execute("INSERT INTO client_names(key, name) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET name=excluded.name", (key, nm))
    core.db.commit()
    return await api_admin_prices(request)


async def api_admin_receipt(request):
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    core.db.execute(
        "UPDATE bookings SET receipt_done=? WHERE id=? AND pay_status='paid'",
        (1 if data.get("done", True) else 0, int(data.get("id", 0))),
    )
    core.db.commit()
    return web.json_response({"ok": True})


async def api_admin_schedule(request):
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    days = sorted({int(d) for d in data["days"]})
    start, end, step = str(data["start"]), str(data["end"]), int(data["step"])
    t1, t2 = datetime.strptime(start, "%H:%M"), datetime.strptime(end, "%H:%M")
    if not days or days[0] < 0 or days[-1] > 6:
        return err("Выберите хотя бы один рабочий день")
    if t2 <= t1:
        return err("Конец рабочего дня должен быть позже начала")
    if not 15 <= step <= 240:
        return err("Длина слота — от 15 до 240 минут")
    core.set_schedule({"days": days, "start": start, "end": end, "step": step})
    return web.json_response({"ok": True})


async def api_admin_dayoff(request):
    if not is_admin(request):
        return err("Нет доступа", 403)
    data = await request.json()
    d = date.fromisoformat(str(data["day"]))
    if data.get("off"):
        core.db.execute("INSERT OR IGNORE INTO days_off(day) VALUES(?)", (d.isoformat(),))
    else:
        core.db.execute("DELETE FROM days_off WHERE day=?", (d.isoformat(),))
    core.db.commit()
    from datetime import time as dtime

    start = datetime.combine(d, dtime(0, 0), tzinfo=core.TZ)
    n = core.db.execute(
        "SELECT COUNT(*) FROM bookings WHERE status='active' AND start_utc>=? AND start_utc<?",
        (core.to_utc_str(start), core.to_utc_str(start + timedelta(days=1))),
    ).fetchone()[0]
    return web.json_response({"ok": True, "bookings": n})


# ───────────────────────── статика ─────────────────────────


async def robokassa_result(request):
    """Уведомление Робокассы об оплате (ResultURL). Подпись проверяем Паролем #2. Для остальных ответов
    Робокасса повторяет запрос, пока не получит «OK<номер счёта>»."""
    params = dict(request.query)
    if request.method == "POST":
        try:
            params.update(dict(await request.post()))
        except Exception:
            return web.Response(status=400, text="bad request")
    out_sum, inv, sig = params.get("OutSum", ""), params.get("InvId", ""), params.get("SignatureValue", "")
    if not core.gateway.verify_result(out_sum, inv, sig):
        return web.Response(status=400, text="bad sign")
    row = core.db.execute("SELECT id, amount FROM bookings WHERE payment_id=?", (str(inv),)).fetchone()
    if not row:
        logging.warning("Робокасса сообщила об оплате счёта %s, но записи с таким платежом нет", inv)
    elif not core.gateway.same_sum(out_sum, row["amount"]):
        logging.warning("Сумма оплаты счёта %s (%s) не совпадает с суммой записи (%s)", inv, out_sum, row["amount"])
    elif core.payments_enabled():
        try:
            await core.sync_payment(request.app["bot"], row["id"], known_status="succeeded")
        except Exception:
            logging.exception("Не удалось обработать уведомление об оплате счёта %s", inv)
            return web.Response(status=500, text="error")  # Робокасса повторит уведомление
    return web.Response(text=f"OK{inv}")


RETURN_PAGE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Оплата</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#A9B585;color:#1A0E7A;font:400 17px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;text-align:center;padding:24px}
main{max-width:360px}h1{font:500 26px/1.2 Georgia,serif;margin:0 0 12px}p{margin:0 0 20px;color:#3B3590}
p.warn{color:#1A0E7A;font-weight:700;background:#FED03D;border-radius:14px;padding:12px 14px}
p.ok{color:#1A0E7A;font-weight:700;background:#FFEBC6;border-radius:14px;padding:12px 14px}
a{display:inline-block;background:#263DC9;color:#FFEBC6;text-decoration:none;font-weight:600;padding:14px 22px;border-radius:14px}
</style></head><body><main>
<h1 id="h">__TITLE__</h1>
<p id="box" class="__BOXCLASS__">__BOX__</p>
<p id="txt">__TEXT__</p>
__LINK__
</main>
__SCRIPT__
</body></html>"""

RETURN_POLL = """<script>
(function () {
  var qs = __QS__, started = Date.now(), box = document.getElementById('box'), h = document.getElementById('h'), txt = document.getElementById('txt');
  function paid() {
    h.textContent = 'Оплата получена';
    box.className = 'ok'; box.textContent = 'Запись подтверждена. Чек формируется автоматически.';
    txt.textContent = 'Страницу можно закрыть или вернуться в Telegram.';
  }
  function late() {
    h.textContent = 'Оплата ещё обрабатывается';
    box.className = 'ok'; box.textContent = 'Запись подтвердится автоматически, как только придёт оплата.';
    txt.textContent = 'Можно вернуться в Telegram: приложение покажет, что запись подтверждена.';
  }
  function tick() {
    fetch('/pay/return/status?' + qs, { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (d) {
      if (d.state === 'paid') return paid();
      if (Date.now() - started > 90000) return late();
      setTimeout(tick, 3000);
    }).catch(function () { if (Date.now() - started > 90000) late(); else setTimeout(tick, 4000); });
  }
  tick();
})();
</script>"""


def _return_params(request):
    q = request.query
    out_sum, inv, sig = q.get("OutSum", ""), q.get("InvId", ""), q.get("SignatureValue", "")
    return out_sum, inv, sig, core.gateway.verify_return(out_sum, inv, sig)


async def pay_return(request):
    """Страница, на которую Робокасса возвращает человека. Пока оплата не подтверждена, просим не закрывать
    страницу; как только приходит уведомление об оплате, сообщаем, что запись подтверждена."""
    username = request.app.get("bot_username", "")
    link = f'<a href="tg://resolve?domain={username}">Вернуться в Telegram</a>' if username else ""
    link += '<p style="margin-top:18px"><a href="/" style="background:none;color:#1A0E7A;padding:0;text-decoration:underline">Вернуться на сайт</a></p>'
    out_sum, inv, sig, signed = _return_params(request)
    if signed:
        page = RETURN_PAGE.replace("__TITLE__", "Оплата обрабатывается").replace("__BOXCLASS__", "warn").replace(
            "__BOX__", "Подтверждаем оплату, это займёт несколько секунд. Не закрывайте страницу."
        ).replace("__TEXT__", "Когда оплата подтвердится, здесь появится сообщение.").replace(
            "__SCRIPT__", RETURN_POLL.replace("__QS__", json.dumps(urlencode({"OutSum": out_sum, "InvId": inv, "SignatureValue": sig})))
        )
    else:
        page = RETURN_PAGE.replace("__TITLE__", "Вернитесь в Telegram").replace("__BOXCLASS__", "ok").replace(
            "__BOX__", "Если оплата прошла, запись подтвердится автоматически."
        ).replace("__TEXT__", "Если оплата не прошла, выберите время в приложении и оплатите ещё раз.").replace("__SCRIPT__", "")
    return web.Response(text=page.replace("__LINK__", link), content_type="text/html", headers={"Cache-Control": "no-store"})


async def pay_return_status(request):
    """Состояние оплаты для страницы возврата. Отвечаем только при верной подписи Робокассы."""
    out_sum, inv, sig, signed = _return_params(request)
    if not signed:
        return web.json_response({"state": "unknown"}, status=400)
    row = core.db.execute("SELECT pay_status FROM bookings WHERE payment_id=?", (str(inv),)).fetchone()
    state = "paid" if row and row["pay_status"] in ("paid", "refunded") else "pending"
    return web.json_response({"state": state}, headers={"Cache-Control": "no-store"})


async def index(request):
    if not INDEX.is_file():
        return web.Response(
            status=500,
            text="Не найден файл webapp/index.html. Добавьте папку webapp в репозиторий и задеплойте заново.",
        )
    html = (
        INDEX.read_text(encoding="utf-8")
        .replace("<!--LANDING-->", pages.landing_html())
        .replace("{{SELLER_NAME}}", (html_lib.escape(pages.seller()["name"]) + " · ") if pages.seller()["name"] else "")
        .replace("{{INN}}", pages.seller()["inn"])
        .replace("{{FOOTER_LINKS}}", pages.footer_links())
    )
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


async def offer(request):
    return web.Response(text=pages.offer_page(), content_type="text/html")


async def privacy(request):
    return web.Response(text=pages.privacy_page(), content_type="text/html")


async def health(request):
    return web.Response(text="ok")


def create_app(bot) -> web.Application:
    app = web.Application(middlewares=[cors_mw, error_mw, auth_mw])
    app["bot"] = bot
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/offer", offer)
    app.router.add_get("/privacy", privacy)
    app.router.add_get("/api/public-config", api_public_config)
    app.router.add_get("/api/site-info", api_site_info)
    app.router.add_post("/api/login", api_login)
    app.router.add_post("/api/login-password", api_login_password)
    app.router.add_get("/api/me", api_me)
    app.router.add_get("/api/slots", api_slots)
    app.router.add_post("/api/book", api_book)
    app.router.add_get("/api/my", api_my)
    app.router.add_get("/api/pay/status", api_pay_status)
    app.router.add_post("/api/pay", api_pay)
    app.router.add_post("/robokassa/result", robokassa_result)
    app.router.add_get("/robokassa/result", robokassa_result)
    app.router.add_get("/pay/return", pay_return)
    app.router.add_get("/pay/return/status", pay_return_status)
    app.router.add_post("/api/admin/receipt", api_admin_receipt)
    app.router.add_get("/api/admin/prices", api_admin_prices)
    app.router.add_post("/api/admin/price", api_admin_price)
    app.router.add_post("/api/admin/prepay-all", api_admin_prepay_all)
    app.router.add_post("/api/admin/prepay-exempt", api_admin_prepay_exempt)
    app.router.add_post("/api/admin/price-name", api_admin_price_name)
    app.router.add_post("/api/admin/base-price", api_admin_base_price)
    app.router.add_post("/api/admin/link", api_admin_link)
    app.router.add_post("/api/cancel", api_cancel)
    app.router.add_get("/api/admin/state", api_admin_state)
    app.router.add_post("/api/admin/booking", api_admin_booking)
    app.router.add_post("/api/admin/booking/update", api_admin_booking_update)
    app.router.add_post("/api/admin/schedule", api_admin_schedule)
    app.router.add_post("/api/admin/dayoff", api_admin_dayoff)
    return app
