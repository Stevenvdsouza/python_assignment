"""SQLite schema, CRUD helpers, and repeatable sample-data seeding."""

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

if __package__:
    from .models import (
        Customer,
        Ingredient,
        MenuItem,
        Order,
        Restaurant,
        Review,
        Supplier,
    )
else:
    from models import (
        Customer,
        Ingredient,
        MenuItem,
        Order,
        Restaurant,
        Review,
        Supplier,
    )


DEFAULT_DATABASE_PATH = Path(__file__).parent / "data" / "restaurant_system.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS restaurants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    address TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS menu_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    price REAL NOT NULL CHECK (price >= 0),
    description TEXT NOT NULL DEFAULT '',
    available INTEGER NOT NULL DEFAULT 1 CHECK (available IN (0, 1)),
    UNIQUE (restaurant_id, name)
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS ingredients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    quantity REAL NOT NULL CHECK (quantity >= 0),
    unit TEXT NOT NULL,
    supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
    reorder_level REAL NOT NULL DEFAULT 0 CHECK (reorder_level >= 0)
);

CREATE TABLE IF NOT EXISTS recipes (
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE,
    ingredient_id INTEGER NOT NULL REFERENCES ingredients(id) ON DELETE CASCADE,
    quantity REAL NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (menu_item_id, ingredient_id)
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE RESTRICT,
    total_amount REAL NOT NULL DEFAULT 0 CHECK (total_amount >= 0),
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE RESTRICT,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price REAL NOT NULL CHECK (unit_price >= 0),
    UNIQUE (order_id, menu_item_id)
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    feedback TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (customer_id, restaurant_id, created_at, feedback)
);
"""

_COLUMNS = {
    "restaurants": {"name", "address", "phone", "email"},
    "menu_items": {
        "restaurant_id",
        "name",
        "price",
        "description",
        "available",
    },
    "customers": {"name", "phone", "email", "address"},
    "suppliers": {"name", "phone", "email", "address"},
    "ingredients": {"name", "quantity", "unit", "supplier_id", "reorder_level"},
    "orders": {"customer_id", "restaurant_id", "total_amount", "status", "created_at"},
    "order_items": {"order_id", "menu_item_id", "quantity", "unit_price"},
    "reviews": {
        "customer_id",
        "restaurant_id",
        "rating",
        "feedback",
        "created_at",
    },
}


def connect_database(
    database_path: str | Path = DEFAULT_DATABASE_PATH,
) -> sqlite3.Connection:
    """Open a database connection with foreign keys and row access enabled."""
    path = Path(database_path)
    if str(database_path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(database_path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    initialize_database(connection)
    return connection


def initialize_database(connection: sqlite3.Connection) -> None:
    """Create all system tables if they do not already exist."""
    connection.executescript(_SCHEMA)
    connection.commit()


def _record_data(record: Any) -> dict[str, Any]:
    """Convert a model dataclass or mapping into values suitable for storage."""
    if isinstance(record, dict):
        return dict(record)
    if hasattr(record, "__dataclass_fields__"):
        return {
            key: value
            for key, value in vars(record).items()
            if key != "id" and value is not None
        }
    raise TypeError("record must be a model dataclass or dictionary")


def _insert(
    connection: sqlite3.Connection,
    table: str,
    values: dict[str, Any],
    *,
    ignore: bool = False,
) -> int:
    """Insert one row and return its ID."""
    columns = list(values)
    placeholders = ", ".join("?" for _ in columns)
    verb = "INSERT OR IGNORE" if ignore else "INSERT"
    cursor = connection.execute(
        f"{verb} INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
        [values[column] for column in columns],
    )
    if cursor.rowcount > 0 and cursor.lastrowid:
        return int(cursor.lastrowid)
    key_column, key_value = _natural_key(table, values)
    row = connection.execute(
        f"SELECT id FROM {table} WHERE {key_column} = ?", (key_value,)
    ).fetchone()
    if row is None:
        raise sqlite3.IntegrityError(f"Could not retrieve inserted {table} row")
    return int(row["id"])


def _natural_key(table: str, values: dict[str, Any]) -> tuple[str, Any]:
    """Return a known natural key for an ignored, idempotent insert."""
    key_columns = {
        "restaurants": "name",
        "menu_items": "name",
        "customers": "phone",
        "suppliers": "name",
        "ingredients": "name",
    }
    key_column = key_columns.get(table)
    if key_column is None or key_column not in values:
        raise sqlite3.IntegrityError(f"Cannot identify existing {table} row")
    return key_column, values[key_column]


def _get(connection: sqlite3.Connection, table: str, row_id: int) -> dict | None:
    row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    return dict(row) if row is not None else None


def _list(
    connection: sqlite3.Connection,
    table: str,
    order_by: str = "id",
) -> list[dict]:
    rows = connection.execute(f"SELECT * FROM {table} ORDER BY {order_by}").fetchall()
    return [dict(row) for row in rows]


def _update(
    connection: sqlite3.Connection,
    table: str,
    row_id: int,
    fields: dict[str, Any],
) -> bool:
    if not fields:
        return False
    invalid_fields = set(fields) - _COLUMNS[table]
    if invalid_fields:
        raise ValueError(f"Invalid fields for {table}: {', '.join(sorted(invalid_fields))}")
    assignments = ", ".join(f"{column} = ?" for column in fields)
    cursor = connection.execute(
        f"UPDATE {table} SET {assignments} WHERE id = ?",
        [*fields.values(), row_id],
    )
    return cursor.rowcount > 0


def _delete(connection: sqlite3.Connection, table: str, row_id: int) -> bool:
    cursor = connection.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
    return cursor.rowcount > 0


def _create_simple(
    connection: sqlite3.Connection, table: str, record: Any
) -> int:
    return _insert(connection, table, _record_data(record))


def create_restaurant(connection: sqlite3.Connection, restaurant: Restaurant) -> int:
    """Add a restaurant and return its database ID."""
    return _create_simple(connection, "restaurants", restaurant)


def get_restaurant(connection: sqlite3.Connection, restaurant_id: int) -> dict | None:
    """Get one restaurant by ID."""
    return _get(connection, "restaurants", restaurant_id)


def list_restaurants(connection: sqlite3.Connection) -> list[dict]:
    """List restaurants alphabetically."""
    return _list(connection, "restaurants", "name")


def update_restaurant(
    connection: sqlite3.Connection, restaurant_id: int, **fields: Any
) -> bool:
    """Update selected restaurant fields."""
    return _update(connection, "restaurants", restaurant_id, fields)


def delete_restaurant(connection: sqlite3.Connection, restaurant_id: int) -> bool:
    """Delete a restaurant if its foreign-key relationships allow it."""
    return _delete(connection, "restaurants", restaurant_id)


def create_menu_item(connection: sqlite3.Connection, menu_item: MenuItem) -> int:
    """Add a menu item and return its database ID."""
    values = _record_data(menu_item)
    values["available"] = int(values.get("available", True))
    return _insert(connection, "menu_items", values)


def get_menu_item(connection: sqlite3.Connection, menu_item_id: int) -> dict | None:
    """Get one menu item by ID."""
    return _get(connection, "menu_items", menu_item_id)


def list_menu_items(
    connection: sqlite3.Connection, restaurant_id: int | None = None
) -> list[dict]:
    """List menu items, optionally limited to one restaurant."""
    if restaurant_id is None:
        return _list(connection, "menu_items", "restaurant_id, name")
    rows = connection.execute(
        "SELECT * FROM menu_items WHERE restaurant_id = ? ORDER BY name",
        (restaurant_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def update_menu_item(
    connection: sqlite3.Connection, menu_item_id: int, **fields: Any
) -> bool:
    """Update selected menu-item fields."""
    if "available" in fields:
        fields["available"] = int(fields["available"])
    return _update(connection, "menu_items", menu_item_id, fields)


def delete_menu_item(connection: sqlite3.Connection, menu_item_id: int) -> bool:
    """Delete a menu item that is not referenced by an order."""
    return _delete(connection, "menu_items", menu_item_id)


def create_customer(connection: sqlite3.Connection, customer: Customer) -> int:
    """Add a customer and return their database ID."""
    return _create_simple(connection, "customers", customer)


def get_customer(connection: sqlite3.Connection, customer_id: int) -> dict | None:
    """Get one customer by ID."""
    return _get(connection, "customers", customer_id)


def list_customers(connection: sqlite3.Connection) -> list[dict]:
    """List customers alphabetically."""
    return _list(connection, "customers", "name")


def update_customer(
    connection: sqlite3.Connection, customer_id: int, **fields: Any
) -> bool:
    """Update selected customer fields."""
    return _update(connection, "customers", customer_id, fields)


def delete_customer(connection: sqlite3.Connection, customer_id: int) -> bool:
    """Delete a customer if their foreign-key relationships allow it."""
    return _delete(connection, "customers", customer_id)


def create_supplier(connection: sqlite3.Connection, supplier: Supplier) -> int:
    """Add a supplier and return its database ID."""
    return _create_simple(connection, "suppliers", supplier)


def get_supplier(connection: sqlite3.Connection, supplier_id: int) -> dict | None:
    """Get one supplier by ID."""
    return _get(connection, "suppliers", supplier_id)


def list_suppliers(connection: sqlite3.Connection) -> list[dict]:
    """List suppliers alphabetically."""
    return _list(connection, "suppliers", "name")


def update_supplier(
    connection: sqlite3.Connection, supplier_id: int, **fields: Any
) -> bool:
    """Update selected supplier fields."""
    return _update(connection, "suppliers", supplier_id, fields)


def delete_supplier(connection: sqlite3.Connection, supplier_id: int) -> bool:
    """Delete a supplier and leave associated ingredients without a supplier."""
    return _delete(connection, "suppliers", supplier_id)


def create_ingredient(connection: sqlite3.Connection, ingredient: Ingredient) -> int:
    """Add an ingredient and return its database ID."""
    return _create_simple(connection, "ingredients", ingredient)


def get_ingredient(connection: sqlite3.Connection, ingredient_id: int) -> dict | None:
    """Get one ingredient by ID."""
    return _get(connection, "ingredients", ingredient_id)


def list_ingredients(connection: sqlite3.Connection) -> list[dict]:
    """List ingredients alphabetically."""
    return _list(connection, "ingredients", "name")


def update_ingredient(
    connection: sqlite3.Connection, ingredient_id: int, **fields: Any
) -> bool:
    """Update selected ingredient fields."""
    return _update(connection, "ingredients", ingredient_id, fields)


def delete_ingredient(connection: sqlite3.Connection, ingredient_id: int) -> bool:
    """Delete an ingredient not required by an existing recipe."""
    return _delete(connection, "ingredients", ingredient_id)


def create_recipe(
    connection: sqlite3.Connection,
    menu_item_id: int,
    ingredient_id: int,
    quantity: float,
) -> None:
    """Add an ingredient quantity to a menu item's recipe."""
    connection.execute(
        "INSERT INTO recipes (menu_item_id, ingredient_id, quantity) VALUES (?, ?, ?)",
        (menu_item_id, ingredient_id, quantity),
    )


def get_recipe(
    connection: sqlite3.Connection, menu_item_id: int, ingredient_id: int
) -> dict | None:
    """Get one recipe ingredient row by its composite key."""
    row = connection.execute(
        "SELECT * FROM recipes WHERE menu_item_id = ? AND ingredient_id = ?",
        (menu_item_id, ingredient_id),
    ).fetchone()
    return dict(row) if row is not None else None


def list_recipes(
    connection: sqlite3.Connection, menu_item_id: int | None = None
) -> list[dict]:
    """List recipe rows, optionally limited to a menu item."""
    if menu_item_id is None:
        rows = connection.execute(
            "SELECT * FROM recipes ORDER BY menu_item_id, ingredient_id"
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT * FROM recipes WHERE menu_item_id = ? ORDER BY ingredient_id",
            (menu_item_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def update_recipe(
    connection: sqlite3.Connection,
    menu_item_id: int,
    ingredient_id: int,
    quantity: float,
) -> bool:
    """Change the quantity of one recipe ingredient."""
    cursor = connection.execute(
        "UPDATE recipes SET quantity = ? WHERE menu_item_id = ? AND ingredient_id = ?",
        (quantity, menu_item_id, ingredient_id),
    )
    return cursor.rowcount > 0


def delete_recipe(
    connection: sqlite3.Connection, menu_item_id: int, ingredient_id: int
) -> bool:
    """Remove one ingredient from a menu item's recipe."""
    cursor = connection.execute(
        "DELETE FROM recipes WHERE menu_item_id = ? AND ingredient_id = ?",
        (menu_item_id, ingredient_id),
    )
    return cursor.rowcount > 0


def create_order(connection: sqlite3.Connection, order: Order) -> int:
    """Add an order and return its database ID."""
    values = _record_data(order)
    values.pop("items", None)
    values["created_at"] = _timestamp(values.get("created_at", datetime.now()))
    return _insert(connection, "orders", values)


def get_order(connection: sqlite3.Connection, order_id: int) -> dict | None:
    """Get one order by ID."""
    return _get(connection, "orders", order_id)


def list_orders(connection: sqlite3.Connection) -> list[dict]:
    """List orders from newest to oldest."""
    return _list(connection, "orders", "created_at DESC, id DESC")


def update_order(
    connection: sqlite3.Connection, order_id: int, **fields: Any
) -> bool:
    """Update selected order fields."""
    if "created_at" in fields:
        fields["created_at"] = _timestamp(fields["created_at"])
    return _update(connection, "orders", order_id, fields)


def delete_order(connection: sqlite3.Connection, order_id: int) -> bool:
    """Delete an order and its order lines."""
    return _delete(connection, "orders", order_id)


def create_order_item(
    connection: sqlite3.Connection,
    order_id: int,
    menu_item_id: int,
    quantity: int,
    unit_price: float,
) -> int:
    """Add an item line to an order and return its database ID."""
    return _insert(
        connection,
        "order_items",
        {
            "order_id": order_id,
            "menu_item_id": menu_item_id,
            "quantity": quantity,
            "unit_price": unit_price,
        },
    )


def get_order_item(connection: sqlite3.Connection, order_item_id: int) -> dict | None:
    """Get one order line by ID."""
    return _get(connection, "order_items", order_item_id)


def list_order_items(
    connection: sqlite3.Connection, order_id: int | None = None
) -> list[dict]:
    """List order lines, optionally limited to one order."""
    if order_id is None:
        return _list(connection, "order_items")
    rows = connection.execute(
        "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def update_order_item(
    connection: sqlite3.Connection, order_item_id: int, **fields: Any
) -> bool:
    """Update selected order-line fields."""
    return _update(connection, "order_items", order_item_id, fields)


def delete_order_item(connection: sqlite3.Connection, order_item_id: int) -> bool:
    """Delete one order line."""
    return _delete(connection, "order_items", order_item_id)


def create_review(connection: sqlite3.Connection, review: Review) -> int:
    """Add a review and return its database ID."""
    values = _record_data(review)
    values["created_at"] = _timestamp(values.get("created_at", datetime.now()))
    return _insert(connection, "reviews", values)


def get_review(connection: sqlite3.Connection, review_id: int) -> dict | None:
    """Get one review by ID."""
    return _get(connection, "reviews", review_id)


def list_reviews(
    connection: sqlite3.Connection, restaurant_id: int | None = None
) -> list[dict]:
    """List reviews, optionally limited to one restaurant."""
    if restaurant_id is None:
        return _list(connection, "reviews", "created_at DESC, id DESC")
    rows = connection.execute(
        "SELECT * FROM reviews WHERE restaurant_id = ? ORDER BY created_at DESC, id DESC",
        (restaurant_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def update_review(
    connection: sqlite3.Connection, review_id: int, **fields: Any
) -> bool:
    """Update selected review fields."""
    if "created_at" in fields:
        fields["created_at"] = _timestamp(fields["created_at"])
    return _update(connection, "reviews", review_id, fields)


def delete_review(connection: sqlite3.Connection, review_id: int) -> bool:
    """Delete one review."""
    return _delete(connection, "reviews", review_id)


def _timestamp(value: datetime | str) -> str:
    """Convert a datetime to ISO form while accepting existing ISO strings."""
    return value.isoformat() if isinstance(value, datetime) else value


def _seed_reviews() -> list[tuple[int, int, int, str, str]]:
    """Return deterministic review details spread across eight months."""
    feedback = [
        ("The paneer tikka was fresh and beautifully spiced.", 5),
        ("Masala dosa was crisp; delivery arrived a little late.", 4),
        ("The biryani was hot, fragrant, and generous.", 5),
        ("Burger was cold when it reached us.", 2),
        ("Excellent service and a lovely mango lassi.", 5),
        ("Food was tasty, though the order took too long.", 3),
        ("Stale bread and a missing side dish.", 1),
        ("Great thali with fresh vegetables.", 4),
        ("The pasta was creamy and cooked just right.", 5),
        ("Staff were polite and the meal was good.", 4),
        ("Soup was lukewarm, but the flavor was nice.", 3),
        ("Very fresh salad and quick service.", 5),
        ("Pizza had a soggy base and little topping.", 2),
        ("Loved the samosas; will order again.", 5),
        ("Reasonable portions and friendly staff.", 4),
        ("The curry was too salty and arrived late.", 2),
        ("Delicious noodles, served piping hot.", 5),
        ("A decent meal, but a bit overpriced.", 3),
        ("Rude service despite the food being fine.", 2),
        ("Fresh ingredients and excellent presentation.", 5),
        ("The wrap was filling and nicely seasoned.", 4),
        ("Order was wrong, but the team fixed it quickly.", 3),
        ("Stale fries spoiled an otherwise good burger.", 2),
        ("Wonderful dessert and prompt delivery.", 5),
        ("The dal was comforting and full of flavor.", 4),
        ("Undercooked rice and a long wait.", 1),
        ("Good coffee and a clean dining area.", 5),
        ("Fresh dosa, though chutney was missing.", 3),
        ("The grilled sandwich was crisp and tasty.", 4),
        ("Overcooked vegetables; not worth the price.", 2),
        ("Fantastic biryani and courteous service.", 5),
        ("Warm food, quick delivery, and good value.", 5),
        ("The soup tasted bland and arrived cold.", 2),
        ("Nice portions and very fresh paneer.", 4),
        ("A little late, but the pizza was excellent.", 4),
        ("Missing items and no update from the restaurant.", 1),
        ("Loved the lassi and the friendly staff.", 5),
        ("Well cooked meal with balanced spices.", 4),
        ("Clean, comfortable, and delicious food.", 5),
        ("The meal was okay, but service felt slow.", 3),
    ]
    return [
        (
            index % 10 + 1,
            index % 3 + 1,
            rating,
            comment,
            datetime(2025, 1 + (index % 8), 3 + (index * 3) % 25, 12, 0).isoformat(),
        )
        for index, (comment, rating) in enumerate(feedback)
    ]


def seed_sample_data(connection: sqlite3.Connection) -> None:
    """Insert the sample dataset once, safely allowing repeated calls."""
    restaurants = [
        Restaurant("Spice Route", "12 MG Road, Bengaluru", "9876500001", "hello@spiceroute.in"),
        Restaurant("Green Garden Cafe", "8 Park Street, Kolkata", "9876500002", "hello@greengarden.in"),
        Restaurant("Coastal Cravings", "4 Marine Drive, Kochi", "9876500003", "hello@coastalcravings.in"),
    ]
    suppliers = [
        Supplier("Fresh Fields Produce", "9876510001", "produce@example.in", "Bengaluru"),
        Supplier("Golden Grain Wholesale", "9876510002", "grains@example.in", "Kolkata"),
        Supplier("Dairy Daily", "9876510003", "dairy@example.in", "Kochi"),
        Supplier("Ocean Catch Foods", "9876510004", "seafood@example.in", "Kochi"),
    ]
    customers = [
        Customer("Aarav Sharma", "9876501001", "aarav@example.in", "Bengaluru"),
        Customer("Ananya Iyer", "9876501002", "ananya@example.in", "Chennai"),
        Customer("Rohan Mehta", "9876501003", "rohan@example.in", "Mumbai"),
        Customer("Diya Nair", "9876501004", "diya@example.in", "Kochi"),
        Customer("Kabir Das", "9876501005", "kabir@example.in", "Kolkata"),
        Customer("Mira Kapoor", "9876501006", "mira@example.in", "Delhi"),
        Customer("Ishaan Rao", "9876501007", "ishaan@example.in", "Hyderabad"),
        Customer("Sara Khan", "9876501008", "sara@example.in", "Pune"),
        Customer("Dev Patel", "9876501009", "dev@example.in", "Ahmedabad"),
        Customer("Tara Menon", "9876501010", "tara@example.in", "Thiruvananthapuram"),
    ]
    menu_names = [
        ("Paneer Tikka", 280, "Smoky paneer with house spices"),
        ("Masala Dosa", 180, "Crisp rice crepe with potato masala"),
        ("Veg Biryani", 240, "Fragrant rice with seasonal vegetables"),
        ("Classic Burger", 210, "Grilled patty with lettuce and tomato"),
        ("Mango Lassi", 130, "Chilled yogurt and mango drink"),
        ("Garden Thali", 320, "A balanced meal with dal, rice, and vegetables"),
        ("Tomato Soup", 150, "Fresh tomato soup with herbs"),
        ("Margherita Pizza", 350, "Tomato, mozzarella, and basil"),
    ]
    ingredient_names = [
        ("Paneer", 25, "kg", 3, 5),
        ("Rice", 80, "kg", 2, 15),
        ("Potato", 40, "kg", 1, 8),
        ("Tomato", 35, "kg", 1, 8),
        ("Onion", 30, "kg", 1, 6),
        ("Wheat flour", 45, "kg", 2, 10),
        ("Milk", 50, "litre", 3, 10),
        ("Yogurt", 25, "kg", 3, 5),
        ("Lettuce", 12, "kg", 1, 3),
        ("Mozzarella", 20, "kg", 3, 4),
        ("Basil", 4, "kg", 1, 1),
        ("Cooking oil", 40, "litre", 2, 8),
        ("Mixed vegetables", 35, "kg", 1, 7),
        ("Lentils", 30, "kg", 2, 6),
        ("Mango", 25, "kg", 1, 5),
    ]

    with connection:
        for restaurant in restaurants:
            _insert(connection, "restaurants", _record_data(restaurant), ignore=True)
        for supplier in suppliers:
            _insert(connection, "suppliers", _record_data(supplier), ignore=True)
        for customer in customers:
            _insert(connection, "customers", _record_data(customer), ignore=True)

        restaurant_ids = {
            row["name"]: row["id"]
            for row in connection.execute("SELECT id, name FROM restaurants")
        }
        supplier_ids = {
            row["name"]: row["id"]
            for row in connection.execute("SELECT id, name FROM suppliers")
        }
        customer_ids = {
            row["phone"]: row["id"]
            for row in connection.execute("SELECT id, phone FROM customers")
        }

        for restaurant in restaurants:
            restaurant_id = restaurant_ids[restaurant.name]
            for name, price, description in menu_names:
                values = {
                    "restaurant_id": restaurant_id,
                    "name": name,
                    "price": price,
                    "description": description,
                    "available": 1,
                }
                connection.execute(
                    """
                    INSERT OR IGNORE INTO menu_items
                        (restaurant_id, name, price, description, available)
                    VALUES (:restaurant_id, :name, :price, :description, :available)
                    """,
                    values,
                )

        for name, quantity, unit, supplier_number, reorder_level in ingredient_names:
            connection.execute(
                """
                INSERT OR IGNORE INTO ingredients
                    (name, quantity, unit, supplier_id, reorder_level)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    name,
                    quantity,
                    unit,
                    supplier_ids[suppliers[supplier_number - 1].name],
                    reorder_level,
                ),
            )

        menu_ids = {
            (row["restaurant_id"], row["name"]): row["id"]
            for row in connection.execute("SELECT id, restaurant_id, name FROM menu_items")
        }
        ingredient_ids = {
            row["name"]: row["id"]
            for row in connection.execute("SELECT id, name FROM ingredients")
        }
        recipe_ingredients = {
            "Paneer Tikka": {"Paneer": 0.2, "Onion": 0.05, "Cooking oil": 0.02},
            "Masala Dosa": {"Rice": 0.15, "Potato": 0.12, "Cooking oil": 0.02},
            "Veg Biryani": {"Rice": 0.2, "Mixed vegetables": 0.15, "Onion": 0.04},
            "Classic Burger": {"Wheat flour": 0.12, "Lettuce": 0.03, "Tomato": 0.04},
            "Mango Lassi": {"Yogurt": 0.15, "Milk": 0.1, "Mango": 0.1},
            "Garden Thali": {"Rice": 0.12, "Lentils": 0.08, "Mixed vegetables": 0.1},
            "Tomato Soup": {"Tomato": 0.2, "Onion": 0.03, "Milk": 0.05},
            "Margherita Pizza": {"Wheat flour": 0.18, "Tomato": 0.1, "Mozzarella": 0.08, "Basil": 0.005},
        }
        for restaurant_id in restaurant_ids.values():
            for menu_name, ingredients in recipe_ingredients.items():
                menu_item_id = menu_ids[(restaurant_id, menu_name)]
                for ingredient_name, quantity in ingredients.items():
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO recipes
                            (menu_item_id, ingredient_id, quantity)
                        VALUES (?, ?, ?)
                        """,
                        (menu_item_id, ingredient_ids[ingredient_name], quantity),
                    )

        for customer_number, restaurant_number, rating, feedback, created_at in _seed_reviews():
            connection.execute(
                """
                INSERT OR IGNORE INTO reviews
                    (customer_id, restaurant_id, rating, feedback, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    customer_ids[customers[customer_number - 1].phone],
                    restaurant_ids[restaurants[restaurant_number - 1].name],
                    rating,
                    feedback,
                    created_at,
                ),
            )
