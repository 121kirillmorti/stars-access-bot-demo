"""Бот: оплата в Telegram Stars → одноразовая ссылка в закрытый канал.

Логика доступа в stars_core.py. Здесь только Telegram: счёт, проверка перед оплатой,
выдача ссылки и удаление тех, у кого закончилась подписка.
Запуск: BOT_TOKEN=... CHANNEL_ID=-100... python bot_telegram.py
Не запускали: нужен тестовый бот и закрытый канал, где бот админ с правом приглашать и банить.
"""
import asyncio
import os
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import LabeledPrice, Message, PreCheckoutQuery

from stars_core import PRODUCTS, PaymentError, Store

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = int(os.environ["CHANNEL_ID"])

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
store = Store()


@dp.message(CommandStart())
async def start(m: Message):
    arg = m.text.split(maxsplit=1)[1] if len(m.text.split()) > 1 else ""
    if arg.startswith("buy_") and arg[4:] in PRODUCTS:
        p = PRODUCTS[arg[4:]]
        return await bot.send_invoice(
            chat_id=m.chat.id,
            title=p.title,
            description=f"Доступ на {p.days} дней. Оплата звёздами Telegram.",
            payload=f"buy:{p.code}",
            currency="XTR",            # Telegram Stars, провайдер не нужен
            prices=[LabeledPrice(label=p.title, amount=p.stars)],
        )
    lines = [f"{p.title}: {p.stars} ⭐" for p in PRODUCTS.values()]
    await m.answer("Выберите тариф в магазине или командой /start buy_m1\n" + "\n".join(lines))


@dp.pre_checkout_query()
async def checkout(q: PreCheckoutQuery):
    try:
        store.check_checkout(q.invoice_payload, q.total_amount)
    except PaymentError as e:
        return await q.answer(ok=False, error_message=str(e))
    await q.answer(ok=True)


@dp.message(F.successful_payment)
async def paid(m: Message):
    sp = m.successful_payment
    access = store.process_payment(
        m.from_user.id, sp.invoice_payload, sp.total_amount,
        sp.telegram_payment_charge_id, datetime.now(),
    )
    link = await bot.create_chat_invite_link(
        CHANNEL_ID,
        member_limit=1,                                   # ссылка работает только для одного человека
        expire_date=datetime.now() + timedelta(hours=24),
        name=f"user {m.from_user.id}",
    )
    await m.answer(
        "Оплата прошла. Доступ до "
        f"{access.until:%d.%m.%Y}.\nВаша ссылка (действует 24 часа, один вход):\n{link.invite_link}"
    )


async def expiry_loop():
    """Раз в час удаляет из канала тех, у кого подписка закончилась."""
    while True:
        await asyncio.sleep(3600)
        for uid in store.expired(datetime.now()):
            try:
                await bot.ban_chat_member(CHANNEL_ID, uid)
                await bot.unban_chat_member(CHANNEL_ID, uid)   # бан нужен только чтобы выгнать
            except Exception:
                pass


async def main():
    asyncio.create_task(expiry_loop())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
