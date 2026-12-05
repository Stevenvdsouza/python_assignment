"""Tests for inventory reports, availability, and restocking."""

import pytest

from restaurant_system.database import (
    connect_database,
    create_ingredient,
    create_menu_item,
    create_recipe,
    create_restaurant,
    create_supplier,
)
from restaurant_system.inventory import (
    check_low_stock,
    get_inventory,
    get_shortages,
    restock_ingredient,
)
from restaurant_system.models import Ingredient, MenuItem, Restaurant, Supplier


@pytest.fixture
def inventory_setup(tmp_path):
    """Create an isolated database and a menu item with one recipe ingredient."""
    connection = connect_database(tmp_path / "inventory_test.db")
    restaurant_id = create_restaurant(connection, Restaurant("Stock Cafe"))
    supplier_id = create_supplier(connection, Supplier("Fresh Supplier", "9876543210"))
    ingredient_id = create_ingredient(
        connection,
        Ingredient("Tomato", 0.5, "kg", supplier_id=supplier_id, reorder_level=1),
    )
    menu_item_id = create_menu_item(
        connection, MenuItem("Tomato Soup", 100, restaurant_id)
    )
    create_recipe(connection, menu_item_id, ingredient_id, 0.2)
    yield connection, ingredient_id, menu_item_id, supplier_id
    connection.close()


def test_check_low_stock_includes_supplier_to_contact(inventory_setup) -> None:
    connection, ingredient_id, _, supplier_id = inventory_setup
    shortages = check_low_stock(connection)

    assert len(shortages) == 1
    assert shortages[0]["id"] == ingredient_id
    assert shortages[0]["supplier_id"] == supplier_id
    assert shortages[0]["supplier_name"] == "Fresh Supplier"
    assert shortages[0]["supplier_phone"] == "9876543210"
    assert get_shortages(connection) == shortages


def test_inventory_listing_includes_current_supplier(inventory_setup) -> None:
    connection, _, _, _ = inventory_setup
    assert get_inventory(connection)[0]["supplier_name"] == "Fresh Supplier"


def test_restock_increases_quantity_and_clears_low_stock(inventory_setup) -> None:
    connection, ingredient_id, _, _ = inventory_setup
    assert restock_ingredient(connection, ingredient_id, 5) == pytest.approx(5.5)
    assert check_low_stock(connection) == []


def test_restock_rejects_non_positive_quantity(inventory_setup) -> None:
    connection, ingredient_id, _, _ = inventory_setup
    with pytest.raises(ValueError, match="greater than zero"):
        restock_ingredient(connection, ingredient_id, 0)
