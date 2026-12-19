"""Бот: оплата в Telegram Stars → вход в приватный канал по заявке.

Как устроен доступ:
- Канал приватный, без публичного адреса. Подписчики канала никого пригласить не могут,
  приглашает только бот (он админ с правами «приглашать» и «банить», больше ничего).
- После оплаты бот делает личную ссылку с заявкой на вступление. Когда по ней приходит заявка,
  бот одобряет её только если заявку подал тот, кто оплатил. Пересланная другу ссылка не сработает.
- Оплата встроенная: Telegram Stars (валюта XTR), без сторонних платёжек.
- Раз в час бот убирает из канала тех, у кого закончилась подписка.

Запуск: заполнить .env (BOT_TOKEN, CHANNEL_ID), затем `python bot_telegram.py`.
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (CallbackQuery, ChatJoinRequest, InlineKeyboardButton,
                           InlineKeyboardMarkup, LabeledPrice, Message, PreCheckoutQuery)

from stars_core import PRODUCTS, PaymentError, Store

HERE = Path(__file__).parent


def load_env(path: Path) -> None:
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


load_env(HERE / ".env")
BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = int(os.environ["CHANNEL_ID"])
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0"))   # кто может делать возврат звёзд
STATE = HERE / "state.json"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
store = Store.load(STATE.read_text()) if STATE.exists() else Store()


def save() -> None:
    STATE.write_text(store.dump())


def tariffs_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{p.days} дней · {p.stars} ⭐", callback_data=f"buy:{p.code}")]
        for p in PRODUCTS.values()
    ])


async def send_invoice(chat_id: int, code: str):
    p = PRODUCTS[code]
    await bot.send_invoice(
        chat_id=chat_id,
        title=p.title,
        description=f"Доступ в приватный канал на {p.days} дней. Оплата звёздами Telegram.",
        payload=f"buy:{p.code}",
        currency="XTR",                       # встроенная оплата Telegram Stars
        prices=[LabeledPrice(label=p.title, amount=p.stars)],
    )


@dp.message(CommandStart())
async def start(m: Message):
    parts = (m.text or "").split(maxsplit=1)
    arg = parts[1] if len(parts) > 1 else ""
    if arg.startswith("buy_") and arg[4:] in PRODUCTS:
        return await send_invoice(m.chat.id, arg[4:])
    await m.answer(
        "Это вход в приватный канал «Закрытый клуб».\n"
        "Оплата звёздами Telegram, доступ откроется сразу после оплаты.\n\n"
        "Выберите срок:",
        reply_markup=tariffs_kb(),
    )


@dp.callback_query(F.data.startswith("buy:"))
async def buy(cq: CallbackQuery):
    code = cq.data[4:]
    if code in PRODUCTS:
        await send_invoice(cq.from_user.id, code)
    await cq.answer()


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
    save()
    link = await bot.create_chat_invite_link(
        CHANNEL_ID,
        creates_join_request=True,                        # вход только через одобрение ботом
        expire_date=datetime.now() + timedelta(days=2),
        name=f"u{m.from_user.id}",
    )
    await m.answer(
        f"Оплата прошла, доступ до {access.until:%d.%m.%Y}.\n\n"
        f"Нажмите, чтобы войти в канал:\n{link.invite_link}\n\n"
        "Ссылка личная: бот впустит только вас."
    )


@dp.chat_join_request(F.chat.id == CHANNEL_ID)
async def join_request(r: ChatJoinRequest):
    if store.can_join(r.from_user.id, datetime.now()):
        await r.approve()
    else:
        await r.decline()
        try:
            await bot.send_message(r.from_user.id, "Доступа нет. Оплатите подписку:", reply_markup=tariffs_kb())
        except Exception:
            pass


@dp.message(Command("status"))
async def status(m: Message):
    a = store.members.get(m.from_user.id)
    if a and a.until > datetime.now():
        await m.answer(f"Подписка активна до {a.until:%d.%m.%Y %H:%M}.")
    else:
        await m.answer("Подписки нет.", reply_markup=tariffs_kb())


@dp.message(Command("refund"))
async def refund(m: Message):
    """Только для админа: /refund <user_id> — вернуть звёзды за последний платёж и убрать из канала."""
    if not ADMIN_ID or m.from_user.id != ADMIN_ID:
        return
    parts = (m.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await m.answer("Формат: /refund <user_id>")
    uid = int(parts[1])
    charge = store.last_charge.get(uid)
    if not charge:
        return await m.answer("Платежей этого пользователя нет.")
    await bot.refund_star_payment(uid, charge)
    store.refund(uid)
    save()
    await kick(uid)
    await m.answer("Звёзды возвращены, доступ закрыт.")


async def kick(uid: int):
    try:
        await bot.ban_chat_member(CHANNEL_ID, uid)
        await bot.unban_chat_member(CHANNEL_ID, uid)   # бан нужен только чтобы выгнать
    except Exception as e:
        logging.warning("kick %s: %s", uid, e)


async def expiry_loop():
    while True:
        gone = store.expired(datetime.now())
        if gone:
            save()
        for uid in gone:
            await kick(uid)
            try:
                await bot.send_message(uid, "Подписка закончилась. Продлить:", reply_markup=tariffs_kb())
            except Exception:
                pass
        await asyncio.sleep(3600)


async def main():
    logging.basicConfig(level=logging.INFO)
    asyncio.create_task(expiry_loop())
    await dp.start_polling(bot, allowed_updates=["message", "callback_query", "pre_checkout_query", "chat_join_request"])


if __name__ == "__main__":
    asyncio.run(main())
