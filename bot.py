
import asyncio
import json
import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from dotenv import load_dotenv

# Environment variables
load_dotenv()

TOKEN = (
    os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
)

ADMIN_ID_RAW = os.getenv("ADMIN_ID", "").strip()
SUPPORT = os.getenv("SUPPORT_USERNAME", "")

if not TOKEN:
    raise RuntimeError("BOT_TOKEN is missing")

if not ADMIN_ID_RAW.isdigit():
    raise RuntimeError("ADMIN_ID must be a numeric Telegram user ID")

ADMIN_ID = int(ADMIN_ID_RAW)

# Bot setup
bot = Bot(token=TOKEN)
dp = Dispatcher()

logging.basicConfig(level=logging.INFO)


# Product catalogue
def load_products():
    try:
        with open("products.json", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, list):
            raise ValueError("products.json must contain a list")

        return data

    except FileNotFoundError:
        logging.warning("products.json not found")
        return []


# Main menu
def home_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="🛍 View Products",
                callback_data="products"
            )
        ],
        [
            InlineKeyboardButton(
                text="💬 Support",
                callback_data="support"
            )
        ],
        [
            InlineKeyboardButton(
                text="ℹ️ About Us",
                callback_data="about"
            )
        ]
    ])


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="⬅️ Main Menu",
                callback_data="home"
            )
        ]
    ])


# Start command
@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "👋 Welcome to Our Store!\n\n"
        "Browse our product catalogue and contact "
        "our team for product enquiries.",
        reply_markup=home_keyboard()
    )


# Home menu
@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery):
    await callback.message.edit_text(
        "👋 Welcome to Our Store!\n\nSelect an option:",
        reply_markup=home_keyboard()
    )
    await callback.answer()


# Product catalogue
@dp.callback_query(F.data == "products")
async def products(callback: CallbackQuery):
    items = load_products()

    if not items:
        await callback.message.edit_text(
            "No products are available right now.",
            reply_markup=back_keyboard()
        )
        await callback.answer()
        return

    buttons = []

    for product in items:
        if int(product.get("stock", 0)) <= 0:
            continue

        buttons.append([
            InlineKeyboardButton(
                text=product["name"],
                callback_data=f"product:{product['id']}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            text="⬅️ Main Menu",
            callback_data="home"
        )
    ])

    await callback.message.edit_text(
        "🛍 PRODUCT CATALOGUE\n\nSelect a product:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=buttons
        )
    )

    await callback.answer()


# Product details
@dp.callback_query(F.data.startswith("product:"))
async def product_details(callback: CallbackQuery):
    product_id = callback.data.split(":", 1)[1]

    product = next(
        (
            p for p in load_products()
            if str(p.get("id")) == product_id
        ),
        None
    )

    if not product or int(product.get("stock", 0)) <= 0:
        await callback.answer(
            "Product unavailable.",
            show_alert=True
        )
        return

    caption = (
        f"🛍 {product['name']}\n\n"
        f"{product.get('description', '')}\n\n"
        f"Price: ${float(product['price']):.2f}\n"
        f"Stock: {product['stock']}"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="📩 Ask About This Product",
                callback_data=f"enquire:{product_id}"
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Products",
                callback_data="products"
            )
        ]
    ])

    image_url = product.get("image", "").strip()

    if image_url.startswith(("https://", "http://")):
        await callback.message.answer_photo(
            image_url,
            caption=caption,
            reply_markup=keyboard
        )
    else:
        await callback.message.answer(
            caption,
            reply_markup=keyboard
        )

    await callback.answer()


# Product enquiry
@dp.callback_query(F.data.startswith("enquire:"))
async def enquire(callback: CallbackQuery):
    product_id = callback.data.split(":", 1)[1]

    product = next(
        (
            p for p in load_products()
            if str(p.get("id")) == product_id
        ),
        None
    )

    if not product:
        await callback.answer("Product not found.", show_alert=True)
        return

    customer = callback.from_user

    username = (
        f"@{customer.username}"
        if customer.username else "No username"
    )

    await bot.send_message(
        ADMIN_ID,
        "📩 NEW PRODUCT ENQUIRY\n\n"
        f"Product: {product['name']}\n"
        f"Customer: {customer.full_name}\n"
        f"Username: {username}\n"
        f"Customer ID: {customer.id}"
    )

    await callback.message.answer(
        "✅ Your product enquiry has been sent!\n\n"
        "Our team will contact you."
    )

    await callback.answer()


# Support
@dp.callback_query(F.data == "support")
async def support(callback: CallbackQuery):
    text = "💬 Please contact our support team."

    if SUPPORT:
        text += f"\n\nSupport: {SUPPORT}"

    await callback.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )

    await callback.answer()


# About
@dp.callback_query(F.data == "about")
async def about(callback: CallbackQuery):
    await callback.message.edit_text(
        "ℹ️ ABOUT OUR STORE\n\n"
        "Welcome to our online store!\n"
        "Browse our catalogue to discover available products.",
        reply_markup=back_keyboard()
    )

    await callback.answer()


# Admin
@dp.message(Command("admin"))
async def admin(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("Access denied.")
        return

    await message.answer(
        "👑 ADMIN PANEL\n\n"
        "Your bot is running successfully."
    )


# Startup
async def main():
    print("Starting Telegram Store Bot...")

    try:
        me = await bot.get_me()
        print(f"Connected: @{me.username}")

        await dp.start_polling(bot)

    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
