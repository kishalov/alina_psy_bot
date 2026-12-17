"""Веб-интерфейс (Telegram Mini App) поверх той же базы и логики, что и бот.

Каждый запрос к /api/* подписан Telegram (заголовок X-Init-Data). Подпись проверяется
по токену бота, поэтому подделать чужой user id нельзя.
"""
import hashlib
import hmac
import json
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

from aiohttp import web

import bot as core

INDEX = Path(__file__).parent / "webapp" / "index.html"
INIT_DATA_MAX_AGE = 24 * 3600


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


@web.middleware
async def auth_mw(request, handler):
    if request.path.startswith("/api/"):
        user = validate_init_data(request.headers.get("X-Init-Data", ""), core.TOKEN)
        if not user:
            return err("Откройте приложение из Telegram", 401)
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
        "receipt_done": bool(r["receipt_done"]),
        "hold_until": f"{core.from_utc_str(r['hold_until']):%H:%M}" if r["hold_until"] else None,
    }
    if with_url:
        d["pay_url"] = r["pay_url"]
    return d


def is_admin(request) -> bool:
    return request["user"]["id"] == core.ADMIN_ID


# ───────────────────────── клиент ─────────────────────────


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
                "price": core.PRICE,
                "prepaid_sessions": core.PREPAID_SESSIONS,
                "hold_minutes": core.HOLD_MINUTES,
                "refund_hours": core.REFUND_HOURS,
                "offer_url": core.OFFER_URL,
                "privacy_url": core.PRIVACY_URL,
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
    return web.json_response({"days": days, "pay_needed": core.prepaid_needed(request["user"]["id"])})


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
    needs_pay = core.prepaid_needed(u["id"])
    if needs_pay and core.OFFER_URL and not data.get("consent"):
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
    return web.json_response({"ok": True, "id": bid})


async def api_my(request):
    rows = core.db.execute(
        "SELECT * FROM bookings WHERE client_id=? AND status='active' AND start_utc>? ORDER BY start_utc",
        (request["user"]["id"], core.utc_now().isoformat(timespec="minutes")),
    ).fetchall()
    return web.json_response({"bookings": [booking_dict(r, with_url=True) for r in rows]})


async def api_pay_status(request):
    """Опрашивается приложением, пока клиент платит. Сам сверяется с ЮKassa, поэтому работает и без webhook."""
    bid = int(request.query.get("id", 0))
    row = core.db.execute(
        "SELECT * FROM bookings WHERE id=? AND client_id=?", (bid, request["user"]["id"])
    ).fetchone()
    if not row:
        return err("Запись не найдена", 404)
    if row["pay_status"] == "pending":
        row = await core.settle_booking(request.app["bot"], bid)
    if row["status"] == "active" and row["pay_status"] == "paid":
        status = "paid"
    elif row["status"] == "active" and row["pay_status"] == "pending":
        status = "pending"
    else:
        status = "expired"
    return web.json_response({"status": status})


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
    rows = core.db.execute(
        "SELECT * FROM bookings WHERE status='active' AND start_utc>? ORDER BY start_utc LIMIT 200",
        (core.utc_now().isoformat(timespec="minutes"),),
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
    bid = core.create_manual_booking(name, contact, local_dt)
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
    if not moved and name == cur["client_name"] and contact == cur["username"]:
        return web.json_response({"ok": True, "changed": False})
    if moved and local_dt <= datetime.now(core.TZ):
        return err("Выберите время в будущем")
    status, old = core.update_booking(bid, name, contact, local_dt)
    if status == "missing":
        return err("Запись уже отменена или не найдена.", 404)
    if status == "conflict":
        return err("В это время уже есть запись. Выберите другое.", 409)
    await core.notify_booking_changed(request.app["bot"], old, bid)
    return web.json_response({"ok": True, "changed": True})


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


async def yookassa_webhook(request):
    """Уведомления ЮKassa (https://yookassa.ru/developers/using-api/webhooks). Содержимому не доверяем:
    sync_payment заново запрашивает статус платежа в API, это и есть проверка подлинности."""
    try:
        data = await request.json()
    except ValueError:
        return web.Response(status=400)
    obj = data.get("object") if isinstance(data, dict) else None
    if not isinstance(obj, dict):
        return web.Response(status=400)
    pid = obj.get("id")
    if core.payments_enabled() and data.get("event") in ("payment.succeeded", "payment.canceled") and pid:
        row = core.db.execute("SELECT id FROM bookings WHERE payment_id=?", (pid,)).fetchone()
        if row:
            try:
                await core.sync_payment(request.app["bot"], row["id"])
            except Exception:
                logging.exception("Не удалось обработать уведомление об оплате %s", pid)
                return web.Response(status=500)  # ЮKassa повторит доставку
    return web.Response(text="ok")


RETURN_PAGE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Оплата</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#EFF3F4;color:#1B2831;font:400 17px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;text-align:center;padding:24px}
main{max-width:360px}h1{font:500 26px/1.2 Georgia,serif;margin:0 0 12px}p{margin:0 0 20px;color:#65757F}
a{display:inline-block;background:#2D6786;color:#fff;text-decoration:none;font-weight:600;padding:14px 22px;border-radius:14px}
</style></head><body><main>
<h1>Оплата обрабатывается</h1>
<p>Вернитесь в Telegram: приложение покажет, что запись подтверждена.</p>
__LINK__
</main></body></html>"""


async def pay_return(request):
    username = request.app.get("bot_username", "")
    link = f'<a href="tg://resolve?domain={username}">Вернуться в Telegram</a>' if username else ""
    return web.Response(text=RETURN_PAGE.replace("__LINK__", link), content_type="text/html")


async def index(request):
    if not INDEX.is_file():
        return web.Response(
            status=500,
            text="Не найден файл webapp/index.html. Добавьте папку webapp в репозиторий и задеплойте заново.",
        )
    return web.FileResponse(INDEX, headers={"Cache-Control": "no-store"})


async def health(request):
    return web.Response(text="ok")


def create_app(bot) -> web.Application:
    app = web.Application(middlewares=[error_mw, auth_mw])
    app["bot"] = bot
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/api/me", api_me)
    app.router.add_get("/api/slots", api_slots)
    app.router.add_post("/api/book", api_book)
    app.router.add_get("/api/my", api_my)
    app.router.add_get("/api/pay/status", api_pay_status)
    app.router.add_post("/yookassa/webhook", yookassa_webhook)
    app.router.add_get("/pay/return", pay_return)
    app.router.add_post("/api/admin/receipt", api_admin_receipt)
    app.router.add_post("/api/cancel", api_cancel)
    app.router.add_get("/api/admin/state", api_admin_state)
    app.router.add_post("/api/admin/booking", api_admin_booking)
    app.router.add_post("/api/admin/booking/update", api_admin_booking_update)
    app.router.add_post("/api/admin/schedule", api_admin_schedule)
    app.router.add_post("/api/admin/dayoff", api_admin_dayoff)
    return app
