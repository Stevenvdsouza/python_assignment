"""Tests for terminal and file-based restaurant reports."""

import pandas as pd
import pytest

from restaurant_system.database import (
    connect_database,
    create_customer,
    create_ingredient,
    create_menu_item,
    create_recipe,
    create_restaurant,
    create_supplier,
)
from restaurant_system.models import Customer, Ingredient, MenuItem, Restaurant, Supplier
from restaurant_system.reports import (
    generate_all_reports,
    generate_customer_feedback_report,
    generate_inventory_report,
    generate_sales_report,
    place_sample_orders,
)


@pytest.fixture
def connection(tmp_path):
    """Create an isolated database suitable for report generation."""
    conn = connect_database(tmp_path / "reports_test.db")
    restaurant_id = create_restaurant(conn, Restaurant("Report Cafe"))
    customer_id = create_customer(conn, Customer("Asha Rao", "9876543210"))
    supplier_id = create_supplier(conn, Supplier("Fresh Supplier", "9876500000"))
    ingredient_id = create_ingredient(
        conn,
        Ingredient("Rice", 10, "kg", supplier_id=supplier_id, reorder_level=2),
    )
    item_id = create_menu_item(conn, MenuItem("Rice Bowl", 200, restaurant_id))
    create_recipe(conn, item_id, ingredient_id, 0.5)
    yield conn, restaurant_id, customer_id, item_id
    conn.close()


def test_reports_print_and_export_csv_and_excel(connection, tmp_path, capsys) -> None:
    conn, _, _, _ = connection
    output_dir = tmp_path / "report_files"
    reports = generate_all_reports(conn, output_dir)

    assert set(reports) == {"sales", "inventory", "customer_feedback"}
    assert all(isinstance(frame, pd.DataFrame) for frame in reports.values())
    for filename in (
        "sales_report.csv",
        "sales_report.xlsx",
        "inventory_report.csv",
        "inventory_report.xlsx",
        "customer_feedback_report.csv",
        "customer_feedback_report.xlsx",
    ):
        assert (output_dir / filename).is_file()
    output = capsys.readouterr().out
    assert "Restaurant-wise Sales Report" in output
    assert "Inventory and Supplier Shortages Report" in output
    assert "Customer Feedback Report" in output


def test_individual_reports_return_expected_data(connection, tmp_path, capsys) -> None:
    conn, _, _, _ = connection
    output_dir = tmp_path / "individual"
    sales = generate_sales_report(conn, output_dir)
    inventory = generate_inventory_report(conn, output_dir)
    feedback = generate_customer_feedback_report(conn, output_dir)
    capsys.readouterr()

    assert sales.loc[0, "revenue"] == 0
    assert inventory.loc[0, "supplier_name"] == "Fresh Supplier"
    assert not bool(inventory.loc[0, "low_stock"])
    assert feedback.loc[0, "review_count"] == 0


def test_place_sample_orders_uses_order_manager_and_is_safe_to_repeat(
    connection, tmp_path, capsys
) -> None:
    conn, _, _, _ = connection
    created = place_sample_orders(conn, order_count=2)
    capsys.readouterr()
    assert len(created) == 2
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
    assert place_sample_orders(conn, order_count=2) == []
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2


def test_place_sample_orders_handles_empty_database(tmp_path) -> None:
    connection = connect_database(tmp_path / "empty_reports.db")
    try:
        assert place_sample_orders(connection) == []
    finally:
        connection.close()


def test_sample_order_count_must_not_be_negative(connection) -> None:
    conn, _, _, _ = connection
    with pytest.raises(ValueError, match="must not be negative"):
        place_sample_orders(conn, -1)
