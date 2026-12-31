
import asyncio
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
SUPPORT = os.getenv("SUPPORT_USERNAME", "")

if not TOKEN or not ADMIN_ID:
    raise RuntimeError("BOT_TOKEN or ADMIN_ID missing in .env")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

DB = "orders.db"


# ---------------- DATABASE ----------------

def db():
    return sqlite3.connect(DB)


def init_db():
    with db() as con:
        con.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            user_id INTEGER,
            product_id TEXT,
            product_name TEXT,
            price REAL,
            coin TEXT,
            status TEXT,
            proof_message_id INTEGER,
            proof_chat_id INTEGER,
            created_at TEXT
        )
        """)


def create_order(user_id, product):
    order_id = uuid.uuid4().hex[:10].upper()
    with db() as con:
        con.execute("""
        INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order_id, user_id, product["id"],
            product["name"], float(product["price"]),
            "", "selecting_payment", None, None,
            datetime.now(timezone.utc).isoformat()
        ))
    return order_id


def get_order(order_id):
    with db() as con:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT * FROM orders WHERE id = ?",
            (order_id,)
        ).fetchone()
        return dict(row) if row else None


def update_order(order_id, status, coin=None,
                 proof_message_id=None, proof_chat_id=None):
    with db() as con:
        if coin is not None:
            con.execute(
                "UPDATE orders SET status=?, coin=? WHERE id=?",
                (status, coin, order_id)
            )
        elif proof_message_id is not None:
            con.execute("""
            UPDATE orders
            SET status=?, proof_message_id=?, proof_chat_id=?
            WHERE id=?
            """, (status, proof_message_id, proof_chat_id, order_id))
        else:
            con.execute(
                "UPDATE orders SET status=? WHERE id=?",
                (status, order_id)
            )


def user_orders(user_id):
    with db() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 10",
            (user_id,)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------- JSON DATA ----------------

def load_products():
    with open("products.json", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("products.json must contain a list")
    return data


def load_payments():
    with open("payments.json", encoding="utf-8") as f:
        return json.load(f)


# ---------------- KEYBOARDS ----------------

def home_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🛍 View Products", callback_data="products"
        )],
        [
            InlineKeyboardButton(
                text="📦 My Orders", callback_data="orders"
            ),
            InlineKeyboardButton(
                text="💬 Support", callback_data="support"
            )
        ],
        [InlineKeyboardButton(
            text="ℹ️ How to Order", callback_data="how"
        )]
    ])


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="⬅️ Main Menu", callback_data="home"
        )]
    ])


def product_keyboard(product_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🛒 Buy Now",
            callback_data=f"buy:{product_id}"
        )],
        [InlineKeyboardButton(
            text="⬅️ Products", callback_data="products"
        )]
    ])


# ---------------- START ----------------

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Welcome to Our Store!\n\n"
        "Browse our catalogue and select your product.",
        reply_markup=home_keyboard()
    )


# ---------------- MAIN MENU ----------------

@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text(
        "👋 Welcome to Our Store!\n\nSelect an option:",
        reply_markup=home_keyboard()
    )
    await callback.answer()


# ---------------- PRODUCT CATALOGUE ----------------

@dp.callback_query(F.data == "products")
async def products(callback: CallbackQuery):
    items = load_products()

    if not items:
        await callback.answer("No products available.", show_alert=True)
        return

    buttons = []

    for p in items:
        if int(p.get("stock", 0)) <= 0:
            continue

        buttons.append([
            InlineKeyboardButton(
                text=f"{p['name']} - ${float(p['price']):.2f}",
                callback_data=f"product:{p['id']}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(text="⬅️ Main Menu", callback_data="home")
    ])

    await callback.message.edit_text(
        "🛍 PRODUCT CATALOGUE\n\nSelect a product:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("product:"))
async def product_details(callback: CallbackQuery):
    product_id = callback.data.split(":", 1)[1]
    product = next(
        (p for p in load_products() if p["id"] == product_id),
        None
    )

    if not product or int(product.get("stock", 0)) <= 0:
        await callback.answer("Product unavailable.", show_alert=True)
        return

    caption = (
        f"🛍 {product['name']}\n\n"
        f"{product['description']}\n\n"
        f"💵 Price: ${float(product['price']):.2f}\n"
        f"🚚 Delivery: {product['delivery_time']}\n"
        f"📦 Stock: {product['stock']}"
    )

    image_url = product.get("image", "").strip()

    if image_url.startswith(("https://", "http://")):
        await callback.message.answer_photo(
            image_url,
            caption=caption,
            reply_markup=product_keyboard(product_id)
        )
    else:
        await callback.message.answer(
            caption,
            reply_markup=product_keyboard(product_id)
        )

    await callback.answer()


# ---------------- BUY PRODUCT ----------------

@dp.callback_query(F.data.startswith("buy:"))
async def buy_product(callback: CallbackQuery):
    product_id = callback.data.split(":", 1)[1]

    product = next(
        (p for p in load_products() if p["id"] == product_id),
        None
    )

    if not product or int(product.get("stock", 0)) <= 0:
        await callback.answer("Product out of stock.", show_alert=True)
        return

    order_id = create_order(callback.from_user.id, product)

    buttons = [
        [InlineKeyboardButton(
            text="USDT TRC20", callback_data=f"pay:{order_id}:USDT_TRC20"
        )],
        [InlineKeyboardButton(
            text="USDT BEP20", callback_data=f"pay:{order_id}:USDT_BEP20"
        )],
        [InlineKeyboardButton(
            text="Bitcoin (BTC)", callback_data=f"pay:{order_id}:BTC"
        )],
        [InlineKeyboardButton(
            text="Ethereum (ETH)", callback_data=f"pay:{order_id}:ETH"
        )]
    ]

    await callback.message.answer(
        f"✅ Order created!\n\n"
        f"Order ID: {order_id}\n"
        f"Product: {product['name']}\n"
        f"Amount: ${float(product['price']):.2f}\n\n"
        f"Select your payment method:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )

    await callback.answer()


# ---------------- CRYPTO PAYMENT ----------------

@dp.callback_query(F.data.startswith("pay:"))
async def payment(callback: CallbackQuery):
    _, order_id, coin = callback.data.split(":", 2)

    order = get_order(order_id)

    if not order or order["user_id"] != callback.from_user.id:
        await callback.answer("Invalid order.", show_alert=True)
        return

    if order["status"] != "selecting_payment":
        await callback.answer("Payment already selected.", show_alert=True)
        return

    wallets = load_payments()
    address = wallets.get(coin, "")

    if not address or address.startswith("YOUR_"):
        await callback.answer(
            "Payment method is not configured yet.",
            show_alert=True
        )
        return

    update_order(order_id, "awaiting_proof", coin=coin)

    await callback.message.answer(
        f"💳 PAYMENT INSTRUCTIONS\n\n"
        f"Order ID: {order_id}\n"
        f"Amount: ${order['price']:.2f} USD\n"
        f"Coin: {coin}\n\n"
        f"Wallet address:\n<code>{address}</code>\n\n"
        f"Send the exact payment amount after confirming the "
        f"exchange rate and network.\n\n"
        f"Then upload your transaction screenshot or receipt.\n"
        f"Your order will remain pending until admin verification.",
        parse_mode="HTML"
    )

    await callback.answer()


# ---------------- PAYMENT PROOF ----------------

@dp.message(F.photo | F.document)
async def receive_proof(message: Message):
    with db() as con:
        con.row_factory = sqlite3.Row
        row = con.execute("""
        SELECT * FROM orders
        WHERE user_id=? AND status='awaiting_proof'
        ORDER BY created_at DESC LIMIT 1
        """, (message.from_user.id,)).fetchone()

    if not row:
        return

    order = dict(row)

    update_order(
        order["id"],
        "proof_submitted",
        proof_message_id=message.message_id,
        proof_chat_id=message.chat.id
    )

    try:
        await bot.copy_message(
            chat_id=ADMIN_ID,
            from_chat_id=message.chat.id,
            message_id=message.message_id
        )

        await bot.send_message(
            ADMIN_ID,
            f"🔔 NEW PAYMENT PROOF\n\n"
            f"Order: {order['id']}\n"
            f"Product: {order['product_name']}\n"
            f"Amount: ${order['price']:.2f}\n"
            f"Coin: {order['coin']}\n"
            f"Customer ID: {order['user_id']}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Approve",
                        callback_data=f"approve:{order['id']}"
                    ),
                    InlineKeyboardButton(
                        text="❌ Reject",
                        callback_data=f"reject:{order['id']}"
                    )
                ]
            ])
        )

        await message.answer(
            "📩 Payment proof received!\n\n"
            "Your order is pending admin verification."
        )

    except Exception:
        update_order(order["id"], "awaiting_proof")
        await message.answer(
            "Could not notify admin. Please contact support."
        )


# ---------------- ADMIN APPROVAL ----------------

@dp.callback_query(F.data.startswith("approve:"))
async def approve(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Access denied.", show_alert=True)
        return

    order_id = callback.data.split(":", 1)[1]
    order = get_order(order_id)

    if not order or order["status"] != "proof_submitted":
        await callback.answer("Order is no longer pending.", show_alert=True)
        return

    update_order(order_id, "paid")

    await bot.send_message(
        order["user_id"],
        f"✅ PAYMENT APPROVED\n\n"
        f"Order ID: {order_id}\n"
        f"Your payment has been verified.\n"
        f"Your product is now being prepared."
    )

    await callback.message.answer(
        f"Payment approved for order {order_id}."
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("reject:"))
async def reject(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Access denied.", show_alert=True)
        return

    order_id = callback.data.split(":", 1)[1]
    order = get_order(order_id)

    if not order or order["status"] != "proof_submitted":
        await callback.answer("Order is no longer pending.", show_alert=True)
        return

    update_order(order_id, "rejected")

    await bot.send_message(
        order["user_id"],
        f"❌ Payment proof rejected.\n\n"
        f"Order ID: {order_id}\n"
        f"Please contact support before sending another payment."
    )

    await callback.message.answer(f"Order {order_id} rejected.")
    await callback.answer()


# ---------------- ORDER HISTORY ----------------

@dp.callback_query(F.data == "orders")
async def orders(callback: CallbackQuery):
    rows = user_orders(callback.from_user.id)

    if not rows:
        text = "📦 You have no orders yet."
    else:
        text = "📦 YOUR RECENT ORDERS\n\n"

        for order in rows:
            text += (
                f"Order: {order['id']}\n"
                f"Product: {order['product_name']}\n"
                f"Amount: ${order['price']:.2f}\n"
                f"Status: {order['status'].replace('_', ' ').title()}\n\n"
            )

    await callback.message.edit_text(text, reply_markup=back_keyboard())
    await callback.answer()


# ---------------- SUPPORT ----------------

@dp.callback_query(F.data == "support")
async def support(callback: CallbackQuery):
    text = "💬 Please contact our support team."

    if SUPPORT:
        text += f"\n\nSupport: {SUPPORT}"

    await callback.message.edit_text(text, reply_markup=back_keyboard())
    await callback.answer()


# ---------------- HOW TO ORDER ----------------

@dp.callback_query(F.data == "how")
async def how(callback: CallbackQuery):
    await callback.message.edit_text(
        "ℹ️ HOW TO ORDER\n\n"
        "1. Browse products.\n"
        "2. Select your product.\n"
        "3. Choose a cryptocurrency.\n"
        "4. Send payment to the displayed address.\n"
        "5. Upload payment proof.\n"
        "6. Wait for admin verification.\n"
        "7. Receive your product after approval.",
        reply_markup=back_keyboard()
    )
    await callback.answer()


# ---------------- ADMIN PANEL ----------------

class DeliveryState(StatesGroup):
    waiting_for_delivery = State()


@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ Access denied.")
        return

    await message.answer(
        "👑 ADMIN PANEL\n\n"
        "/orders - View recent orders\n"
        "/deliver ORDER_ID - Send product delivery\n"
        "/cancel - Cancel delivery operation"
    )


@dp.message(Command("orders"))
async def admin_orders(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    with db() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM orders ORDER BY created_at DESC LIMIT 20"
        ).fetchall()

    if not rows:
        await message.answer("No orders yet.")
        return

    for r in rows:
        await message.answer(
            f"Order: {r['id']}\n"
            f"Customer: {r['user_id']}\n"
            f"Product: {r['product_name']}\n"
            f"Amount: ${r['price']:.2f}\n"
            f"Status: {r['status']}"
        )


@dp.message(Command("deliver"))
async def begin_delivery(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split(maxsplit=1)

    if len(parts) != 2:
        await message.answer("Usage: /deliver ORDER_ID")
        return

    order_id = parts[1].strip().upper()
    order = get_order(order_id)

    if not order or order["status"] != "paid":
        await message.answer("Order not found or payment not approved.")
        return

    await state.set_state(DeliveryState.waiting_for_delivery)
    await state.update_data(order_id=order_id)

    await message.answer(
        f"Send the product or delivery message for order {order_id}.\n"
        "You can send text, a photo or a document.\n"
        "Use /cancel to stop."
    )


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Operation cancelled.")


@dp.message(DeliveryState.waiting_for_delivery)
async def send_delivery(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return

    data = await state.get_data()
    order_id = data["order_id"]
    order = get_order(order_id)

    if not order or order["status"] != "paid":
        await state.clear()
        await message.answer("Order is no longer ready for delivery.")
        return

    await bot.copy_message(
        chat_id=order["user_id"],
        from_chat_id=message.chat.id,
        message_id=message.message_id
    )

    update_order(order_id, "delivered")
    await state.clear()

    await message.answer(
        f"✅ Delivery sent successfully.\nOrder: {order_id}"
    )

    await message.answer(
    "✅ PRODUCT DELIVERED SUCCESSFULLY!\n\n"
    "Customer has received the product.",
    reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏠 Back to Admin Menu",
                    callback_data="admin_menu"
                )
            ]
        ]
    )
)


# ---------------- STARTUP ----------------

async def main():
    init_db()

    print("Starting Telegram Store Bot...")

    try:
        me = await bot.get_me()
        print(f"Connected: @{me.username}")
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())


