import asyncio
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

# --------------------------------------------------
# CONFIG
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
SUPPORT = os.getenv("SUPPORT_USERNAME", "").strip()

if not TOKEN or not ADMIN_ID:
    raise RuntimeError("BOT_TOKEN or ADMIN_ID missing in .env")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

DB = BASE_DIR / "orders.db"
PRODUCTS_FILE = BASE_DIR / "products.json"
COLLECTIONS_FILE = BASE_DIR / "collections.json"
PAYMENTS_FILE = BASE_DIR / "payments.json"


# --------------------------------------------------
# JSON HELPERS
# --------------------------------------------------

def read_json(path: Path, expected_type):
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise RuntimeError(f"Required file not found: {path.name}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"{path.name} has invalid JSON near line {exc.lineno}, "
            f"column {exc.colno}: {exc.msg}"
        )

    if not isinstance(data, expected_type):
        raise ValueError(f"{path.name} must contain {expected_type.__name__}")
    return data


def load_products():
    return read_json(PRODUCTS_FILE, list)


def load_collections():
    return read_json(COLLECTIONS_FILE, list)


def load_payments():
    return read_json(PAYMENTS_FILE, dict)


def get_product(product_id):
    return next(
        (
            p for p in load_products()
            if str(p.get("id")) == str(product_id)
            and p.get("active", True) is True
        ),
        None,
    )


def get_collection(collection_id):
    return next(
        (
            c for c in load_collections()
            if str(c.get("id")) == str(collection_id)
            and c.get("active", True) is True
        ),
        None,
    )


# --------------------------------------------------
# DATABASE
# --------------------------------------------------

def db():
    return sqlite3.connect(DB)


def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                product_id TEXT NOT NULL,
                product_name TEXT NOT NULL,
                price REAL NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                total REAL NOT NULL DEFAULT 0,
                coin TEXT DEFAULT '',
                status TEXT NOT NULL,
                proof_message_id INTEGER,
                proof_chat_id INTEGER,
                created_at TEXT NOT NULL
            )
        """)
        # Migrate databases created by earlier versions of this bot.
        columns = {row[1] for row in con.execute("PRAGMA table_info(orders)").fetchall()}
        if "quantity" not in columns:
            con.execute("ALTER TABLE orders ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1")
        if "total" not in columns:
            con.execute("ALTER TABLE orders ADD COLUMN total REAL NOT NULL DEFAULT 0")
            con.execute("UPDATE orders SET total = price WHERE total = 0")


def create_order(user_id, product, quantity):
    order_id = uuid.uuid4().hex[:10].upper()
    unit_price = float(product["price"])
    total = round(unit_price * quantity, 2)
    with db() as con:
        con.execute("""
            INSERT INTO orders (
                id, user_id, product_id, product_name, price, quantity, total, coin,
                status, proof_message_id, proof_chat_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order_id, user_id, str(product["id"]), str(product["name"]),
            unit_price, quantity, total, "", "selecting_payment", None, None,
            datetime.now(timezone.utc).isoformat(),
        ))
    return order_id


def get_order(order_id):
    with db() as con:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT * FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        return dict(row) if row else None


def update_order(
    order_id,
    status,
    coin=None,
    proof_message_id=None,
    proof_chat_id=None,
):
    with db() as con:
        if coin is not None:
            con.execute(
                "UPDATE orders SET status=?, coin=? WHERE id=?",
                (status, coin, order_id),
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
                (status, order_id),
            )


def user_orders(user_id):
    with db() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute("""
            SELECT * FROM orders
            WHERE user_id=?
            ORDER BY created_at DESC
            LIMIT 10
        """, (user_id,)).fetchall()
        return [dict(row) for row in rows]


# --------------------------------------------------
# KEYBOARDS
# --------------------------------------------------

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
            ),
        ],
        [InlineKeyboardButton(
            text="ℹ️ How to Order", callback_data="how"
        )],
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
            callback_data=f"buy:{product_id}",
        )],
        [InlineKeyboardButton(
            text="⬅️ Back to Products",
            callback_data="products",
        )],
    ])


def admin_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📋 Recent Orders", callback_data="admin_orders"
        )],
        [InlineKeyboardButton(
            text="🏠 Main Menu", callback_data="home"
        )],
    ])


# --------------------------------------------------
# START / HOME
# --------------------------------------------------

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Welcome to Our Store!\n\n"
        "Browse our collections and select your product.",
        reply_markup=home_keyboard(),
    )


@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.answer(
        "👋 Welcome to Our Store!\n\nSelect an option:",
        reply_markup=home_keyboard(),
    )
    await callback.answer()


# --------------------------------------------------
# COLLECTIONS
# --------------------------------------------------

@dp.callback_query(F.data == "products")
async def show_collections(callback: CallbackQuery):
    try:
        collections = load_collections()
    except Exception as exc:
        await callback.answer("Could not load collections.", show_alert=True)
        print(f"Collection loading error: {exc}")
        return

    buttons = []
    for collection in collections:
        if collection.get("active", True) is not True:
            continue

        collection_id = str(collection.get("id", "")).strip()
        name = str(collection.get("name", "Unnamed collection")).strip()
        if not collection_id:
            continue

        buttons.append([InlineKeyboardButton(
            text=f"📁 {name}",
            callback_data=f"collection:{collection_id}",
        )])

    buttons.append([InlineKeyboardButton(
        text="⬅️ Main Menu",
        callback_data="home",
    )])

    await callback.message.answer(
        "🛍 OUR COLLECTIONS\n\nSelect a collection:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("collection:"))
async def open_collection(callback: CallbackQuery):
    collection_id = callback.data.split(":", 1)[1]

    try:
        collection = get_collection(collection_id)
        items = load_products()
    except Exception as exc:
        print(f"Collection/product loading error: {exc}")
        await callback.answer("Could not load this collection.", show_alert=True)
        return

    if not collection:
        await callback.answer("Collection unavailable.", show_alert=True)
        return

    buttons = []
    for product in items:
        if str(product.get("collection_id")) != collection_id:
            continue
        if product.get("active", True) is not True:
            continue
        try:
            price = float(product["price"])
        except (ValueError, TypeError, KeyError):
            continue

        buttons.append([InlineKeyboardButton(
            text=f"🛍 {product['name']} - ${price:.2f}",
            callback_data=f"product:{product['id']}",
        )])

    if not buttons:
        description = "No products are currently available in this collection."
    else:
        description = "Select a product:"

    buttons.append([InlineKeyboardButton(
        text="⬅️ All Collections",
        callback_data="products",
    )])

    await callback.message.answer(
        f"📁 {collection['name']}\n\n"
        f"{collection.get('description', '')}\n\n"
        f"{description}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


# --------------------------------------------------
# PRODUCT DETAILS
# --------------------------------------------------

@dp.callback_query(F.data.startswith("product:"))
async def product_details(callback: CallbackQuery):
    product_id = callback.data.split(":", 1)[1]

    try:
        product = get_product(product_id)
    except Exception as exc:
        print(f"Product loading error: {exc}")
        await callback.answer("Could not load product.", show_alert=True)
        return

    if not product:
        await callback.answer("Product unavailable.", show_alert=True)
        return

    try:
        stock = int(product.get("stock", 0))
        price = float(product["price"])
    except (ValueError, TypeError, KeyError):
        await callback.answer("Product data is invalid.", show_alert=True)
        return

    caption = (
        f"🛍 {product['name']}\n\n"
        f"{product.get('description', '')}\n\n"
        f"💵 Price: ${price:.2f}\n"
        f"🚚 Delivery: {product.get('delivery_time', 'To be confirmed')}\n"
        f"📦 Available stock: {stock}"
        + ("\n⚠️ Out of stock — orders are still accepted; delivery may take longer." if stock <= 0 else "")
    )

    image = str(product.get("image", "")).strip()

    if image:
        try:
            await callback.message.answer_photo(
                photo=image,
                caption=caption,
                reply_markup=product_keyboard(product_id),
            )
        except Exception as exc:
            print(f"Product image error for {product_id}: {exc}")
            await callback.message.answer(
                caption + "\n\n⚠️ Product image could not be loaded.",
                reply_markup=product_keyboard(product_id),
            )
    else:
        await callback.message.answer(
            caption,
            reply_markup=product_keyboard(product_id),
        )

    await callback.answer()


# --------------------------------------------------
# BUY PRODUCT / CRYPTO PAYMENT
# --------------------------------------------------

class OrderState(StatesGroup):
    waiting_for_quantity = State()


@dp.callback_query(F.data.startswith("buy:"))
async def buy_product(callback: CallbackQuery, state: FSMContext):
    product_id = callback.data.split(":", 1)[1]
    try:
        product = get_product(product_id)
    except Exception as exc:
        print(f"Buy product error: {exc}")
        await callback.answer("Could not load product.", show_alert=True)
        return

    if not product:
        await callback.answer("Product is unavailable.", show_alert=True)
        return

    await state.clear()
    await state.set_state(OrderState.waiting_for_quantity)
    await state.update_data(product_id=product_id)
    await callback.message.answer(
        f"🛒 {product['name']}\n"
        f"Unit price: ${float(product['price']):.2f}\n"
        f"Available stock: {int(product.get('stock', 0))}\n\n"
        "How many units would you like to order?\n"
        "Send a quantity (for example: 3).\n\n"
        "You can order more than the available stock. If your quantity exceeds stock, delivery may take additional time."
    )
    await callback.answer()


@dp.message(OrderState.waiting_for_quantity)
async def receive_quantity(message: Message, state: FSMContext):
    raw_quantity = (message.text or "").strip()
    if not raw_quantity.isdigit():
        await message.answer("Please enter a valid whole number, for example: 3.")
        return

    quantity = int(raw_quantity)
    if quantity < 1:
        await message.answer("Quantity must be at least 1. Please try again.")
        return

    data = await state.get_data()
    product = get_product(data.get("product_id"))
    if not product:
        await state.clear()
        await message.answer("Sorry, this product is no longer available. Please select it again.")
        return

    stock = int(product.get("stock", 0))
    stock_shortage = max(quantity - stock, 0)

    unit_price = float(product["price"])
    subtotal = round(unit_price * quantity, 2)
    order_id = create_order(message.from_user.id, product, quantity)
    await state.clear()

    buttons = [
        [InlineKeyboardButton(text="USDT TRC20", callback_data=f"pay:{order_id}:USDT_TRC20")],
        [InlineKeyboardButton(text="USDT BEP20", callback_data=f"pay:{order_id}:USDT_BEP20")],
        [InlineKeyboardButton(text="Bitcoin (BTC)", callback_data=f"pay:{order_id}:BTC")],
        [InlineKeyboardButton(text="Ethereum (ETH)", callback_data=f"pay:{order_id}:ETH")],
        [InlineKeyboardButton(text="⬅️ Main Menu", callback_data="home")],
    ]

    await message.answer(
        "🧾 ORDER INVOICE\n\n"
        f"Order ID: {order_id}\n"
        f"Product: {product['name']}\n"
        f"Unit price: ${unit_price:.2f}\n"
        f"Quantity: {quantity}\n"
        f"Subtotal: ${subtotal:.2f} USD\n"
        "Extra fees: $0.00\n"
        "━━━━━━━━━━━━━━\n"
        f"TOTAL: ${subtotal:.2f} USD\n\n"
        + (
            f"⚠️ STOCK NOTICE\nYour requested quantity ({quantity}) is higher than our available stock ({stock}). "
            "Your order has been accepted, but delivery may take additional time while we arrange the remaining quantity.\n\n"
            if stock_shortage > 0 else ""
        )
        + "Select your payment method:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@dp.callback_query(F.data.startswith("pay:"))
async def payment(callback: CallbackQuery):
    try:
        _, order_id, coin = callback.data.split(":", 2)
    except ValueError:
        await callback.answer("Invalid payment selection.", show_alert=True)
        return

    order = get_order(order_id)

    if not order or order["user_id"] != callback.from_user.id:
        await callback.answer("Invalid order.", show_alert=True)
        return

    if order["status"] != "selecting_payment":
        await callback.answer("Payment has already been selected.", show_alert=True)
        return

    try:
        wallets = load_payments()
    except Exception as exc:
        print(f"Payment config error: {exc}")
        await callback.answer("Payment configuration error.", show_alert=True)
        return

    address = str(wallets.get(coin, "")).strip()
    if not address or address.startswith("YOUR_"):
        await callback.answer(
            "This payment method is not configured yet.",
            show_alert=True,
        )
        return

    update_order(order_id, "awaiting_proof", coin=coin)

    await callback.message.answer(
        f"💳 PAYMENT INSTRUCTIONS\n\n"
        f"Order ID: {order_id}\n"
        f"Quantity: {order.get('quantity', 1)}\n"
        f"Total: ${order.get('total', order['price']):.2f} USD\n"
        f"Coin: {coin}\n\n"
        f"Wallet address:\n<code>{address}</code>\n\n"
        "Send the exact payment amount after confirming the exchange rate "
        "and network.\n\n"
        "Then upload your transaction screenshot or receipt.\n"
        "Your order will remain pending until admin verification.",
        parse_mode="HTML",
    )
    await callback.answer()


# --------------------------------------------------
# GET TELEGRAM PHOTO FILE ID
# Send a photo with caption /getfileid as admin.
# --------------------------------------------------

@dp.message(
    F.photo,
    F.caption.startswith("/getfileid"),
    F.from_user.id == ADMIN_ID,
)
async def get_photo_file_id(message: Message):
    photo = message.photo[-1]
    await message.answer(
        "✅ TELEGRAM PHOTO FILE ID\n\n"
        f"<code>{photo.file_id}</code>\n\n"
        "Copy this value into the image field in products.json.",
        parse_mode="HTML",
    )


# --------------------------------------------------
# PAYMENT PROOF
# --------------------------------------------------

@dp.message(F.photo | F.document)
async def receive_proof(message: Message):
    if not message.from_user:
        return

    with db() as con:
        con.row_factory = sqlite3.Row
        row = con.execute("""
            SELECT * FROM orders
            WHERE user_id=? AND status='awaiting_proof'
            ORDER BY created_at DESC
            LIMIT 1
        """, (message.from_user.id,)).fetchone()

    if not row:
        return

    order = dict(row)
    current_product = get_product(order.get("product_id")) or {}
    current_stock = int(current_product.get("stock", 0))
    stock_shortage = max(int(order.get("quantity", 1)) - current_stock, 0)
    stock_admin_note = (
        f"\n⚠️ STOCK SHORTAGE: requested {order.get('quantity', 1)}, currently available {current_stock}. "
        f"Arrange {stock_shortage} additional unit(s); delivery may take longer."
        if stock_shortage > 0 else "\nStock check: sufficient at current listing."
    )

    update_order(
        order["id"],
        "proof_submitted",
        proof_message_id=message.message_id,
        proof_chat_id=message.chat.id,
    )

    try:
        await bot.copy_message(
            chat_id=ADMIN_ID,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )

        await bot.send_message(
            ADMIN_ID,
            f"🔔 NEW PAYMENT PROOF\n\n"
            f"Order: {order['id']}\n"
            f"Product: {order['product_name']}\n"
            f"Quantity: {order.get('quantity', 1)}\n"
            f"Unit price: ${order['price']:.2f}\n"
            f"Total: ${order.get('total', order['price']):.2f}\n"
            f"Coin: {order['coin']}\n"
            f"Customer ID: {order['user_id']}"
            f"{stock_admin_note}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Approve",
                        callback_data=f"approve:{order['id']}",
                    ),
                    InlineKeyboardButton(
                        text="❌ Reject",
                        callback_data=f"reject:{order['id']}",
                    ),
                ]
            ]),
        )

        await message.answer(
            "📩 Payment proof received!\n\n"
            "Your order is pending admin verification."
        )

    except Exception as exc:
        print(f"Could not notify admin about proof: {exc}")
        update_order(order["id"], "awaiting_proof")
        await message.answer(
            "Could not notify admin. Please contact support."
        )


# --------------------------------------------------
# ADMIN APPROVAL / REJECTION
# --------------------------------------------------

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

    current_product = get_product(order.get("product_id")) or {}
    current_stock = int(current_product.get("stock", 0))
    quantity = int(order.get("quantity", 1))
    stock_shortage = max(quantity - current_stock, 0)
    update_order(order_id, "paid")

    try:
        await bot.send_message(
            order["user_id"],
            f"✅ PAYMENT APPROVED\n\n"
            f"Order ID: {order_id}\n"
            "Your payment has been verified.\n"
            "Your product is now being prepared."
            + (
                f"\n\n⚠️ Stock notice: Your requested quantity ({quantity}) is higher than our current available stock ({current_stock}). "
                "Delivery may take additional time while we arrange the remaining quantity."
                if stock_shortage > 0 else ""
            ),
        )
    except Exception as exc:
        print(f"Could not notify customer for {order_id}: {exc}")

    await callback.message.answer(f"Payment approved for order {order_id}.")
    await callback.answer("Approved")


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

    try:
        await bot.send_message(
            order["user_id"],
            f"❌ Payment proof rejected.\n\n"
            f"Order ID: {order_id}\n"
            "Please contact support before sending another payment.",
        )
    except Exception as exc:
        print(f"Could not notify customer for {order_id}: {exc}")

    await callback.message.answer(f"Order {order_id} rejected.")
    await callback.answer("Rejected")


# --------------------------------------------------
# CUSTOMER ORDER HISTORY
# --------------------------------------------------

@dp.callback_query(F.data == "orders")
async def customer_orders(callback: CallbackQuery):
    rows = user_orders(callback.from_user.id)

    if not rows:
        text = "📦 You have no orders yet."
    else:
        text = "📦 YOUR RECENT ORDERS\n\n"
        for order in rows:
            text += (
                f"Order: {order['id']}\n"
                f"Product: {order['product_name']}\n"
                f"Quantity: {order.get('quantity', 1)}\n"
                f"Total: ${order.get('total', order['price']):.2f}\n"
                f"Status: {order['status'].replace('_', ' ').title()}\n\n"
            )

    await callback.message.answer(text, reply_markup=back_keyboard())
    await callback.answer()


# --------------------------------------------------
# SUPPORT / HOW TO ORDER
# --------------------------------------------------

@dp.callback_query(F.data == "support")
async def support(callback: CallbackQuery):
    text = "💬 Please contact our support team."
    if SUPPORT:
        username = SUPPORT.lstrip("@")
        text += f"\n\nSupport: @{username}"

    await callback.message.answer(text, reply_markup=back_keyboard())
    await callback.answer()


@dp.callback_query(F.data == "how")
async def how(callback: CallbackQuery):
    await callback.message.answer(
        "ℹ️ HOW TO ORDER\n\n"
        "1. Browse collections.\n"
        "2. Select your product.\n"
        "3. Enter the quantity you want.\n"
        "4. Review your invoice and total amount.\n"
        "5. Choose a cryptocurrency.\n"
        "6. Send payment to the displayed address.\n"
        "7. Upload payment proof and wait for admin verification.\n"
        "8. Receive your product after approval.",
        reply_markup=back_keyboard(),
    )
    await callback.answer()


# --------------------------------------------------
# ADMIN PANEL / ORDERS
# --------------------------------------------------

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
        "/cancel - Cancel delivery operation\n\n"
        "Product and collection data are managed in "
        "products.json and collections.json.",
        reply_markup=admin_keyboard(),
    )


@dp.callback_query(F.data == "admin_menu")
async def admin_menu_callback(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Access denied.", show_alert=True)
        return

    await callback.message.answer(
        "👑 ADMIN PANEL\n\n"
        "/orders - View recent orders\n"
        "/deliver ORDER_ID - Send product delivery\n"
        "/cancel - Cancel delivery operation",
        reply_markup=admin_keyboard(),
    )
    await callback.answer()


@dp.callback_query(F.data == "admin_orders")
async def admin_orders_callback(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Access denied.", show_alert=True)
        return

    rows = get_recent_orders()
    if not rows:
        await callback.message.answer("No orders yet.")
    else:
        for row in rows:
            await callback.message.answer(
                f"Order: {row['id']}\n"
                f"Customer: {row['user_id']}\n"
                f"Product: {row['product_name']}\n"
                f"Quantity: {row.get('quantity', 1)}\n"
                f"Total: ${row.get('total', row['price']):.2f}\n"
                f"Status: {row['status']}"
            )
    await callback.answer()


def get_recent_orders():
    with db() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM orders ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
        return [dict(row) for row in rows]


@dp.message(Command("orders"))
async def admin_orders(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    rows = get_recent_orders()
    if not rows:
        await message.answer("No orders yet.")
        return

    for row in rows:
        await message.answer(
            f"Order: {row['id']}\n"
            f"Customer: {row['user_id']}\n"
            f"Product: {row['product_name']}\n"
            f"Quantity: {row.get('quantity', 1)}\n"
            f"Total: ${row.get('total', row['price']):.2f}\n"
            f"Status: {row['status']}"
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
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await message.answer("Operation cancelled.")


@dp.message(DeliveryState.waiting_for_delivery)
async def send_delivery(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return

    data = await state.get_data()
    order_id = data.get("order_id")
    order = get_order(order_id)

    if not order or order["status"] != "paid":
        await state.clear()
        await message.answer("Order is no longer ready for delivery.")
        return

    try:
        await bot.copy_message(
            chat_id=order["user_id"],
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )
    except Exception as exc:
        print(f"Delivery failed for {order_id}: {exc}")
        await message.answer(
            "Delivery could not be sent. The order remains paid; try again."
        )
        return

    update_order(order_id, "delivered")
    await state.clear()

    await message.answer(
        f"✅ PRODUCT DELIVERED SUCCESSFULLY!\n\n"
        f"Customer has received the delivery.\n"
        f"Order: {order_id}\n"
        f"Quantity: {order.get('quantity', 1)}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="🏠 Back to Admin Menu",
                callback_data="admin_menu",
            )]
        ]),
    )


# --------------------------------------------------
# STARTUP
# --------------------------------------------------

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
