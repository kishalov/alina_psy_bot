"""Тонкий клиент Робокассы: ссылка на оплату, проверка уведомления, статус платежа, возврат.

Схема (https://docs.robokassa.ru):
  • оплата: клиент переходит по подписанной ссылке на auth.robokassa.ru/Merchant/Index.aspx;
    подпись = hash("Логин:Сумма:НомерСчёта[:Receipt]:Пароль#1");
  • после оплаты Робокасса сама обращается на ResultURL с параметрами OutSum, InvId, SignatureValue;
    подпись = hash("OutSum:InvId:Пароль#2"), в ответ нужно вернуть «OK<InvId>»;
  • статус по номеру счёта: интерфейс OpStateExt, подпись hash("Логин:НомерСчёта:Пароль#2");
  • возврат: Refund API (JWT, подписанный Паролем #3), его нужно отдельно включить в кабинете.
Номер счёта InvId = номер записи * 100 + номер попытки оплаты (так он уникален и по нему находится запись).
"""
import base64
import hashlib
import hmac
import json
import os
import urllib.parse
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

import aiohttp

LOGIN = os.getenv("ROBOKASSA_LOGIN", "").strip()
PASSWORD1 = os.getenv("ROBOKASSA_PASSWORD1", "").strip()
PASSWORD2 = os.getenv("ROBOKASSA_PASSWORD2", "").strip()
PASSWORD3 = os.getenv("ROBOKASSA_PASSWORD3", "").strip()  # только для автоматических возвратов
TEST = os.getenv("ROBOKASSA_TEST", "").strip().lower() in ("1", "true", "yes")
ALGO = (os.getenv("ROBOKASSA_ALGO", "md5").strip().lower() or "md5")  # как выбрано в кабинете: md5, sha256, ...
# Состав чека (Receipt) передаётся всегда: без него Робокасса не формирует чек. Отключить можно ROBOKASSA_SEND_RECEIPT=0.
SEND_RECEIPT = os.getenv("ROBOKASSA_SEND_RECEIPT", "1").strip().lower() not in ("0", "false", "no")
SNO = os.getenv("ROBOKASSA_SNO", "").strip()  # система налогообложения для передачи состава чека, если нужна

PAY_URL = "https://auth.robokassa.ru/Merchant/Index.aspx"
STATE_URL = "https://auth.robokassa.ru/Merchant/WebService/Service.asmx/OpStateExt"
REFUND_URL = "https://services.robokassa.ru/RefundService/Refund/Create"
SERVICE_NAME = os.getenv("SERVICE_NAME", "Индивидуальная консультация психолога").strip()


class PaymentError(Exception):
    """Любая ошибка обращения к Робокассе (сеть, неверные пароли, отказ)."""


def configured() -> bool:
    return bool(LOGIN and PASSWORD1 and PASSWORD2 and ALGO in hashlib.algorithms_available)


def _hash(text: str) -> str:
    return hashlib.new(ALGO, text.encode("utf-8")).hexdigest()


def _sum(rub: int) -> str:
    return f"{int(rub)}.00"


def inv_id(booking_id: int, attempt: int = 0) -> int:
    if not 0 <= attempt < 100:
        raise PaymentError("Слишком много попыток оплаты одной записи")
    return int(booking_id) * 100 + attempt


def booking_of(inv: int) -> int:
    return int(inv) // 100


def _receipt(amount_rub: int) -> str:
    data = {
        "items": [
            {
                "name": SERVICE_NAME[:128],
                "quantity": 1,
                "sum": int(amount_rub),
                "payment_method": "full_payment",
                "payment_object": "service",
                "tax": "none",
            }
        ]
    }
    if SNO:
        data["sno"] = SNO
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


async def create_payment(amount_rub: int, description: str, return_url: str, booking_id: int, attempt: int = 0) -> dict:
    """Возвращает {'id', 'status', 'confirmation_url'}. Ссылка строится локально, запроса в Робокассу нет.
    Один и тот же номер счёта даёт ту же ссылку, поэтому повтор безопасен. return_url не используется:
    адреса возврата задаются в кабинете Робокассы."""
    inv = inv_id(booking_id, attempt)
    out_sum = _sum(amount_rub)
    parts = [LOGIN, out_sum, str(inv)]
    params = {
        "MerchantLogin": LOGIN,
        "OutSum": out_sum,
        "InvId": str(inv),
        "Description": description[:100],
        "Culture": "ru",
        "Encoding": "utf-8",
    }
    if SEND_RECEIPT:
        receipt = urllib.parse.quote(_receipt(amount_rub), safe="")
        parts.append(receipt)
        params["Receipt"] = receipt
    parts.append(PASSWORD1)
    params["SignatureValue"] = _hash(":".join(parts))
    if TEST:
        params["IsTest"] = "1"
    return {"id": str(inv), "status": "pending", "confirmation_url": PAY_URL + "?" + urllib.parse.urlencode(params)}


def verify_result(out_sum: str, inv: str, signature: str) -> bool:
    """Проверка подписи уведомления на ResultURL (Пароль #2)."""
    if not (out_sum and inv and signature and PASSWORD2):
        return False
    return hmac.compare_digest(_hash(f"{out_sum}:{inv}:{PASSWORD2}").lower(), signature.strip().lower())


def verify_return(out_sum: str, inv: str, signature: str) -> bool:
    """Подпись на адресе возврата после оплаты (Success URL) считается Паролем #1. Так мы понимаем, что
    человека вернула именно Робокасса, а не кто-то подставил номер счёта."""
    if not (out_sum and inv and signature and PASSWORD1):
        return False
    return hmac.compare_digest(_hash(f"{out_sum}:{inv}:{PASSWORD1}").lower(), signature.strip().lower())


def same_sum(out_sum: str, amount_rub: int) -> bool:
    try:
        return Decimal(out_sum) == Decimal(int(amount_rub))
    except (InvalidOperation, ValueError):
        return False


def _strip(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(root, *path):
    node = root
    for name in path:
        node = next((c for c in node if _strip(c.tag) == name), None)
        if node is None:
            return None
    return node


def _text(root, *path):
    node = _find(root, *path)
    return (node.text or "").strip() if node is not None and node.text else ""


async def _state(inv: int) -> dict:
    sign = _hash(f"{LOGIN}:{inv}:{PASSWORD2}")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.get(STATE_URL, params={"MerchantLogin": LOGIN, "InvoiceID": str(inv), "Signature": sign}) as resp:
                body = await resp.text()
                if resp.status >= 400:
                    raise PaymentError(f"Робокасса {resp.status}")
    except aiohttp.ClientError as e:
        raise PaymentError(f"Робокасса недоступна: {e}") from e
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise PaymentError("Робокасса вернула непонятный ответ") from e
    return {
        "code": _text(root, "Result", "Code"),
        "state": _text(root, "State", "Code"),
        "op_key": _text(root, "Info", "OpKey"),
    }


async def get_payment(payment_id: str) -> dict:
    """Возвращает {'id', 'status', 'paid', 'booking_id'}. Статус: pending | succeeded | canceled."""
    inv = int(payment_id)
    s = await _state(inv)
    if s["code"] != "0":
        # Счёт в Робокассе ещё не найден (клиент не открывал оплату) или другая ошибка: считаем «в ожидании».
        status = "pending"
    elif s["state"] in ("100", "50"):
        status = "succeeded"
    elif s["state"] in ("10", "60"):
        status = "canceled"
    else:  # 5 (создан), 20 (холд), 80 (проверка безопасности) и неизвестные
        status = "pending"
    return {"id": str(inv), "status": status, "paid": status == "succeeded", "booking_id": str(booking_of(inv)), "op_key": s["op_key"]}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _jwt(payload: dict, secret: str) -> str:
    head = _b64(json.dumps({"typ": "JWT", "alg": "HS256"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


async def refund(payment_id: str, amount_rub: int, booking_id: int) -> dict:
    """Полный возврат через Refund API. Нужны Пароль #3 и включённый в кабинете API возвратов,
    иначе поднимается PaymentError, и бот попросит вернуть деньги в кабинете вручную."""
    if not PASSWORD3:
        raise PaymentError("Не задан ROBOKASSA_PASSWORD3: автовозврат недоступен")
    s = await _state(int(payment_id))
    if s["code"] != "0" or not s["op_key"]:
        raise PaymentError("Робокасса не вернула ключ операции для возврата")
    token = _jwt({"OpKey": s["op_key"], "RefundSum": int(amount_rub)}, PASSWORD3)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.post(REFUND_URL, data=json.dumps(token), headers={"Content-Type": "application/json"}) as resp:
                data = await resp.json(content_type=None)
    except aiohttp.ClientError as e:
        raise PaymentError(f"Робокасса недоступна: {e}") from e
    if not isinstance(data, dict) or not data.get("success"):
        raise PaymentError(f"Возврат отклонён: {(data or {}).get('message') if isinstance(data, dict) else data}")
    return {"id": str(data.get("requestId") or ""), "status": "pending"}
