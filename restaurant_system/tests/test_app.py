"""Tests for the Flask application factory and dashboard."""

import sqlite3

import pytest

from restaurant_system.app import create_app
from restaurant_system import reports, scraper
from restaurant_system.database import (
    connect_database,
    create_ingredient,
    create_menu_item,
    create_order,
    create_restaurant,
)
from restaurant_system.exceptions import InvalidOrderError
from restaurant_system.models import Ingredient, MenuItem, Order, Restaurant


@pytest.fixture
def app(tmp_path):
    """Create a test app backed by a temporary file-based database."""
    application = create_app(tmp_path / "web_test.db")
    application.config.update(TESTING=True)
    yield application
    application.extensions["restaurant_system"]["connection"].close()


def test_factory_seeds_database_and_shares_one_manager_connection(app) -> None:
    resources = app.extensions["restaurant_system"]
    connection = resources["connection"]

    assert connection.row_factory is sqlite3.Row
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert resources["order_manager"].connection is connection
    assert connection.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 3
    assert connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 10
    assert app.secret_key


def test_factory_preserves_existing_custom_data_without_reseeding(tmp_path) -> None:
    db_path = tmp_path / "existing.db"
    setup_connection = connect_database(db_path)
    custom_id = create_restaurant(setup_connection, Restaurant("My Existing Cafe"))
    setup_connection.commit()
    setup_connection.close()

    application = create_app(db_path)
    connection = application.extensions["restaurant_system"]["connection"]
    try:
        restaurants = connection.execute(
            "SELECT id, name FROM restaurants"
        ).fetchall()
        assert [(row["id"], row["name"]) for row in restaurants] == [
            (custom_id, "My Existing Cafe")
        ]
    finally:
        connection.close()


def test_dashboard_shows_counts_revenue_and_low_stock_alerts(app) -> None:
    client = app.test_client()
    response = client.get("/")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "Dashboard" in page
    assert "Restaurants" in page
    assert "Menu items" in page
    assert "Customers" in page
    assert "Total sales revenue" in page
    assert "Low-stock alerts" in page


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/manage/restaurants",
        "/manage/menu-items",
        "/manage/customers",
        "/manage/suppliers",
        "/order",
        "/orders",
        "/inventory",
        "/recipes",
        "/reviews",
        "/analytics",
        "/reports",
        "/scraper",
    ],
)
def test_every_flask_page_returns_success(app, path: str) -> None:
    response = app.test_client().get(path)

    assert response.status_code == 200


def test_dashboard_releases_shared_connection_lock(app) -> None:
    lock = app.extensions["restaurant_system"]["lock"]

    response = app.test_client().get("/")

    assert response.status_code == 200
    assert lock.acquire(blocking=False)
    lock.release()


def test_restaurant_error_is_flashed_without_stack_trace(app) -> None:
    @app.get("/test-restaurant-error")
    def restaurant_error():
        raise InvalidOrderError("Order cannot be placed.")

    response = app.test_client().get("/test-restaurant-error", follow_redirects=True)
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Order cannot be placed." in page
    assert "Traceback" not in page


def test_value_error_and_integrity_error_are_friendly(app) -> None:
    @app.get("/test-value-error")
    def value_error():
        raise ValueError("Please enter a valid quantity.")

    @app.get("/test-integrity-error")
    def integrity_error():
        raise sqlite3.IntegrityError("unique constraint detail")

    client = app.test_client()
    value_response = client.get("/test-value-error", follow_redirects=True)
    integrity_response = client.get("/test-integrity-error", follow_redirects=True)

    assert "Please enter a valid quantity." in value_response.get_data(as_text=True)
    integrity_page = integrity_response.get_data(as_text=True)
    assert "currently in use" in integrity_page
    assert "unique constraint detail" not in integrity_page
    assert "Traceback" not in integrity_page


def test_custom_not_found_and_server_error_pages(app) -> None:
    @app.get("/test-server-error")
    def server_error():
        raise RuntimeError("internal detail")

    client = app.test_client()
    not_found = client.get("/page-that-does-not-exist")
    server_error = client.get("/test-server-error")

    assert not_found.status_code == 404
    assert "Page not found" in not_found.get_data(as_text=True)
    assert server_error.status_code == 500
    error_page = server_error.get_data(as_text=True)
    assert "Something went wrong" in error_page
    assert "internal detail" not in error_page
    assert "Traceback" not in error_page


@pytest.mark.parametrize(
    "entity",
    ["restaurants", "menu-items", "customers", "suppliers"],
)
def test_management_lists_show_ids_and_actions(app, entity: str) -> None:
    response = app.test_client().get(f"/manage/{entity}")
    page = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "ID" in page
    assert "Edit" in page
    assert "Delete" in page


def test_customer_form_validates_fields_and_preserves_values(app) -> None:
    response = app.test_client().post(
        "/manage/customers/new",
        data={
            "name": "Bad Name 123",
            "phone": "123",
            "email": "not-an-email",
            "address": "Test Street",
        },
    )
    page = response.get_data(as_text=True)

    assert response.status_code == 400
    assert "valid customer name" in page
    assert "10-digit Indian phone" in page
    assert "valid email address" in page
    assert "Bad Name 123" in page


def test_customer_create_and_duplicate_phone_message(app) -> None:
    client = app.test_client()
    customer_data = {
        "name": "Nisha Rao",
        "phone": "6123456789",
        "email": "nisha@example.in",
        "address": "Pune",
    }

    created = client.post("/manage/customers/new", data=customer_data)
    duplicate = client.post("/manage/customers/new", data=customer_data)

    assert created.status_code == 302
    assert duplicate.status_code == 400
    assert "already exists" in duplicate.get_data(as_text=True)


def test_restaurant_and_supplier_duplicate_names_are_friendly(app) -> None:
    client = app.test_client()
    restaurant_response = client.post(
        "/manage/restaurants/new",
        data={"name": "Spice Route", "address": "Somewhere"},
    )
    supplier_response = client.post(
        "/manage/suppliers/new",
        data={"name": "Fresh Fields Produce", "phone": "9876500000"},
    )

    assert restaurant_response.status_code == 400
    assert "restaurant with that name already exists" in restaurant_response.get_data(as_text=True)
    assert supplier_response.status_code == 400
    assert "supplier with that name already exists" in supplier_response.get_data(as_text=True)


def test_delete_restaurant_used_by_order_shows_friendly_message(app) -> None:
    connection = app.extensions["restaurant_system"]["connection"]
    existing_order = connection.execute(
        "SELECT customer_id, restaurant_id FROM orders LIMIT 1"
    ).fetchone()
    if existing_order is None:
        customer_id = connection.execute("SELECT id FROM customers LIMIT 1").fetchone()[0]
        restaurant_id = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()[0]
        create_order(connection, Order(customer_id, restaurant_id))
        connection.commit()
    else:
        restaurant_id = existing_order["restaurant_id"]

    response = app.test_client().post(
        f"/manage/restaurants/{restaurant_id}/delete",
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "being used by an order" in response.get_data(as_text=True)


def test_menu_item_create_edit_and_delete(app) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    restaurant_id = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()[0]
    created = client.post(
        "/manage/menu-items/new",
        data={
            "restaurant_id": str(restaurant_id),
            "name": "Test Web Dish",
            "price": "99.50",
            "description": "A test dish",
            "available": "on",
        },
    )
    record = connection.execute(
        "SELECT id, available FROM menu_items WHERE name = 'Test Web Dish'"
    ).fetchone()
    assert created.status_code == 302
    assert record is not None
    assert record["available"] == 1

    edited = client.post(
        f"/manage/menu-items/{record['id']}/edit",
        data={
            "restaurant_id": str(restaurant_id),
            "name": "Updated Web Dish",
            "price": "120",
            "description": "Updated",
            "available": "on",
        },
    )
    assert edited.status_code == 302
    assert connection.execute(
        "SELECT name FROM menu_items WHERE id = ?", (record["id"],)
    ).fetchone()[0] == "Updated Web Dish"

    deleted = client.post(f"/manage/menu-items/{record['id']}/delete")
    assert deleted.status_code == 302
    assert connection.execute(
        "SELECT COUNT(*) FROM menu_items WHERE id = ?", (record["id"],)
    ).fetchone()[0] == 0


def test_order_page_shows_menu_status_and_places_priority_order(app) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    restaurant = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()
    menu_item = connection.execute(
        "SELECT id, name FROM menu_items WHERE restaurant_id = ? AND available = 1 LIMIT 1",
        (restaurant["id"],),
    ).fetchone()
    assert menu_item is not None
    connection.execute(
        "UPDATE menu_items SET available = 0 WHERE id = ?", (menu_item["id"],)
    )
    connection.commit()
    get_response = client.get(f"/order?restaurant_id={restaurant['id']}")
    assert get_response.status_code == 200
    assert menu_item["name"] in get_response.get_data(as_text=True)
    assert "Unavailable" in get_response.get_data(as_text=True)

    orderable_item = connection.execute(
        "SELECT id FROM menu_items WHERE restaurant_id = ? AND available = 1 LIMIT 1",
        (restaurant["id"],),
    ).fetchone()
    post_response = client.post(
        "/order",
        data={
            "restaurant_id": str(restaurant["id"]),
            f"quantity_{orderable_item['id']}": "1",
            "customer_name": "Aarav Sharma",
            "customer_phone": "9876501001",
            "customer_email": "aarav@example.in",
            "discount": "10.50",
            "priority": "on",
        },
    )
    page = post_response.get_data(as_text=True)

    assert post_response.status_code == 200
    assert "Bill for Order #" in page
    assert "GST (5%)" in page
    assert "Discount" in page
    manager = app.extensions["restaurant_system"]["order_manager"]
    assert manager.priority_order_queue


def test_order_input_validation_and_order_failures_render_same_page(app) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    restaurant = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()
    menu_item = connection.execute(
        "SELECT id FROM menu_items WHERE restaurant_id = ? LIMIT 1",
        (restaurant["id"],),
    ).fetchone()
    invalid = client.post(
        "/order",
        data={
            "restaurant_id": str(restaurant["id"]),
            f"quantity_{menu_item['id']}": "1.5",
            "customer_name": "Bad123",
            "customer_phone": "123",
            "discount": "not-a-number",
        },
    )
    assert invalid.status_code == 400
    invalid_page = invalid.get_data(as_text=True)
    assert "whole numbers" in invalid_page
    assert "valid customer name" in invalid_page
    assert "10-digit Indian phone" in invalid_page

    unavailable = connection.execute(
        "SELECT id, restaurant_id FROM menu_items LIMIT 1"
    ).fetchone()
    connection.execute(
        "UPDATE menu_items SET available = 0 WHERE id = ?", (unavailable["id"],)
    )
    connection.commit()
    unavailable_response = client.post(
        "/order",
        data={
            "restaurant_id": str(unavailable["restaurant_id"]),
            f"quantity_{unavailable['id']}": "1",
            "customer_name": "Aarav Sharma",
            "customer_phone": "9876501001",
            "discount": "0",
        },
    )
    assert "unavailable" in unavailable_response.get_data(as_text=True).casefold()


def test_order_page_rejects_bad_phone_number(app) -> None:
    connection = app.extensions["restaurant_system"]["connection"]
    restaurant_id = connection.execute(
        "SELECT id FROM restaurants LIMIT 1"
    ).fetchone()[0]
    menu_item_id = connection.execute(
        """
        SELECT id FROM menu_items
        WHERE restaurant_id = ? AND available = 1
        LIMIT 1
        """,
        (restaurant_id,),
    ).fetchone()[0]

    response = app.test_client().post(
        "/order",
        data={
            "restaurant_id": str(restaurant_id),
            f"quantity_{menu_item_id}": "1",
            "customer_name": "Aarav Sharma",
            "customer_phone": "1234567890",
            "discount": "0",
        },
    )

    assert response.status_code == 400
    assert "10-digit Indian phone starting with 6-9" in response.get_data(
        as_text=True
    )
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_order_page_shows_insufficient_stock_message(app) -> None:
    connection = app.extensions["restaurant_system"]["connection"]
    recipe_row = connection.execute(
        """
        SELECT menu_items.id AS menu_item_id, menu_items.restaurant_id,
               recipes.ingredient_id
        FROM menu_items
        JOIN recipes ON recipes.menu_item_id = menu_items.id
        WHERE menu_items.available = 1
        LIMIT 1
        """
    ).fetchone()
    assert recipe_row is not None
    # Keep the dish marked available so order validation reaches the stock check.
    connection.execute(
        "UPDATE ingredients SET quantity = 0 WHERE id = ?",
        (recipe_row["ingredient_id"],),
    )
    connection.commit()
    customer = connection.execute("SELECT id FROM customers LIMIT 1").fetchone()

    response = app.test_client().post(
        "/order",
        data={
            "restaurant_id": str(recipe_row["restaurant_id"]),
            f"quantity_{recipe_row['menu_item_id']}": "1",
            "customer_name": "Aarav Sharma",
            "customer_phone": "9876501001",
            "discount": "0",
        },
    )

    assert response.status_code == 400
    assert "Insufficient stock" in response.get_data(as_text=True)
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_orders_page_advances_status_processes_next_and_shows_bill(app, capsys) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    manager = app.extensions["restaurant_system"]["order_manager"]
    restaurant = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()
    customer = connection.execute("SELECT id FROM customers LIMIT 1").fetchone()
    menu_item = connection.execute(
        "SELECT id FROM menu_items WHERE restaurant_id = ? AND available = 1 LIMIT 1",
        (restaurant["id"],),
    ).fetchone()
    bill = manager.place_order(
        customer["id"], restaurant["id"], {menu_item["id"]: 1}
    )
    capsys.readouterr()

    listing = client.get("/orders")
    assert listing.status_code == 200
    assert "Process next order" in listing.get_data(as_text=True)
    processed = client.post("/orders/process-next", follow_redirects=True)
    assert "now Preparing" in processed.get_data(as_text=True)
    assert connection.execute(
        "SELECT status FROM orders WHERE id = ?", (bill["order_id"],)
    ).fetchone()[0] == "Preparing"

    client.post(f"/orders/{bill['order_id']}/advance")
    client.post(f"/orders/{bill['order_id']}/advance")
    assert connection.execute(
        "SELECT status FROM orders WHERE id = ?", (bill["order_id"],)
    ).fetchone()[0] == "Billed"
    bill_page = client.get(f"/orders/{bill['order_id']}/bill")
    capsys.readouterr()
    assert bill_page.status_code == 200
    assert f"Bill for Order #{bill['order_id']}" in bill_page.get_data(as_text=True)
    assert "GST (5%)" in bill_page.get_data(as_text=True)


def test_orders_page_cancel_restores_stock_for_non_latest_order(app, capsys) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    manager = app.extensions["restaurant_system"]["order_manager"]
    restaurant = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()
    customer = connection.execute("SELECT id FROM customers LIMIT 1").fetchone()
    menu_item = connection.execute(
        "SELECT id FROM menu_items WHERE restaurant_id = ? AND available = 1 LIMIT 1",
        (restaurant["id"],),
    ).fetchone()
    recipe = connection.execute(
        """
        SELECT ingredient_id, quantity
        FROM recipes WHERE menu_item_id = ?
        ORDER BY ingredient_id LIMIT 1
        """,
        (menu_item["id"],),
    ).fetchone()
    initial_stock = connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (recipe["ingredient_id"],)
    ).fetchone()[0]
    first = manager.place_order(customer["id"], restaurant["id"], {menu_item["id"]: 1})
    second = manager.place_order(customer["id"], restaurant["id"], {menu_item["id"]: 1})
    capsys.readouterr()
    stock_after_two_orders = connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (recipe["ingredient_id"],)
    ).fetchone()[0]
    response = client.post(f"/orders/{first['order_id']}/cancel", follow_redirects=True)

    assert response.status_code == 200
    assert "stock restored" in response.get_data(as_text=True)
    restored_stock = connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (recipe["ingredient_id"],)
    ).fetchone()[0]
    assert stock_after_two_orders == pytest.approx(
        initial_stock - 2 * recipe["quantity"]
    )
    assert restored_stock == pytest.approx(initial_stock - recipe["quantity"])
    assert connection.execute(
        "SELECT status FROM orders WHERE id = ?", (first["order_id"],)
    ).fetchone()[0] == "Cancelled"
    assert manager.undo_stack == [second["order_id"]]


def test_inventory_page_shows_shortage_contacts_and_restock_errors(app) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    ingredient = connection.execute(
        "SELECT id, name, supplier_id FROM ingredients LIMIT 1"
    ).fetchone()
    supplier_email = connection.execute(
        "SELECT email FROM suppliers WHERE id = ?", (ingredient["supplier_id"],)
    ).fetchone()[0]
    connection.execute(
        "UPDATE ingredients SET quantity = 0 WHERE id = ?", (ingredient["id"],)
    )
    connection.commit()

    response = client.get("/inventory")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert ingredient["name"] in page
    assert "Low-stock shortages and supplier contacts" in page
    assert supplier_email in page

    bad_restock = client.post(
        "/inventory/restock",
        data={"ingredient_id": str(ingredient["id"]), "quantity": "-1"},
        follow_redirects=True,
    )
    assert "greater than zero" in bad_restock.get_data(as_text=True)

    restocked = client.post(
        "/inventory/restock",
        data={"ingredient_id": str(ingredient["id"]), "quantity": "10"},
        follow_redirects=True,
    )
    assert "Stock updated" in restocked.get_data(as_text=True)
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient["id"],)
    ).fetchone()[0] == 10


def test_recipe_crud_updates_availability_and_order_stock(app, capsys) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    restaurant_id = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()[0]
    menu_item_id = create_menu_item(
        connection, MenuItem("Recipe Route Test Dish", 150, restaurant_id)
    )
    ingredient_id = create_ingredient(
        connection, Ingredient("Recipe Route Test Ingredient", 0.5, "kg")
    )
    connection.commit()

    created = client.post(
        "/recipes/new",
        data={
            "menu_item_id": str(menu_item_id),
            "ingredient_id": str(ingredient_id),
            "quantity": "1",
        },
        follow_redirects=True,
    )
    assert "Recipe ingredient added" in created.get_data(as_text=True)
    assert connection.execute(
        "SELECT available FROM menu_items WHERE id = ?", (menu_item_id,)
    ).fetchone()[0] == 0

    client.post(
        f"/recipes/{menu_item_id}/{ingredient_id}/edit",
        data={"quantity": "0.25"},
    )
    assert connection.execute(
        "SELECT available FROM menu_items WHERE id = ?", (menu_item_id,)
    ).fetchone()[0] == 1

    customer_id = connection.execute("SELECT id FROM customers LIMIT 1").fetchone()[0]
    manager = app.extensions["restaurant_system"]["order_manager"]
    order_bill = manager.place_order(customer_id, restaurant_id, {menu_item_id: 1})
    capsys.readouterr()
    assert connection.execute(
        "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
    ).fetchone()[0] == pytest.approx(0.25)

    deleted = client.post(
        f"/recipes/{menu_item_id}/{ingredient_id}/delete", follow_redirects=True
    )
    assert "Recipe ingredient removed" in deleted.get_data(as_text=True)
    assert connection.execute(
        "SELECT COUNT(*) FROM recipes WHERE menu_item_id = ? AND ingredient_id = ?",
        (menu_item_id, ingredient_id),
    ).fetchone()[0] == 0
    assert order_bill["order_id"] > 0


def test_reviews_preview_extraction_and_save(app) -> None:
    client = app.test_client()
    connection = app.extensions["restaurant_system"]["connection"]
    restaurant = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()
    customer = connection.execute("SELECT id FROM customers LIMIT 1").fetchone()
    paneer = connection.execute(
        "SELECT name FROM menu_items WHERE restaurant_id = ? AND name = 'Paneer Tikka'",
        (restaurant["id"],),
    ).fetchone()
    assert paneer is not None
    data = {
        "restaurant_id": str(restaurant["id"]),
        "customer_id": str(customer["id"]),
        "feedback": "4/5 - Paneer Tikka was tasty, but service was late.",
    }

    preview = client.post("/reviews", data=data)
    page = preview.get_data(as_text=True)
    assert preview.status_code == 200
    assert "Extracted details" in page
    assert "Paneer Tikka" in page
    assert "late" in page
    assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 40

    saved = client.post(
        "/reviews",
        data={**data, "action": "save"},
        follow_redirects=True,
    )
    saved_page = saved.get_data(as_text=True)
    assert "Review #" in saved_page
    assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 41
    assert "Reviews and sentiment" in saved_page


def test_reviews_require_rating_in_review_text(app) -> None:
    connection = app.extensions["restaurant_system"]["connection"]
    restaurant_id = connection.execute("SELECT id FROM restaurants LIMIT 1").fetchone()[0]
    customer_id = connection.execute("SELECT id FROM customers LIMIT 1").fetchone()[0]

    response = app.test_client().post(
        "/reviews",
        data={
            "restaurant_id": str(restaurant_id),
            "customer_id": str(customer_id),
            "feedback": "The food was fresh.",
        },
    )

    assert response.status_code == 400
    assert "No rating found" in response.get_data(as_text=True)
    assert "4/5" in response.get_data(as_text=True)


def test_analytics_page_renders_tables_and_chart_data(app) -> None:
    response = app.test_client().get("/analytics")
    page = response.get_data(as_text=True)

    assert response.status_code == 200
    for title in (
        "Review data",
        "Order data",
        "Average rating per restaurant",
        "Rating distribution",
        "Rating statistics",
        "Most mentioned food items",
        "Monthly review trend",
        "Review sentiment",
        "Complaint keyword frequency",
        "Best-selling items",
        "Revenue per restaurant",
        "Peak order hours",
    ):
        assert title in page
    assert "chart.js" in page.casefold()
    assert "ratings-chart" in page
    assert "monthly-chart" in page
    assert "best-sellers-chart" in page
    assert "peak-hours-chart" in page
    assert "2025-" in page


def test_reports_page_exports_tables_and_downloads(app):
    client = app.test_client()
    response = client.get("/reports")
    page = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Restaurant-wise sales" in page
    assert "Inventory and supplier shortages" in page
    assert "Customer feedback" in page
    for report_name in ("sales", "inventory", "customer_feedback"):
        for file_type in ("csv", "xlsx"):
            download = client.get(
                f"/reports/download/{report_name}/{file_type}"
            )
            assert download.status_code == 200
            assert len(download.data) > 0
    assert client.get("/reports/download/unknown/csv").status_code == 404


def test_reports_sample_order_button_calls_report_helper(app, monkeypatch) -> None:
    calls = []

    def fake_place_sample_orders(connection):
        calls.append(connection)
        return [{"order_id": 88}]

    monkeypatch.setattr(reports, "place_sample_orders", fake_place_sample_orders)
    response = app.test_client().post(
        "/reports",
        data={"action": "sample_orders"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "Added 1 sample orders" in response.get_data(as_text=True)
    assert calls == [app.extensions["restaurant_system"]["connection"]]


def test_scraper_page_shows_scraped_result(app, monkeypatch):
    sample_result = {
        "restaurant": {"name": "Offline Cafe", "address": "Pune"},
        "menu": [{"name": "Veg Bowl", "description": "Fresh", "price": "120"}],
        "food_safety_guidelines": ["Wash hands before food preparation."],
        "source": "local fallback: sample_restaurant.html",
        "message": "Used the local sample.",
    }
    calls = []

    def fake_scrape_website(url):
        calls.append(url)
        return sample_result

    monkeypatch.setattr(scraper, "scrape_website", fake_scrape_website)
    response = app.test_client().post(
        "/scraper", data={"url": ""}, follow_redirects=True
    )
    page = response.get_data(as_text=True)

    assert response.status_code == 200
    assert calls == [None]
    for text in ("Offline Cafe", "Veg Bowl", "Wash hands", "Source:", "Message:"):
        assert text in page
