"""Точка входа: бот (polling) + веб-сервер мини-аппа в одном процессе."""
import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiohttp import web

import bot as core
import pages
from webapp import create_app


async def main():
    logging.basicConfig(level=logging.INFO)
    if not core.TOKEN or not core.ADMIN_ID:
        raise SystemExit("Заполните BOT_TOKEN и ADMIN_ID в файле .env")

    bot = Bot(core.TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(core.router)

    from webapp import INDEX
    if INDEX.is_file():
        logging.info("Интерфейс мини-аппа найден: %s", INDEX)
    else:
        logging.error("НЕ НАЙДЕН %s: папка webapp/ не попала в деплой, мини-апп откроется с ошибкой", INDEX)

    app = create_app(bot)
    try:
        app["bot_username"] = (await bot.get_me()).username or ""
    except Exception:
        logging.warning("Не удалось получить имя бота для страницы возврата после оплаты")
    logging.info("База данных: %s", core.DB_PATH)
    if not core.DB_PERSISTENT:
        logging.warning(
            "База лежит во временной папке и будет стёрта при следующем деплое! "
            "В Railway подключите Volume (Mount path /data) и задайте DB_PATH=/data/bot.db"
        )
    if core.payments_enabled():
        logging.info("Оплата включена: %s ₽, %s; ResultURL: %s/robokassa/result", core.PRICE, "предоплата за каждую сессию" if core.PREPAY_ALL else f"первые {core.PREPAID_SESSIONS} сессий", core.WEBAPP_URL)
    else:
        logging.info("Оплата выключена (нужны ROBOKASSA_LOGIN, ROBOKASSA_PASSWORD1, ROBOKASSA_PASSWORD2, цена и адрес приложения)")
    if core.gateway.TEST:
        logging.warning("Робокасса в ТЕСТОВОМ режиме (ROBOKASSA_TEST): реальные деньги не списываются")
    if core.payments_enabled() and not core.gateway.PASSWORD3:
        logging.info("ROBOKASSA_PASSWORD3 не задан: при отмене записи возвраты нужно делать в кабинете Робокассы вручную")
    missing = pages.missing_settings()
    if missing:
        logging.warning("На странице реквизитов не хватает данных, задайте переменные: %s", ", ".join(missing))
    if os.getenv("REVIEW_LOGIN") and os.getenv("REVIEW_PASSWORD"):
        logging.warning("Включён тестовый вход по логину и паролю (REVIEW_LOGIN). После проверки удалите эти переменные.")
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    logging.info("Веб-сервер слушает порт %s", port)

    if core.WEBAPP_URL:
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Приложение", web_app=WebAppInfo(url=core.WEBAPP_URL))
            )
            logging.info("Кнопка мини-аппа: %s", core.WEBAPP_URL)
        except Exception:
            logging.exception("Не удалось установить кнопку меню")
    else:
        logging.warning("WEBAPP_URL не задан: мини-апп недоступен, работает только чат-версия")

    reminders = asyncio.create_task(core.reminder_loop(bot))
    try:
        await dp.start_polling(bot)
    finally:
        reminders.cancel()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
