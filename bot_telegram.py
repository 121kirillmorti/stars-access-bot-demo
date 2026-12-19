"""Бот: оплата в Telegram Stars → вход в приватный канал по заявке.

Как устроен доступ:
- Канал приватный, без публичного адреса. Подписчики канала никого пригласить не могут,
  приглашает только бот (он админ с правами «приглашать» и «банить», больше ничего).
- После оплаты бот делает личную ссылку с заявкой на вступление. Когда по ней приходит заявка,
  бот одобряет её только если заявку подал тот, кто оплатил. Пересланная другу ссылка не сработает.
- Оплата встроенная: Telegram Stars (валюта XTR), без сторонних платёжек.
- Каждые 30 секунд бот убирает из канала тех, у кого закончилась подписка.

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

from stars_core import PRODUCTS, PaymentError, Store, set_test_price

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
TEST_PRICE = int(os.environ.get("TEST_PRICE", "0"))      # 1 = все тарифы по 1 звезде
TRIAL_MINUTES = int(os.environ.get("TRIAL_MINUTES", "0"))  # >0 включает бесплатный тест для админа
TRIAL_FOR_ALL = os.environ.get("TRIAL_FOR_ALL") == "1"     # тест доступен всем (временно)


def trial_allowed(uid: int) -> bool:
    if TRIAL_MINUTES <= 0:
        return False
    return TRIAL_FOR_ALL or bool(ADMIN_ID and uid == ADMIN_ID)


if TEST_PRICE:
    set_test_price(TEST_PRICE)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
store = Store.load(STATE.read_text()) if STATE.exists() else Store()


def save() -> None:
    STATE.write_text(store.dump())


def tariffs_kb(user_id: int = 0) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"{p.days} дней · {p.stars} ⭐", callback_data=f"buy:{p.code}")]
        for p in PRODUCTS.values()
    ]
    if trial_allowed(user_id):
        rows.append([InlineKeyboardButton(text=f"🧪 Тест бесплатно на {TRIAL_MINUTES} мин", callback_data="trial")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
        reply_markup=tariffs_kb(m.from_user.id),
    )


@dp.callback_query(F.data.startswith("buy:"))
async def buy(cq: CallbackQuery):
    code = cq.data[4:]
    if code in PRODUCTS:
        await send_invoice(cq.from_user.id, code)
    await cq.answer()


@dp.callback_query(F.data == "trial")
async def trial(cq: CallbackQuery):
    if not trial_allowed(cq.from_user.id):
        return await cq.answer("Недоступно", show_alert=True)
    access = store.grant_trial(cq.from_user.id, TRIAL_MINUTES, datetime.now())
    save()
    await cq.answer()
    await send_join_link(cq.from_user.id, f"Тестовый доступ до {access.until:%H:%M}. Потом бот уберёт вас из канала.")


async def send_join_link(uid: int, text: str):
    link = await bot.create_chat_invite_link(
        CHANNEL_ID,
        creates_join_request=True,                        # вход только через одобрение ботом
        expire_date=datetime.now() + timedelta(days=2),
        name=f"u{uid}",
    )
    await bot.send_message(uid, f"{text}\n\nНажмите, чтобы войти в канал:\n{link.invite_link}\n\nСсылка личная: бот впустит только вас.")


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
    await send_join_link(m.from_user.id, f"Оплата прошла, доступ до {access.until:%d.%m.%Y %H:%M}.")


@dp.chat_join_request(F.chat.id == CHANNEL_ID)
async def join_request(r: ChatJoinRequest):
    if store.can_join(r.from_user.id, datetime.now()):
        await r.approve()
    else:
        await r.decline()
        try:
            await bot.send_message(r.from_user.id, "Доступа нет. Оплатите подписку:", reply_markup=tariffs_kb(r.from_user.id))
        except Exception:
            pass


@dp.message(Command("status"))
async def status(m: Message):
    a = store.members.get(m.from_user.id)
    if a and a.until > datetime.now():
        await m.answer(f"Подписка активна до {a.until:%d.%m.%Y %H:%M}.")
    else:
        await m.answer("Подписки нет.", reply_markup=tariffs_kb(m.from_user.id))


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
                await bot.send_message(uid, "Подписка закончилась. Продлить:", reply_markup=tariffs_kb(uid))
            except Exception:
                pass
        await asyncio.sleep(30)   # проверка раз в 30 секунд, чтобы тест на минуты работал точно


async def main():
    logging.basicConfig(level=logging.INFO)
    asyncio.create_task(expiry_loop())
    await dp.start_polling(bot, allowed_updates=["message", "callback_query", "pre_checkout_query", "chat_join_request"])


if __name__ == "__main__":
    asyncio.run(main())
