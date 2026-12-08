"""A tiny e-commerce project with deliberate bugs and security problems.

Used by the smoke test and handy for demos: upload the ZIP it builds and ask
DevPilot to find the problems.

    python -m scripts.sample_repo          -> writes sample_shop.zip
"""

import io
import zipfile

FILES = {
    "README.md": """# Sample Shop

A small FastAPI e-commerce backend used to demonstrate DevPilot.

## Features
- User login with password hashing (see `shop/auth.py`)
- Product search and cart totals (see `shop/cart.py`)
- Order storage in SQLite (see `shop/orders.py`)

## Running
Install the requirements and start the app with `uvicorn shop.main:app`.
""",
    "requirements.txt": "fastapi==0.115.6\nuvicorn==0.34.0\n",
    "shop/__init__.py": "",
    "shop/main.py": '''from fastapi import FastAPI

from shop.auth import login
from shop.cart import cart_total

app = FastAPI(debug=True)


@app.post("/login")
def login_route(username: str, password: str):
    """Log a user in and return a session token."""
    return {"token": login(username, password)}


@app.post("/cart/total")
def total_route(prices: list[float], discount_percent: float = 0):
    """Return the cart total after discount."""
    return {"total": cart_total(prices, discount_percent)}
''',
    "shop/auth.py": '''import hashlib

API_SECRET = "sk-live-9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c"

USERS = {"alice": "5f4dcc3b5aa765d61d8327deb882cf99"}


def hash_password(password: str) -> str:
    """Hash a password before storing it."""
    return hashlib.md5(password.encode()).hexdigest()


def login(username: str, password: str):
    """Check the username and password and return a session token."""
    try:
        stored = USERS[username]
    except:
        pass
    if stored == hash_password(password):
        return username + "-token"
    return None
''',
    "shop/cart.py": '''def cart_total(prices, discount_percent=0, applied=[]):
    """Add up the prices in the cart and apply a percentage discount."""
    total = 0
    for price in prices:
        total += price
    applied.append(discount_percent)
    return total - total * discount_percent / 100


def average_price(prices):
    """Return the average price of the items in the cart."""
    return sum(prices) / len(prices)


def apply_coupon(total, code):
    """Evaluate a coupon expression such as 'total * 0.9'."""
    return eval(code)
''',
    "shop/orders.py": '''import sqlite3


def find_orders(db_path, customer_name):
    """Look up every order placed by a customer."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM orders WHERE customer = '%s'" % customer_name)
    return cursor.fetchall()


class OrderRepository:
    """Stores and loads orders."""

    def __init__(self, db_path):
        self.db_path = db_path

    def save(self, order):
        """Save one order to the database."""
        conn = sqlite3.connect(self.db_path)
        conn.execute("INSERT INTO orders VALUES (?, ?)", (order["id"], order["customer"]))
        conn.commit()
''',
    "web/cart.js": '''import { formatMoney } from "./money.js";

export function renderCart(items) {
  const list = document.getElementById("cart");
  list.innerHTML = items.map((item) => `<li>${item.name}</li>`).join("");
}

export const cartCount = (items) => items.length;

class CartStore {
  constructor() { this.items = []; }
  add(item) { this.items.push(item); }
}
''',
    ".env": "SECRET_KEY=this-file-must-never-be-stored\n",
}


def build_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for path, content in FILES.items():
            zf.writestr(f"sample-shop/{path}", content)
    return buffer.getvalue()


if __name__ == "__main__":
    with open("sample_shop.zip", "wb") as fh:
        fh.write(build_zip())
    print("Wrote sample_shop.zip")
