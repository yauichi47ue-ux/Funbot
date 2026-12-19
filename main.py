import asyncio
import logging
import os
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv

from app.funpay_adapter import FunPayAdapter
from app.storage import Store

load_dotenv()
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("funpay-manager")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("TELEGRAM_ADMIN_ID", "0"))
RAISE_INTERVAL_HOURS = 4

if not BOT_TOKEN or not ADMIN_ID:
    raise RuntimeError("Заполни TELEGRAM_BOT_TOKEN и TELEGRAM_ADMIN_ID в .env")

bot = Bot(BOT_TOKEN)
dp = Dispatcher()
store = Store("data.sqlite3")
funpay = FunPayAdapter()
scheduler = AsyncIOScheduler(timezone=os.getenv("TZ", "Europe/Berlin"))


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


def menu():
    kb = InlineKeyboardBuilder()
    for title, data in [
        ("Баланс", "balance"), ("Продажи", "sales"),
        ("Статистика", "stats"), ("Мои предложения", "lots"),
        ("Автоподнятие: ВКЛ/ВЫКЛ", "toggle_raise"),
        ("Последние действия", "logs"), ("Проверить подключение", "check"),
    ]:
        kb.button(text=title, callback_data=data)
    kb.adjust(2, 2, 1, 1, 1)
    return kb.as_markup()


async def dashboard():
    state = store.get_setting("auto_raise", "1")
    last = store.get_setting("last_raise", "ещё не выполнялось")
    return (
        "<b>FUNPAY MANAGER · ADVANCED</b>\n\n"
        f"Автоподнятие: <b>{'ВКЛ' if state == '1' else 'ВЫКЛ'}</b>\n"
        f"Интервал: <b>{RAISE_INTERVAL_HOURS} часа</b>\n"
        f"Последнее поднятие: <code>{last}</code>\n\n"
        "Выбери раздел:"
    )


@dp.message(Command("start"))
async def start(message: Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer(await dashboard(), reply_markup=menu(), parse_mode="HTML")


@dp.message(Command("help"))
async def help_cmd(message: Message):
    if is_admin(message.from_user.id):
        await message.answer(
            "/start — меню\n/status — состояние\n"
            "Автоподнятие затрагивает все активные лоты, если FunPay допускает поднятие."
        )


@dp.message(Command("status"))
async def status(message: Message):
    if is_admin(message.from_user.id):
        await message.answer(await dashboard(), reply_markup=menu(), parse_mode="HTML")


@dp.callback_query(F.data)
async def callbacks(call: CallbackQuery):
    if not call.from_user or not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    action = call.data
    try:
        if action == "balance":
            result = await funpay.balance()
            await call.message.answer(result)
        elif action == "sales":
            rows = await funpay.sales(limit=15)
            await call.message.answer(rows)
        elif action == "stats":
            result = store.stats()
            await call.message.answer(
                "<b>Статистика по сохранённым продажам</b>\n"
                f"Заказов: {result['count']}\n"
                f"Сумма: {result['revenue']:.2f} (смешанные валюты не суммируются корректно)"
                "\nДля точной аналитики суммы будут разделены по валютам.",
                parse_mode="HTML",
            )
        elif action == "lots":
            rows = await funpay.lots_preview()
            await call.message.answer(rows)
        elif action == "toggle_raise":
            new_value = "0" if store.get_setting("auto_raise", "1") == "1" else "1"
            store.set_setting("auto_raise", new_value)
            await call.message.edit_text(await dashboard(), reply_markup=menu(), parse_mode="HTML")
        elif action == "logs":
            lines = store.logs(10)
            await call.message.answer("\n".join(lines) if lines else "Журнал пока пуст.")
        elif action == "check":
            result = await funpay.check()
            await call.message.answer(result)
        await call.answer()
    except Exception as exc:
        log.exception("Telegram action failed")
        store.add_log("ERROR", f"{type(exc).__name__}: {exc}")
        await call.message.answer(f"Ошибка операции: {type(exc).__name__}. Подробности записаны в журнал.")
        await call.answer("Ошибка", show_alert=True)


async def auto_raise_job():
    if store.get_setting("auto_raise", "1") != "1":
        return
    try:
        result = await funpay.raise_all_active()
        now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        store.set_setting("last_raise", now)
        store.add_log("INFO", result)
        await bot.send_message(ADMIN_ID, f"Автоподнятие завершено:\n{result}")
    except Exception as exc:
        store.add_log("ERROR", f"Автоподнятие: {type(exc).__name__}: {exc}")
        log.exception("Auto-raise failed")
        await bot.send_message(
            ADMIN_ID,
            "Автоподнятие не выполнено. Возможно, FunPay установил cooldown или изменил API. "
            "Повторять запросы в обход ограничения бот не будет."
        )


async def main():
    await funpay.open()
    scheduler.add_job(
        auto_raise_job, "interval", hours=RAISE_INTERVAL_HOURS,
        id="raise_all", max_instances=1, coalesce=True,
    )
    scheduler.start()
    store.add_log("INFO", "Бот запущен")
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await funpay.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
