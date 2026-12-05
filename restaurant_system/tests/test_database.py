"""Tests for the SQLite schema, CRUD operations, and sample data."""

import sqlite3

import pytest

from restaurant_system.database import (
    connect_database,
    create_customer,
    create_ingredient,
    create_menu_item,
    create_order,
    create_order_item,
    create_recipe,
    create_restaurant,
    create_review,
    create_supplier,
    delete_customer,
    delete_ingredient,
    delete_menu_item,
    delete_order,
    delete_order_item,
    delete_recipe,
    delete_restaurant,
    delete_review,
    delete_supplier,
    get_customer,
    get_ingredient,
    get_menu_item,
    get_order,
    get_order_item,
    get_recipe,
    get_restaurant,
    get_review,
    get_supplier,
    initialize_database,
    list_customers,
    list_ingredients,
    list_menu_items,
    list_order_items,
    list_orders,
    list_recipes,
    list_restaurants,
    list_reviews,
    list_suppliers,
    seed_sample_data,
    update_customer,
    update_ingredient,
    update_menu_item,
    update_order,
    update_order_item,
    update_recipe,
    update_restaurant,
    update_review,
    update_supplier,
)
from restaurant_system.models import (
    Customer,
    Ingredient,
    MenuItem,
    Order,
    Restaurant,
    Review,
    Supplier,
)


@pytest.fixture
def connection(tmp_path):
    """Provide an initialized database stored in pytest's temporary directory."""
    database_file = tmp_path / "test_restaurant.db"
    conn = connect_database(database_file)
    yield conn
    conn.close()


def test_initialize_database_creates_all_tables(connection) -> None:
    initialize_database(connection)
    tables = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {
        "restaurants",
        "menu_items",
        "customers",
        "suppliers",
        "ingredients",
        "recipes",
        "orders",
        "order_items",
        "reviews",
    } <= tables


def test_seed_sample_data_has_requested_counts_and_is_repeatable(connection) -> None:
    seed_sample_data(connection)
    seed_sample_data(connection)

    assert connection.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 3
    assert connection.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0] == 24
    assert connection.execute("SELECT COUNT(*) FROM ingredients").fetchone()[0] == 15
    assert connection.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0] == 4
    assert connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 10
    assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 40
    assert connection.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] > 0
    date_range = connection.execute(
        "SELECT MIN(created_at), MAX(created_at) FROM reviews"
    ).fetchone()
    assert date_range[0][:7] != date_range[1][:7]


def test_restaurant_crud(connection) -> None:
    restaurant_id = create_restaurant(connection, Restaurant("Test Cafe"))
    assert get_restaurant(connection, restaurant_id)["name"] == "Test Cafe"
    assert list_restaurants(connection)[0]["id"] == restaurant_id
    assert update_restaurant(connection, restaurant_id, name="Updated Cafe")
    assert get_restaurant(connection, restaurant_id)["name"] == "Updated Cafe"
    assert delete_restaurant(connection, restaurant_id)
    assert get_restaurant(connection, restaurant_id) is None


def test_menu_item_crud(connection) -> None:
    restaurant_id = create_restaurant(connection, Restaurant("Menu Cafe"))
    item_id = create_menu_item(connection, MenuItem("Soup", 100, restaurant_id))
    assert get_menu_item(connection, item_id)["available"] == 1
    assert list_menu_items(connection, restaurant_id)[0]["name"] == "Soup"
    assert update_menu_item(connection, item_id, price=120, available=False)
    assert get_menu_item(connection, item_id)["available"] == 0
    assert delete_menu_item(connection, item_id)


def test_customer_crud(connection) -> None:
    customer_id = create_customer(connection, Customer("Asha Rao", "9876543210"))
    assert get_customer(connection, customer_id)["name"] == "Asha Rao"
    assert list_customers(connection)
    assert update_customer(connection, customer_id, email="asha@example.in")
    assert get_customer(connection, customer_id)["email"] == "asha@example.in"
    assert delete_customer(connection, customer_id)


def test_supplier_crud(connection) -> None:
    supplier_id = create_supplier(connection, Supplier("Local Produce"))
    assert get_supplier(connection, supplier_id)["name"] == "Local Produce"
    assert list_suppliers(connection)
    assert update_supplier(connection, supplier_id, phone="9876543210")
    assert delete_supplier(connection, supplier_id)


def test_ingredient_crud(connection) -> None:
    ingredient_id = create_ingredient(connection, Ingredient("Rice", 20, "kg"))
    assert get_ingredient(connection, ingredient_id)["quantity"] == 20
    assert list_ingredients(connection)
    assert update_ingredient(connection, ingredient_id, quantity=18)
    assert get_ingredient(connection, ingredient_id)["quantity"] == 18
    assert delete_ingredient(connection, ingredient_id)


def test_recipe_crud(connection) -> None:
    restaurant_id = create_restaurant(connection, Restaurant("Recipe Cafe"))
    item_id = create_menu_item(connection, MenuItem("Rice Bowl", 150, restaurant_id))
    ingredient_id = create_ingredient(connection, Ingredient("Rice", 20, "kg"))
    create_recipe(connection, item_id, ingredient_id, 0.2)
    assert get_recipe(connection, item_id, ingredient_id)["quantity"] == pytest.approx(0.2)
    assert len(list_recipes(connection, item_id)) == 1
    assert update_recipe(connection, item_id, ingredient_id, 0.25)
    assert get_recipe(connection, item_id, ingredient_id)["quantity"] == pytest.approx(0.25)
    assert delete_recipe(connection, item_id, ingredient_id)


def test_order_and_order_item_crud(connection) -> None:
    restaurant_id = create_restaurant(connection, Restaurant("Order Cafe"))
    customer_id = create_customer(connection, Customer("Neel Shah", "9876543211"))
    menu_item_id = create_menu_item(
        connection, MenuItem("Sandwich", 140, restaurant_id)
    )
    order_id = create_order(
        connection, Order(customer_id, restaurant_id, total_amount=140)
    )
    assert get_order(connection, order_id)["status"] == "pending"
    assert list_orders(connection)
    assert update_order(connection, order_id, status="confirmed")
    assert get_order(connection, order_id)["status"] == "confirmed"

    order_item_id = create_order_item(connection, order_id, menu_item_id, 1, 140)
    assert get_order_item(connection, order_item_id)["quantity"] == 1
    assert list_order_items(connection, order_id)
    assert update_order_item(connection, order_item_id, quantity=2)
    assert get_order_item(connection, order_item_id)["quantity"] == 2
    assert delete_order_item(connection, order_item_id)
    assert delete_order(connection, order_id)


def test_review_crud(connection) -> None:
    restaurant_id = create_restaurant(connection, Restaurant("Review Cafe"))
    customer_id = create_customer(connection, Customer("Maya Sen", "9876543212"))
    review_id = create_review(
        connection, Review(customer_id, restaurant_id, 5, "Fresh and delicious")
    )
    assert get_review(connection, review_id)["rating"] == 5
    assert list_reviews(connection, restaurant_id)
    assert update_review(connection, review_id, rating=4)
    assert get_review(connection, review_id)["rating"] == 4
    assert delete_review(connection, review_id)


def test_foreign_keys_are_enforced(connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        create_menu_item(connection, MenuItem("Orphan", 50, restaurant_id=999))


def test_update_rejects_unknown_columns(connection) -> None:
    restaurant_id = create_restaurant(connection, Restaurant("Safe Cafe"))
    with pytest.raises(ValueError, match="Invalid fields"):
        update_restaurant(connection, restaurant_id, id=22)
