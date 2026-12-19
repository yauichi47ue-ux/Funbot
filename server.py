"""
Telegram-бот для FunPay.

Возможности:
  • автоподнятие всех лотов каждые 4 часа
  • уведомления о новых оплаченных заказах
  • /balance — баланс, /sales — последние заказы и сумма, /raise — поднять вручную

Установка:
  pip install aiogram requests beautifulsoup4

Переменные окружения:
  BOT_TOKEN   — токен от @BotFather
  ADMIN_ID    — ваш Telegram ID (бот отвечает только вам)
  GOLDEN_KEY  — cookie golden_key с funpay.com (DevTools → Application → Cookies)

Запуск:
  python funpay_bot.py
"""

import asyncio
import json
import logging
import os
import re
from collections import defaultdict

import requests
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
GOLDEN_KEY = os.environ["GOLDEN_KEY"]
USER_AGENT = os.getenv(
    "USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
)

RAISE_INTERVAL = 4 * 3600 + 60   # 4 часа + минута запаса
RETRY_INTERVAL = 15 * 60         # если FunPay попросил подождать
ORDERS_POLL = 60                 # проверка новых заказов, сек

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("funpay_bot")


class FunPay:
    BASE = "https://funpay.com"

    def __init__(self, golden_key: str, user_agent: str):
        self.s = requests.Session()
        self.s.cookies.set("golden_key", golden_key, domain="funpay.com")
        self.s.headers["User-Agent"] = user_agent
        self.csrf = None
        self.user_id = None
        self.balance = "?"

    def _soup(self, path: str) -> BeautifulSoup:
        r = self.s.get(self.BASE + path, timeout=20)
        r.raise_for_status()
        return BeautifulSoup(r.text, "html.parser")

    def login(self):
        soup = self._soup("/")
        body = soup.find("body")
        data = json.loads(body["data-app-data"])
        self.csrf = data["csrf-token"]
        self.user_id = data.get("userId")
        if not self.user_id:
            raise RuntimeError("golden_key недействителен — войти не удалось")
        badge = soup.select_one(".badge-balance")
        self.balance = badge.get_text(strip=True) if badge else "?"

    def get_balance(self) -> str:
        self.login()
        return self.balance

    def get_nodes(self) -> list[int]:
        soup = self._soup(f"/users/{self.user_id}/")
        nodes = []
        for a in soup.select(".offer-list-title a"):
            m = re.search(r"/lots/(\d+)/", a.get("href", ""))
            if m and int(m.group(1)) not in nodes:
                nodes.append(int(m.group(1)))
        return nodes

    def raise_all(self) -> list[str]:
        """Поднимает все категории. Возвращает список строк-результатов."""
        self.login()
        nodes = self.get_nodes()
        if not nodes:
            return ["Лоты не найдены"]

        # группируем категории по игре
        by_game = defaultdict(list)
        for node in nodes:
            soup = self._soup(f"/lots/{node}/trade")
            btn = soup.select_one(".js-lot-raise")
            if btn and btn.get("data-game"):
                by_game[int(btn["data-game"])].append(node)

        results = []
        for game_id, game_nodes in by_game.items():
            r = self.s.post(
                self.BASE + "/lots/raise",
                data={
                    "game_id": game_id,
                    "node_id": game_nodes[0],
                    "node_ids[]": game_nodes,
                },
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "X-CSRF-Token": self.csrf,
                    "Referer": f"{self.BASE}/lots/{game_nodes[0]}/trade",
                },
                timeout=20,
            )
            try:
                msg = r.json().get("msg", "") or "ответ без сообщения"
            except ValueError:
                msg = f"HTTP {r.status_code}"
            results.append(f"game {game_id}: {msg}")
        return results or ["Нет категорий, доступных для поднятия"]

    def get_orders(self) -> list[dict]:
        soup = self._soup("/orders/trade")
        orders = []
        for item in soup.select("a.tc-item"):
            def txt(sel):
                el = item.select_one(sel)
                return el.get_text(" ", strip=True) if el else ""

            price_txt = txt(".tc-price")
            m = re.search(r"[\d\s.,]+", price_txt)
            price = 0.0
            if m:
                try:
                    price = float(m.group().replace(" ", "").replace("\xa0", "").replace(",", "."))
                except ValueError:
                    pass
            orders.append(
                {
                    "id": txt(".tc-order"),
                    "status": txt(".tc-status"),
                    "price_txt": price_txt,
                    "price": price,
                    "desc": txt(".order-desc div"),
                    "buyer": txt(".media-user-name"),
                }
            )
        return orders


fp = FunPay(GOLDEN_KEY, USER_AGENT)
dp = Dispatcher()
dp.message.filter(F.from_user.id == ADMIN_ID)
bot = Bot(BOT_TOKEN)


@dp.message(Command("start"))
async def cmd_start(m: Message):
    await m.answer(
        "FunPay-бот запущен.\n\n"
        "/balance — баланс\n"
        "/sales — последние продажи\n"
        "/raise — поднять лоты сейчас\n\n"
        "Автоподнятие работает каждые 4 часа."
    )


@dp.message(Command("balance"))
async def cmd_balance(m: Message):
    try:
        bal = await asyncio.to_thread(fp.get_balance)
        await m.answer(f"Баланс: {bal}")
    except Exception as e:
        await m.answer(f"Ошибка: {e}")


@dp.message(Command("sales"))
async def cmd_sales(m: Message):
    try:
        orders = await asyncio.to_thread(fp.get_orders)
    except Exception as e:
        await m.answer(f"Ошибка: {e}")
        return
    if not orders:
        await m.answer("Заказов пока нет.")
        return
    done = sum(o["price"] for o in orders if "закрыт" in o["status"].lower())
    lines = [f"{o['id']} · {o['status']} · {o['price_txt']}\n{o['desc'][:60]}" for o in orders[:10]]
    await m.answer(
        "Последние заказы:\n\n" + "\n\n".join(lines)
        + f"\n\nСумма закрытых заказов на странице: {done:.2f}"
    )


@dp.message(Command("raise"))
async def cmd_raise(m: Message):
    await m.answer("Поднимаю...")
    try:
        res = await asyncio.to_thread(fp.raise_all)
        await m.answer("\n".join(res))
    except Exception as e:
        await m.answer(f"Ошибка: {e}")


async def raise_loop():
    while True:
        wait = RAISE_INTERVAL
        try:
            res = await asyncio.to_thread(fp.raise_all)
            text = "\n".join(res)
            await bot.send_message(ADMIN_ID, f"Автоподнятие:\n{text}")
            if "подождите" in text.lower():
                wait = RETRY_INTERVAL
        except Exception as e:
            log.exception("raise failed")
            await bot.send_message(ADMIN_ID, f"Ошибка автоподнятия: {e}")
            wait = RETRY_INTERVAL
        await asyncio.sleep(wait)


async def orders_loop():
    seen: set[str] | None = None
    while True:
        try:
            orders = await asyncio.to_thread(fp.get_orders)
            ids = {o["id"] for o in orders}
            if seen is None:
                seen = ids  # первый проход — просто запоминаем
            else:
                for o in orders:
                    if o["id"] not in seen and "оплачен" in o["status"].lower():
                        await bot.send_message(
                            ADMIN_ID,
                            f"Новый заказ {o['id']}\n{o['desc']}\n"
                            f"Покупатель: {o['buyer']}\nСумма: {o['price_txt']}",
                        )
                seen |= ids
        except Exception:
            log.exception("orders poll failed")
        await asyncio.sleep(ORDERS_POLL)


async def main():
    await asyncio.to_thread(fp.login)
    log.info("Вход в FunPay выполнен, user_id=%s", fp.user_id)
    asyncio.create_task(raise_loop())
    asyncio.create_task(orders_loop())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
