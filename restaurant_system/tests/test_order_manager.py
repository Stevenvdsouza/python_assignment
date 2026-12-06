"""Tests for transactional order processing and stock movements."""

import sqlite3

import pytest

from restaurant_system.database import (
    connect_database,
    create_customer,
    create_ingredient,
    create_menu_item,
    create_recipe,
    create_restaurant,
    get_order,
    list_order_items,
)
from restaurant_system.exceptions import (
    InsufficientStockError,
    InvalidOrderError,
    ItemUnavailableError,
)
from restaurant_system.inventory import restock_ingredient
from restaurant_system.models import Customer, Ingredient, MenuItem, Restaurant
from restaurant_system.order_manager import OrderManager


@pytest.fixture
def order_setup(tmp_path):
    """Create an isolated database with a recipe-backed dish and a customer."""
    connection = connect_database(tmp_path / "orders_test.db")
    restaurant_id = create_restaurant(connection, Restaurant("Order Cafe"))
    customer_id = create_customer(connection, Customer("Asha Rao", "9876543210"))
    ingredient_id = create_ingredient(
        connection, Ingredient("Rice", 5, "kg", reorder_level=0.5)
    )
    menu_item_id = create_menu_item(
        connection, MenuItem("Rice Bowl", 200, restaurant_id)
    )
    create_recipe(connection, menu_item_id, ingredient_id, 0.5)
    manager = OrderManager(connection)
    yield connection, manager, restaurant_id, customer_id, ingredient_id, menu_item_id
    connection.close()


def test_valid_order_deducts_stock_saves_lines_and_prints_bill(order_setup, capsys) -> None:
    connection, manager, restaurant_id, customer_id, ingredient_id, menu_item_id = order_setup
    bill = manager.place_order(customer_id, restaurant_id, {menu_item_id: 2})

    assert bill["subtotal"] == 400
    assert bill["gst"] == 20
    assert bill["total"] == 420
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(4)
    saved_order = get_order(connection, bill["order_id"])
    assert saved_order["status"] == "Placed"
    assert len(list_order_items(connection, bill["order_id"])) == 1
    assert "GST (5%)" in capsys.readouterr().out
    assert manager.normal_order_queue[0] == bill["order_id"]


def test_nonexistent_menu_item_raises_and_does_not_change_stock(order_setup) -> None:
    connection, manager, restaurant_id, customer_id, ingredient_id, _ = order_setup
    with pytest.raises(InvalidOrderError, match="does not exist"):
        manager.place_order(customer_id, restaurant_id, {"Unknown dish": 1})
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(5)
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_unavailable_menu_item_raises(order_setup) -> None:
    connection, manager, restaurant_id, customer_id, _, menu_item_id = order_setup
    connection.execute(
        "UPDATE menu_items SET available = 0 WHERE id = ?", (menu_item_id,)
    )
    connection.commit()

    with pytest.raises(ItemUnavailableError):
        manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})


def test_insufficient_stock_raises_without_saving_order(order_setup) -> None:
    connection, manager, restaurant_id, customer_id, ingredient_id, menu_item_id = order_setup
    with pytest.raises(InsufficientStockError):
        manager.place_order(customer_id, restaurant_id, {menu_item_id: 11})
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(5)
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_cancel_restores_stock_and_marks_order_cancelled(order_setup, capsys) -> None:
    connection, manager, restaurant_id, customer_id, ingredient_id, menu_item_id = order_setup
    bill = manager.place_order(customer_id, restaurant_id, {menu_item_id: 2})
    capsys.readouterr()

    assert manager.cancel_order(bill["order_id"])
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(5)
    assert get_order(connection, bill["order_id"])["status"] == "Cancelled"
    assert manager.undo_stack == []


def test_priority_orders_are_dequeued_by_priority_then_insertion(order_setup, capsys) -> None:
    _, manager, restaurant_id, customer_id, _, menu_item_id = order_setup
    normal = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    priority_low = manager.place_order(
        customer_id, restaurant_id, {menu_item_id: 1}, priority=True, priority_level=5
    )
    priority_high_first = manager.place_order(
        customer_id, restaurant_id, {menu_item_id: 1}, priority=True, priority_level=1
    )
    priority_high_second = manager.place_order(
        customer_id, restaurant_id, {menu_item_id: 1}, priority=True, priority_level=1
    )
    capsys.readouterr()

    assert manager.next_order()["id"] == priority_high_first["order_id"]
    assert manager.next_order()["id"] == priority_high_second["order_id"]
    assert manager.next_order()["id"] == priority_low["order_id"]
    assert manager.next_order()["id"] == normal["order_id"]
    assert manager.next_order() is None


def test_order_status_requires_valid_sequential_jumps(order_setup, capsys) -> None:
    _, manager, restaurant_id, customer_id, _, menu_item_id = order_setup
    bill = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    capsys.readouterr()

    with pytest.raises(InvalidOrderError, match="Invalid status transition"):
        manager.update_status(bill["order_id"], "Served")
    assert manager.update_status(bill["order_id"], "Preparing")
    assert manager.update_status(bill["order_id"], "Served")
    assert manager.update_status(bill["order_id"], "Billed")


def test_cancel_only_allows_latest_placed_order(order_setup, capsys) -> None:
    _, manager, restaurant_id, customer_id, _, menu_item_id = order_setup
    older = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    newer = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    capsys.readouterr()
    with pytest.raises(InvalidOrderError, match="reverse placement"):
        manager.cancel_order(older["order_id"])
    assert manager.cancel_order(newer["order_id"])


def test_cancel_placed_order_can_cancel_any_placed_order(order_setup, capsys) -> None:
    connection, manager, restaurant_id, customer_id, ingredient_id, menu_item_id = order_setup
    older = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    newer = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    capsys.readouterr()

    assert manager.cancel_placed_order(older["order_id"])
    assert get_order(connection, older["order_id"])["status"] == "Cancelled"
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(4.5)
    assert manager.undo_stack == [newer["order_id"]]

    assert manager.cancel_placed_order(newer["order_id"])
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(5)
    assert manager.undo_stack == []


def test_cancel_placed_order_rejects_non_placed_order(order_setup, capsys) -> None:
    connection, manager, restaurant_id, customer_id, ingredient_id, menu_item_id = order_setup
    bill = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    capsys.readouterr()
    manager.update_status(bill["order_id"], "Preparing")

    with pytest.raises(InvalidOrderError, match="Only a placed order"):
        manager.cancel_placed_order(bill["order_id"])
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(4.5)


def test_discount_is_applied_after_gst(order_setup, capsys) -> None:
    _, manager, restaurant_id, customer_id, _, menu_item_id = order_setup
    bill = manager.place_order(
        customer_id, restaurant_id, {menu_item_id: 1}, discount=10
    )
    assert bill["total"] == pytest.approx(200)
    capsys.readouterr()


def test_invalid_customer_or_restaurant_does_not_create_order(order_setup) -> None:
    connection, manager, restaurant_id, _, ingredient_id, menu_item_id = order_setup
    with pytest.raises(InvalidOrderError, match="Customer"):
        manager.place_order(999, restaurant_id, {menu_item_id: 1})
    with pytest.raises(InvalidOrderError, match="Restaurant"):
        manager.place_order(999, 999, {menu_item_id: 1})
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(5)


def test_restocked_key_ingredient_makes_dish_available_again(order_setup) -> None:
    connection, manager, restaurant_id, customer_id, ingredient_id, menu_item_id = order_setup
    connection.execute(
        "UPDATE ingredients SET quantity = 0 WHERE id = ?", (ingredient_id,)
    )
    from restaurant_system.inventory import refresh_menu_availability

    refresh_menu_availability(connection)
    connection.commit()
    assert connection.execute(
        "SELECT available FROM menu_items WHERE id = ?", (menu_item_id,)
    ).fetchone()[0] == 0

    restock_ingredient(connection, ingredient_id, 2)
    assert connection.execute(
        "SELECT available FROM menu_items WHERE id = ?", (menu_item_id,)
    ).fetchone()[0] == 1
