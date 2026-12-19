import os
from typing import Any


class FunPayAdapter:
    """
    Изолированный слой FunPay. Использует неофициальный клиент.
    Интерфейс клиента может меняться вместе с внутренним API FunPay.
    """

    def __init__(self):
        self.client = None
        self.account = None

    async def open(self):
        key = os.getenv("FUNPAY_GOLDEN_KEY", "").strip()
        ua = os.getenv("FUNPAY_USER_AGENT", "").strip()
        if not key:
            return
        from funpay_api_python import FunPayClient, FunPayAccount
        self.client = FunPayClient(golden_key=key, user_agent=ua or None)
        self.account = FunPayAccount(self.client)
        await self.account.get_me()

    async def close(self):
        if self.client:
            close = getattr(self.client, "aclose", None) or getattr(self.client, "close", None)
            if close:
                result = close()
                if hasattr(result, "__await__"):
                    await result

    async def check(self):
        if not self.account:
            return "FunPay не подключён. Добавь FUNPAY_GOLDEN_KEY и FUNPAY_USER_AGENT в .env."
        me = await self.account.get_me()
        return f"Подключено: {getattr(me, 'username', 'аккаунт')}"

    async def balance(self):
        self._require()
        b = await self.account.get_balance()
        return (
            "<b>Баланс FunPay</b>\n"
            f"RUB: {getattr(b, 'total_rub', '—')}\n"
            f"USD: {getattr(b, 'total_usd', '—')}\n"
            f"EUR: {getattr(b, 'total_eur', '—')}"
        )

    async def sales(self, limit=15):
        self._require()
        items = await self.account.get_sales(include_closed=True, limit=limit)
        if not items:
            return "Продаж пока нет."
        lines = ["<b>Последние продажи</b>"]
        for item in items[:limit]:
            lines.append(
                f"#{getattr(item, 'id', '?')} · "
                f"{getattr(item, 'price', '?')} {getattr(getattr(item, 'currency', None), 'value', '')} · "
                f"{getattr(item, 'status', 'статус неизвестен')}"
            )
        return "\n".join(lines)

    async def lots_preview(self):
        self._require()
        categories = await self.account.get_categories()
        return (
            f"Категорий получено: {len(categories)}.\n"
            "Список лотов будет загружаться по подкатегориям; перед массовым поднятием "
            "адаптер проверит cooldown FunPay."
        )

    async def raise_all_active(self):
        self._require()
        # Неофициальный клиент rate-limit aware: raise_lots должен вернуть
        # отказ/cooldown, если площадка пока не разрешает поднятие.
        categories = await self.account.get_categories()
        lot_ids = []
        for category in categories:
            subcategories = getattr(category, "subcategories", []) or []
            for subcategory in subcategories:
                sid = getattr(subcategory, "id", None)
                if sid is None:
                    continue
                try:
                    lots = await self.account.get_my_lots(sid)
                except Exception:
                    continue
                for lot in lots or []:
                    if getattr(lot, "id", None) is not None:
                        lot_ids.append(int(lot.id))
        lot_ids = sorted(set(lot_ids))
        if not lot_ids:
            return "Активные лоты не найдены или библиотека не смогла их прочитать."
        await self.account.raise_lots(lot_ids)
        return f"Запрос на поднятие отправлен для {len(lot_ids)} лотов."

    def _require(self):
        if not self.account:
            raise RuntimeError("FunPay не подключён: проверь переменные FUNPAY_GOLDEN_KEY и FUNPAY_USER_AGENT.")
