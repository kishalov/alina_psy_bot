"""Тонкий клиент API ЮKassa: создать платёж, узнать статус, сделать возврат.

Документация: https://yookassa.ru/developers/payment-acceptance/getting-started/quick-start
Чек (объект receipt) не передаём: магазин самозанятой не использует онлайн-кассу 54-ФЗ.
Чек в «Мой налог» самозанятая формирует сама (ЮKassa с 29.12.2025 не делает это автоматически).
"""
import os
import uuid

import aiohttp

API = "https://api.yookassa.ru/v3"
SHOP_ID = os.getenv("YOOKASSA_SHOP_ID", "").strip()
SECRET_KEY = os.getenv("YOOKASSA_SECRET_KEY", "").strip()


class PaymentError(Exception):
    """Любая ошибка обращения к ЮKassa (сеть, неверные ключи, отказ)."""


def configured() -> bool:
    return bool(SHOP_ID and SECRET_KEY)


def _money(rub: int) -> dict:
    return {"value": f"{int(rub)}.00", "currency": "RUB"}


async def _request(method: str, path: str, body: dict | None = None, idem: str | None = None) -> dict:
    headers = {}
    if method == "POST":
        headers["Idempotence-Key"] = idem or uuid.uuid4().hex
    try:
        async with aiohttp.ClientSession(
            auth=aiohttp.BasicAuth(SHOP_ID, SECRET_KEY), timeout=aiohttp.ClientTimeout(total=20)
        ) as session:
            async with session.request(method, API + path, json=body, headers=headers) as resp:
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise PaymentError(f"ЮKassa {resp.status}: {data.get('code')} {data.get('description')}")
                return data
    except aiohttp.ClientError as e:
        raise PaymentError(f"ЮKassa недоступна: {e}") from e


async def create_payment(amount_rub: int, description: str, return_url: str, booking_id: int, attempt: int = 0) -> dict:
    """Возвращает {'id', 'status', 'confirmation_url'}. Ключ идемпотентности привязан к записи,
    поэтому повторный запрос не создаст второй платёж. attempt > 0 нужен для повторной оплаты
    уже подтверждённой записи после неудачной попытки (новый ключ, иначе ЮKassa вернёт прежний платёж)."""
    data = await _request(
        "POST",
        "/payments",
        {
            "amount": _money(amount_rub),
            "capture": True,
            "confirmation": {"type": "redirect", "return_url": return_url},
            "description": description[:128],
            "metadata": {"booking_id": str(booking_id)},
        },
        idem=f"booking-{booking_id}" if attempt == 0 else f"booking-{booking_id}-p{attempt}",
    )
    return {
        "id": data["id"],
        "status": data["status"],
        "confirmation_url": (data.get("confirmation") or {}).get("confirmation_url"),
    }


async def get_payment(payment_id: str) -> dict:
    """Возвращает {'id', 'status', 'paid', 'booking_id'}. Статус: pending | succeeded | canceled."""
    data = await _request("GET", f"/payments/{payment_id}")
    return {
        "id": data["id"],
        "status": data["status"],
        "paid": bool(data.get("paid")),
        "booking_id": (data.get("metadata") or {}).get("booking_id"),
    }


async def refund(payment_id: str, amount_rub: int, booking_id: int) -> dict:
    """Полный возврат. Идемпотентен по записи. Статус: succeeded | pending | canceled."""
    data = await _request(
        "POST",
        "/refunds",
        {"payment_id": payment_id, "amount": _money(amount_rub)},
        idem=f"refund-{booking_id}",
    )
    return {"id": data["id"], "status": data["status"]}
