"""Логика доступа за Telegram Stars, без привязки к Telegram.

Оплата идёт в звёздах (валюта XTR), поэтому провайдер платежей не нужен.
Бот вызывает process_payment() после successful_payment, а expired() отдаёт
тех, у кого подписка закончилась, чтобы бот удалил их из канала.
"""
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta


class PaymentError(Exception):
    pass


@dataclass(frozen=True)
class Product:
    code: str
    title: str
    stars: int
    days: int


PRODUCTS = {
    "m1": Product("m1", "Доступ в закрытый канал на 1 месяц", stars=150, days=30),
    "m3": Product("m3", "Доступ в закрытый канал на 3 месяца", stars=380, days=90),
}


def set_test_price(stars: int) -> None:
    """Тестовый режим: все тарифы стоят указанное число звёзд."""
    for code, p in list(PRODUCTS.items()):
        PRODUCTS[code] = Product(p.code, p.title, stars=stars, days=p.days)


@dataclass
class Access:
    user_id: int
    until: datetime


@dataclass
class Store:
    members: dict[int, Access] = field(default_factory=dict)
    charges: set[str] = field(default_factory=set)   # уже обработанные платежи
    last_charge: dict[int, str] = field(default_factory=dict)  # для возврата звёзд

    def product_from_payload(self, payload: str) -> Product:
        if not payload.startswith("buy:") or payload[4:] not in PRODUCTS:
            raise PaymentError("Неизвестный товар")
        return PRODUCTS[payload[4:]]

    def check_checkout(self, payload: str, total_amount: int) -> Product:
        """Проверка перед списанием: товар существует и сумма совпадает."""
        product = self.product_from_payload(payload)
        if total_amount != product.stars:
            raise PaymentError("Сумма не совпадает с ценой товара")
        return product

    def process_payment(self, user_id: int, payload: str, total_amount: int,
                        charge_id: str, now: datetime) -> Access:
        """Выдаёт или продлевает доступ. Повторный charge_id не даёт доступа второй раз."""
        product = self.check_checkout(payload, total_amount)
        if charge_id in self.charges:
            return self.members[user_id]
        self.charges.add(charge_id)
        self.last_charge[user_id] = charge_id
        current = self.members.get(user_id)
        start = current.until if current and current.until > now else now
        access = Access(user_id, start + timedelta(days=product.days))
        self.members[user_id] = access
        return access

    def is_active(self, user_id: int, now: datetime) -> bool:
        access = self.members.get(user_id)
        return bool(access and access.until > now)

    def expired(self, now: datetime) -> list[int]:
        """Возвращает пользователей с истёкшей подпиской и удаляет их из учёта (один раз)."""
        gone = [uid for uid, a in self.members.items() if a.until <= now]
        for uid in gone:
            del self.members[uid]
        return gone

    def refund(self, user_id: int) -> None:
        """Возврат звёзд: доступ сразу отзывается."""
        self.members.pop(user_id, None)

    def grant_trial(self, user_id: int, minutes: int, now: datetime) -> Access:
        """Бесплатный тестовый доступ на несколько минут (только для админа)."""
        access = Access(user_id, now + timedelta(minutes=minutes))
        self.members[user_id] = access
        return access

    def can_join(self, requester_id: int, now: datetime) -> bool:
        """Заявку в канал одобряем только тому, кто сам оплатил и у кого доступ активен."""
        return self.is_active(requester_id, now)

    # --- сохранение между перезапусками ---
    def dump(self) -> str:
        return json.dumps({
            "members": {str(u): a.until.isoformat() for u, a in self.members.items()},
            "charges": sorted(self.charges),
            "last_charge": {str(u): c for u, c in self.last_charge.items()},
        }, ensure_ascii=False)

    @classmethod
    def load(cls, raw: str) -> "Store":
        d = json.loads(raw)
        st = cls()
        st.members = {int(u): Access(int(u), datetime.fromisoformat(t)) for u, t in d.get("members", {}).items()}
        st.charges = set(d.get("charges", []))
        st.last_charge = {int(u): c for u, c in d.get("last_charge", {}).items()}
        return st
