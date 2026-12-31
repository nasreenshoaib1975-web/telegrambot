
import asyncio
import logging
import os
import sqlite3

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_RAW = os.getenv("ADMIN_ID", "").strip()
SUPPORT = os.getenv("SUPPORT_USERNAME", "")

if not TOKEN:
    raise RuntimeError("BOT_TOKEN is missing")

if not ADMIN_RAW.isdigit():
    raise RuntimeError("ADMIN_ID must be numeric")

ADMIN_ID = int(ADMIN_RAW)

bot = Bot(token=TOKEN)
dp = Dispatcher()

logging.basicConfig(level=logging.INFO)

DB = "store.db"
pending = {}


# ---------------- DATABASE ----------------

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                price REAL NOT NULL,
                stock INTEGER DEFAULT 0,
                image TEXT DEFAULT '',
                FOREIGN KEY(category_id)
                REFERENCES categories(id) ON DELETE CASCADE
            )
        """)

        # Migration: allow NULL stock in existing databases
        columns = con.execute(
            "PRAGMA table_info(products)"
        ).fetchall()

        stock_column = next(
            (c for c in columns if c["name"] == "stock"),
            None
        )

        if stock_column and stock_column["notnull"]:
            con.execute("""
                CREATE TABLE products_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    price REAL NOT NULL,
                    stock INTEGER DEFAULT 0,
                    image TEXT DEFAULT '',
                    FOREIGN KEY(category_id)
                    REFERENCES categories(id) ON DELETE CASCADE
                )
            """)

            con.execute("""
                INSERT INTO products_new
                (id, category_id, name, description, price, stock, image)
                SELECT id, category_id, name, description, price, stock, image
                FROM products
            """)

            con.execute("DROP TABLE products")
            con.execute("ALTER TABLE products_new RENAME TO products")


def categories():
    with db() as con:
        return con.execute(
            "SELECT * FROM categories ORDER BY id"
        ).fetchall()


def products(category_id=None):
    with db() as con:
        if category_id is None:
            return con.execute(
                "SELECT * FROM products ORDER BY id"
            ).fetchall()

        return con.execute(
            "SELECT * FROM products WHERE category_id=? ORDER BY id",
            (category_id,)
        ).fetchall()


def get_product(pid):
    with db() as con:
        return con.execute(
            "SELECT * FROM products WHERE id=?",
            (pid,)
        ).fetchone()


def is_admin(uid):
    return uid == ADMIN_ID


# ---------------- KEYBOARDS ----------------

def home_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 SHOP", callback_data="shop")],
        [InlineKeyboardButton(text="💬 Support", callback_data="support")],
        [InlineKeyboardButton(text="ℹ️ About Us", callback_data="about")]
    ])


def back_home():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Main Menu", callback_data="home")]
    ])


def admin_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Category", callback_data="addcat")],
        [InlineKeyboardButton(text="✏️ Edit Category", callback_data="editcat")],
        [InlineKeyboardButton(text="🗑 Delete Category", callback_data="deletecat")],
        [InlineKeyboardButton(text="➕ Add Product", callback_data="addprod")],
        [InlineKeyboardButton(text="✏️ Edit Product", callback_data="editprod")],
        [InlineKeyboardButton(text="🗑 Delete Product", callback_data="deleteprod")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="home")]
    ])


def category_keyboard(action):
    rows = []

    for cat in categories():
        rows.append([
            InlineKeyboardButton(
                text=f"📁 {cat['name']}",
                callback_data=f"{action}:{cat['id']}"
            )
        ])

    rows.append([
        InlineKeyboardButton(text="⬅️ Admin Panel", callback_data="admin")
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def product_keyboard(cid):
    rows = []

    for p in products(cid):
        # NULL stock means unspecified stock, so show product.
        # Zero stock means unavailable, so hide product.
        if p["stock"] is None or p["stock"] > 0:
            rows.append([
                InlineKeyboardButton(
                    text=p["name"],
                    callback_data=f"product:{p['id']}"
                )
            ])

    rows.append([
        InlineKeyboardButton(text="⬅️ Categories", callback_data="shop")
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---------------- CUSTOMER START ----------------

@dp.message(CommandStart())
async def start(message: Message):
    pending.pop(message.from_user.id, None)

    await message.answer(
        "👋 WELCOME TO OUR STORE!\n\n"
        "Explore our products and find what you need.",
        reply_markup=home_keyboard()
    )


@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    pending.pop(call.from_user.id, None)

    await call.message.edit_text(
        "👋 WELCOME TO OUR STORE!\n\nSelect an option:",
        reply_markup=home_keyboard()
    )
    await call.answer()


# ---------------- SHOP ----------------

@dp.callback_query(F.data == "shop")
async def shop(call: CallbackQuery):
    if not categories():
        await call.message.edit_text(
            "No categories available yet.",
            reply_markup=back_home()
        )
    else:
        await call.message.edit_text(
            "🛍 SHOP\n\nSelect a category:",
            reply_markup=category_keyboard("cat")
        )

    await call.answer()


@dp.callback_query(F.data.startswith("cat:"))
async def show_category(call: CallbackQuery):
    cid = int(call.data.split(":")[1])

    with db() as con:
        cat = con.execute(
            "SELECT * FROM categories WHERE id=?",
            (cid,)
        ).fetchone()

    if not cat:
        await call.answer("Category not found.", show_alert=True)
        return

    await call.message.edit_text(
        f"📁 {cat['name']}\n\nSelect a product:",
        reply_markup=product_keyboard(cid)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("product:"))
async def product_details(call: CallbackQuery):
    pid = int(call.data.split(":")[1])
    p = get_product(pid)

    if not p or (p["stock"] is not None and p["stock"] <= 0):
        await call.answer("Product unavailable.", show_alert=True)
        return

    caption = (
        f"🛍 {p['name']}\n\n"
        f"{p['description']}\n\n"
        f"💰 Price: ${p['price']:.2f}"
    )

    # Show stock only if admin entered a quantity
    if p["stock"] is not None:
        caption += f"\n📦 Stock: {p['stock']}"

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📩 Ask About This Product",
            callback_data=f"enquire:{pid}"
        )],
        [InlineKeyboardButton(
            text="⬅️ Products",
            callback_data=f"cat:{p['category_id']}"
        )]
    ])

    if p["image"]:
        await call.message.answer_photo(
            p["image"],
            caption=caption,
            reply_markup=keyboard
        )
    else:
        await call.message.answer(
            caption,
            reply_markup=keyboard
        )

    await call.answer()


# ---------------- ENQUIRY ----------------

@dp.callback_query(F.data.startswith("enquire:"))
async def enquire(call: CallbackQuery):
    pid = int(call.data.split(":")[1])
    p = get_product(pid)

    if not p:
        await call.answer("Product not found.", show_alert=True)
        return

    user = call.from_user
    username = f"@{user.username}" if user.username else "No username"

    await bot.send_message(
        ADMIN_ID,
        "📩 NEW PRODUCT ENQUIRY\n\n"
        f"Product: {p['name']}\n"
        f"Customer: {user.full_name}\n"
        f"Username: {username}\n"
        f"Customer ID: {user.id}"
    )

    await call.message.answer("✅ Your enquiry has been sent!")
    await call.answer()


# ---------------- SUPPORT & ABOUT ----------------

@dp.callback_query(F.data == "support")
async def support(call: CallbackQuery):
    text = "💬 Contact our support team."

    if SUPPORT:
        text += f"\n\nSupport: {SUPPORT}"

    await call.message.edit_text(text, reply_markup=back_home())
    await call.answer()


@dp.callback_query(F.data == "about")
async def about(call: CallbackQuery):
    await call.message.edit_text(
        "ℹ️ ABOUT OUR STORE\n\nWelcome to our online store!",
        reply_markup=back_home()
    )
    await call.answer()


# ---------------- ADMIN PANEL ----------------

@dp.message(Command("admin"))
async def admin(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("Access denied.")
        return

    pending.pop(message.from_user.id, None)

    await message.answer(
        "👑 ADMIN PANEL\n\nManage your store:",
        reply_markup=admin_keyboard()
    )


@dp.callback_query(F.data == "admin")
async def admin_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Access denied.", show_alert=True)
        return

    pending.pop(call.from_user.id, None)

    await call.message.edit_text(
        "👑 ADMIN PANEL",
        reply_markup=admin_keyboard()
    )
    await call.answer()


# ---------------- ADD CATEGORY ----------------

@dp.callback_query(F.data == "addcat")
async def add_category(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    pending[call.from_user.id] = {"step": "category_name"}

    await call.message.answer("Enter the new category name:")
    await call.answer()


# ---------------- EDIT CATEGORY ----------------

@dp.callback_query(F.data == "editcat")
async def edit_category_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    if not categories():
        await call.answer("No categories found.", show_alert=True)
        return

    await call.message.answer(
        "Select category to rename:",
        reply_markup=category_keyboard("renamecat")
    )
    await call.answer()


@dp.callback_query(F.data.startswith("renamecat:"))
async def rename_category(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    cid = int(call.data.split(":")[1])

    pending[call.from_user.id] = {
        "step": "rename_category",
        "id": cid
    }

    await call.message.answer("Enter the new category name:")
    await call.answer()


# ---------------- DELETE CATEGORY ----------------

@dp.callback_query(F.data == "deletecat")
async def delete_category_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    if not categories():
        await call.answer("No categories found.", show_alert=True)
        return

    await call.message.answer(
        "⚠️ Select category to delete. Its products will also be deleted:",
        reply_markup=category_keyboard("delcat")
    )
    await call.answer()


@dp.callback_query(F.data.startswith("delcat:"))
async def delete_category(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    cid = int(call.data.split(":")[1])

    with db() as con:
        con.execute("DELETE FROM categories WHERE id=?", (cid,))

    await call.message.answer("✅ Category and its products deleted.")
    await call.answer()


# ---------------- ADD PRODUCT ----------------

@dp.callback_query(F.data == "addprod")
async def add_product(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    if not categories():
        await call.answer("Create a category first.", show_alert=True)
        return

    await call.message.answer(
        "Select product category:",
        reply_markup=category_keyboard("pickcat")
    )
    await call.answer()


@dp.callback_query(F.data.startswith("pickcat:"))
async def pick_category(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    cid = int(call.data.split(":")[1])

    pending[call.from_user.id] = {
        "step": "product_name",
        "category_id": cid
    }

    await call.message.answer("Enter product name:")
    await call.answer()


# ---------------- EDIT PRODUCT ----------------

@dp.callback_query(F.data == "editprod")
async def edit_product_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    rows = products()

    if not rows:
        await call.answer("No products found.", show_alert=True)
        return

    keyboard = [
        [InlineKeyboardButton(
            text=p["name"],
            callback_data=f"eprod:{p['id']}"
        )]
        for p in rows
    ]

    keyboard.append([
        InlineKeyboardButton(text="⬅️ Admin Panel", callback_data="admin")
    ])

    await call.message.answer(
        "Select product to edit:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("eprod:"))
async def edit_product_options(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    pid = int(call.data.split(":")[1])
    p = get_product(pid)

    if not p:
        await call.answer("Product not found.", show_alert=True)
        return

    buttons = [
        [InlineKeyboardButton(text="✏️ Name", callback_data=f"epfield:{pid}:name")],
        [InlineKeyboardButton(text="📝 Description", callback_data=f"epfield:{pid}:description")],
        [InlineKeyboardButton(text="💰 Price", callback_data=f"epfield:{pid}:price")],
        [InlineKeyboardButton(text="📦 Stock", callback_data=f"epfield:{pid}:stock")],
        [InlineKeyboardButton(text="🖼 Image", callback_data=f"epfield:{pid}:image")],
        [InlineKeyboardButton(text="⬅️ Admin Panel", callback_data="admin")]
    ]

    await call.message.answer(
        f"Editing: {p['name']}\n\nSelect what to change:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("epfield:"))
async def edit_product_field(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    _, pid, field = call.data.split(":")

    prompts = {
        "name": "Enter new product name:",
        "description": "Enter new description:",
        "price": "Enter new price:",
        "stock": "Enter new stock quantity, or /skip to hide stock:",
        "image": "Send new product photo or type /skip to remove image."
    }

    if field not in prompts:
        await call.answer("Invalid field.", show_alert=True)
        return

    pending[call.from_user.id] = {
        "step": "edit_product",
        "id": int(pid),
        "field": field
    }

    await call.message.answer(prompts[field])
    await call.answer()


# ---------------- DELETE PRODUCT ----------------

@dp.callback_query(F.data == "deleteprod")
async def delete_product_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    rows = products()

    if not rows:
        await call.answer("No products found.", show_alert=True)
        return

    keyboard = [
        [InlineKeyboardButton(
            text=f"🗑 {p['name']}",
            callback_data=f"dprod:{p['id']}"
        )]
        for p in rows
    ]

    keyboard.append([
        InlineKeyboardButton(text="⬅️ Admin Panel", callback_data="admin")
    ])

    await call.message.answer(
        "Select product to delete:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("dprod:"))
async def delete_product(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return

    pid = int(call.data.split(":")[1])

    with db() as con:
        con.execute("DELETE FROM products WHERE id=?", (pid,))

    await call.message.answer("✅ Product deleted.")
    await call.answer()


# ---------------- CANCEL ----------------

@dp.message(Command("cancel"))
async def cancel(message: Message):
    if not is_admin(message.from_user.id):
        return

    pending.pop(message.from_user.id, None)

    await message.answer(
        "❌ Action cancelled.",
        reply_markup=admin_keyboard()
    )


# ---------------- ADMIN INPUT ----------------

@dp.message()
async def admin_input(message: Message):
    uid = message.from_user.id

    if not is_admin(uid) or uid not in pending:
        return

    task = pending[uid]
    step = task["step"]

    # ADD OR EDIT IMAGE
    if step == "product_image" or (
        step == "edit_product" and task["field"] == "image"
    ):

        if message.text and message.text.strip().lower() == "/skip":

            if step == "product_image":
                data = task["data"]

                with db() as con:
                    con.execute("""
                        INSERT INTO products
                        (category_id, name, description, price, stock, image)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (
                        data["category_id"],
                        data["name"],
                        data["description"],
                        data["price"],
                        data["stock"],
                        ""
                    ))

                pending.pop(uid, None)

                await message.answer(
                    "✅ Product added successfully without image!",
                    reply_markup=admin_keyboard()
                )

            else:
                with db() as con:
                    con.execute(
                        "UPDATE products SET image='' WHERE id=?",
                        (task["id"],)
                    )

                pending.pop(uid, None)

                await message.answer(
                    "✅ Product image removed!",
                    reply_markup=admin_keyboard()
                )

            return

        if not message.photo:
            await message.answer(
                "Please send a photo, or type /skip."
            )
            return

        image_id = message.photo[-1].file_id

        if step == "product_image":
            data = task["data"]

            with db() as con:
                con.execute("""
                    INSERT INTO products
                    (category_id, name, description, price, stock, image)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    data["category_id"],
                    data["name"],
                    data["description"],
                    data["price"],
                    data["stock"],
                    image_id
                ))

        else:
            with db() as con:
                con.execute(
                    "UPDATE products SET image=? WHERE id=?",
                    (image_id, task["id"])
                )

        pending.pop(uid, None)

        await message.answer(
            "✅ Product saved successfully!",
            reply_markup=admin_keyboard()
        )
        return

    if not message.text:
        await message.answer("Please send text.")
        return

    value = message.text.strip()

    # ADD CATEGORY
    if step == "category_name":
        with db() as con:
            con.execute(
                "INSERT INTO categories (name) VALUES (?)",
                (value,)
            )

        pending.pop(uid, None)

        await message.answer(
            "✅ Category created!",
            reply_markup=admin_keyboard()
        )

    # RENAME CATEGORY
    elif step == "rename_category":
        with db() as con:
            con.execute(
                "UPDATE categories SET name=? WHERE id=?",
                (value, task["id"])
            )

        pending.pop(uid, None)

        await message.answer(
            "✅ Category renamed!",
            reply_markup=admin_keyboard()
        )

    # PRODUCT NAME
    elif step == "product_name":
        task["data"] = {
            "category_id": task["category_id"],
            "name": value
        }
        task["step"] = "product_description"

        await message.answer("Enter product description:")

    # PRODUCT DESCRIPTION
    elif step == "product_description":
        task["data"]["description"] = value
        task["step"] = "product_price"

        await message.answer("Enter product price (e.g. 15.99):")

    # PRODUCT PRICE
    elif step == "product_price":
        try:
            price = float(value)

            if price < 0:
                raise ValueError

        except ValueError:
            await message.answer("Enter a valid positive price.")
            return

        task["data"]["price"] = price
        task["step"] = "product_stock"

        await message.answer(
            "Enter stock quantity, or type /skip to hide stock:"
        )

    # PRODUCT STOCK
    elif step == "product_stock":
        if value.lower() == "/skip":
            stock = None
        else:
            try:
                stock = int(value)

                if stock < 0:
                    raise ValueError

            except ValueError:
                await message.answer(
                    "Enter a valid stock number or type /skip."
                )
                return

        task["data"]["stock"] = stock
        task["step"] = "product_image"

        await message.answer(
            "📦 Stock saved!\n\n"
            "Send product image now, or type /skip."
        )

    # EDIT PRODUCT
    elif step == "edit_product":
        field = task["field"]

        if field == "stock":
            if value.lower() == "/skip":
                new_value = None
            else:
                try:
                    new_value = int(value)
                    if new_value < 0:
                        raise ValueError
                except ValueError:
                    await message.answer(
                        "Enter a valid stock number or type /skip."
                    )
                    return

        elif field == "price":
            try:
                new_value = float(value)
                if new_value < 0:
                    raise ValueError
            except ValueError:
                await message.answer("Enter a valid price.")
                return

        elif field in ("name", "description"):
            new_value = value

        else:
            await message.answer("Invalid field.")
            return

        with db() as con:
            con.execute(
                f"UPDATE products SET {field}=? WHERE id=?",
                (new_value, task["id"])
            )

        pending.pop(uid, None)

        await message.answer(
            "✅ Product updated successfully!",
            reply_markup=admin_keyboard()
        )


# ---------------- MAIN ----------------

async def main():
    init_db()

    print("Starting Dynamic Store Bot...")

    try:
        me = await bot.get_me()
        print(f"Connected: @{me.username}")

        await dp.start_polling(bot)

    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
