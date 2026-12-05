"""Interactive terminal application for restaurant safety and management."""

from pathlib import Path
import sqlite3
from typing import Callable

if __package__:
    from . import analytics, database, reports, scraper
    from .exceptions import (
        InsufficientStockError,
        InvalidOrderError,
        ItemUnavailableError,
    )
    from .inventory import check_low_stock, get_inventory, restock_ingredient
    from .models import Customer, MenuItem, Restaurant, Review, Supplier
    from .order_manager import OrderManager
    from .validators import (
        extract_food_items,
        extract_rating,
        validate_email,
        validate_name,
        validate_phone,
    )
else:
    import analytics
    import database
    import reports
    import scraper
    from exceptions import InsufficientStockError, InvalidOrderError, ItemUnavailableError
    from inventory import check_low_stock, get_inventory, restock_ingredient
    from models import Customer, MenuItem, Restaurant, Review, Supplier
    from order_manager import OrderManager
    from validators import extract_food_items, extract_rating, validate_email, validate_name, validate_phone


def _read(prompt: str) -> str:
    """Read one non-empty value and re-prompt after input errors."""
    while True:
        try:
            value = input(prompt).strip()
            if value:
                return value
            print("Please enter a value.")
        except (ValueError, OSError) as error:
            print(f"Input error: {error}. Please try again.")


def _read_optional(prompt: str, current: str = "") -> str:
    """Read an optional value, preserving current when left blank."""
    while True:
        try:
            return input(f"{prompt} [{current}]: ").strip() or current
        except (ValueError, OSError) as error:
            print(f"Input error: {error}. Please try again.")


def _read_int(prompt: str, minimum: int | None = None) -> int:
    """Read an integer and keep prompting until it satisfies the minimum."""
    while True:
        value = _read(prompt)
        try:
            parsed = int(value)
            if minimum is not None and parsed < minimum:
                print(f"Enter a number greater than or equal to {minimum}.")
                continue
            return parsed
        except ValueError:
            print("Enter a whole number.")


def _read_float(prompt: str, minimum: float | None = None) -> float:
    """Read a floating-point number and validate an optional minimum."""
    while True:
        value = _read(prompt)
        try:
            parsed = float(value)
            if minimum is not None and parsed < minimum:
                print(f"Enter a number greater than or equal to {minimum}.")
                continue
            return parsed
        except ValueError:
            print("Enter a number.")


def _read_validated(
    prompt: str, validator: Callable[[object], bool], message: str
) -> str:
    """Keep reading until a value passes the provided validator."""
    while True:
        value = _read(prompt)
        if validator(value):
            return value
        print(message)


def _choose_record(records: list[dict], noun: str) -> int:
    """Display records and prompt for one existing database ID."""
    if not records:
        raise ValueError(f"No {noun} records are available.")
    for record in records:
        label = record.get("name", record.get("id", ""))
        print(f"{record['id']}: {label}")
    valid_ids = {record["id"] for record in records}
    while True:
        record_id = _read_int(f"Enter {noun} ID: ", minimum=1)
        if record_id in valid_ids:
            return record_id
        print(f"That {noun} ID is not in the list.")


def _print_rows(rows: list[dict]) -> None:
    if not rows:
        print("No records found.")
        return
    for row in rows:
        print(" | ".join(f"{key}: {value}" for key, value in row.items()))


def _add_record(connection: sqlite3.Connection, record_type: str) -> None:
    if record_type == "restaurants":
        record = Restaurant(
            name=_read("Restaurant name: "),
            address=_read_optional("Address"),
            phone=_read_optional("Phone"),
            email=_read_optional("Email"),
        )
        record_id = database.create_restaurant(connection, record)
    elif record_type == "menu_items":
        restaurants = database.list_restaurants(connection)
        restaurant_id = _choose_record(restaurants, "restaurant")
        record = MenuItem(
            name=_read("Menu item name: "),
            price=_read_float("Price: ", minimum=0),
            restaurant_id=restaurant_id,
            description=_read_optional("Description"),
            available=_read_optional("Available? (yes/no)", "yes").casefold()
            in {"yes", "y"},
        )
        record_id = database.create_menu_item(connection, record)
    elif record_type == "customers":
        record = Customer(
            name=_read_validated("Customer name: ", validate_name, "Enter a valid name."),
            phone=_read_validated("Indian phone (10 digits): ", validate_phone, "Enter a 10-digit number starting 6-9."),
            email=_read_optional("Email"),
            address=_read_optional("Address"),
        )
        if record.email and not validate_email(record.email):
            raise ValueError("Invalid email address.")
        record_id = database.create_customer(connection, record)
    else:
        record = Supplier(
            name=_read("Supplier name: "),
            phone=_read_optional("Phone"),
            email=_read_optional("Email"),
            address=_read_optional("Address"),
        )
        if record.email and not validate_email(record.email):
            raise ValueError("Invalid email address.")
        record_id = database.create_supplier(connection, record)
    connection.commit()
    print(f"Added {record_type[:-1]} with ID {record_id}.")


def _view_records(connection: sqlite3.Connection, record_type: str) -> None:
    listing = {
        "restaurants": database.list_restaurants,
        "menu_items": database.list_menu_items,
        "customers": database.list_customers,
        "suppliers": database.list_suppliers,
    }
    _print_rows(listing[record_type](connection))


def _update_record(connection: sqlite3.Connection, record_type: str) -> None:
    listing = {
        "restaurants": database.list_restaurants,
        "menu_items": database.list_menu_items,
        "customers": database.list_customers,
        "suppliers": database.list_suppliers,
    }
    update = {
        "restaurants": database.update_restaurant,
        "menu_items": database.update_menu_item,
        "customers": database.update_customer,
        "suppliers": database.update_supplier,
    }
    records = listing[record_type](connection)
    record_id = _choose_record(records, record_type[:-1])
    fields: dict[str, object] = {}
    if record_type == "restaurants":
        current = database.get_restaurant(connection, record_id)
        fields = {
            key: value
            for key, prompt in (
                ("name", "Name"),
                ("address", "Address"),
                ("phone", "Phone"),
                ("email", "Email"),
            )
            if (value := _read_optional(prompt, current[key])) != current[key]
        }
    elif record_type == "menu_items":
        current = database.get_menu_item(connection, record_id)
        price_text = _read_optional("Price", str(current["price"]))
        if price_text != str(current["price"]):
            try:
                fields["price"] = float(price_text)
                if fields["price"] < 0:
                    raise ValueError("Price cannot be negative.")
            except ValueError as error:
                raise ValueError("Enter a valid non-negative price.") from error
        name = _read_optional("Name", current["name"])
        description = _read_optional("Description", current["description"])
        if name != current["name"]:
            fields["name"] = name
        if description != current["description"]:
            fields["description"] = description
        availability = _read_optional(
            "Available? (yes/no)", "yes" if current["available"] else "no"
        ).casefold()
        if availability in {"yes", "y", "no", "n"}:
            fields["available"] = availability in {"yes", "y"}
    elif record_type == "customers":
        current = database.get_customer(connection, record_id)
        name = _read_optional("Name", current["name"])
        phone = _read_optional("Phone", current["phone"])
        email = _read_optional("Email", current["email"])
        address = _read_optional("Address", current["address"])
        if name != current["name"]:
            if not validate_name(name):
                raise ValueError("Enter a valid name.")
            fields["name"] = name
        if phone != current["phone"]:
            if not validate_phone(phone):
                raise ValueError("Enter a valid 10-digit Indian phone number.")
            fields["phone"] = phone
        if email != current["email"]:
            if email and not validate_email(email):
                raise ValueError("Enter a valid email address.")
            fields["email"] = email
        if address != current["address"]:
            fields["address"] = address
    else:
        current = database.get_supplier(connection, record_id)
        for key in ("name", "phone", "email", "address"):
            value = _read_optional(key.title(), current[key])
            if value != current[key]:
                if key == "email" and value and not validate_email(value):
                    raise ValueError("Enter a valid email address.")
                fields[key] = value
    if update[record_type](connection, record_id, **fields):
        connection.commit()
        print("Record updated.")
    else:
        print("No changes were made.")


def _delete_record(connection: sqlite3.Connection, record_type: str) -> None:
    listing = {
        "restaurants": database.list_restaurants,
        "menu_items": database.list_menu_items,
        "customers": database.list_customers,
        "suppliers": database.list_suppliers,
    }
    delete = {
        "restaurants": database.delete_restaurant,
        "menu_items": database.delete_menu_item,
        "customers": database.delete_customer,
        "suppliers": database.delete_supplier,
    }
    record_id = _choose_record(listing[record_type](connection), record_type[:-1])
    if _read_optional("Delete this record? (yes/no)", "no").casefold() not in {
        "yes",
        "y",
    }:
        print("Delete cancelled.")
        return
    if delete[record_type](connection, record_id):
        connection.commit()
        print("Record deleted.")
    else:
        print("Record not found.")


def manage_details(connection: sqlite3.Connection) -> None:
    """Run add/view/update/delete operations for the four requested record types."""
    record_types = {
        "1": "restaurants",
        "2": "menu_items",
        "3": "customers",
        "4": "suppliers",
    }
    while True:
        print("\nManage Details")
        print("1. Restaurants  2. Menu items  3. Customers  4. Suppliers  0. Back")
        kind = _read("Choose type: ")
        if kind == "0":
            return
        if kind not in record_types:
            print("Choose 0, 1, 2, 3 or 4.")
            continue
        record_type = record_types[kind]
        print("1. Add  2. View  3. Update  4. Delete  0. Back")
        action = _read("Choose action: ")
        try:
            if action == "1":
                _add_record(connection, record_type)
            elif action == "2":
                _view_records(connection, record_type)
            elif action == "3":
                _update_record(connection, record_type)
            elif action == "4":
                _delete_record(connection, record_type)
            elif action != "0":
                print("Choose 0, 1, 2, 3 or 4.")
        except (sqlite3.Error, ValueError) as error:
            print(f"Could not complete that action: {error}")


def place_order(connection: sqlite3.Connection, manager: OrderManager) -> None:
    """Collect validated customer details and place a menu-based order."""
    restaurants = database.list_restaurants(connection)
    restaurant_id = _choose_record(restaurants, "restaurant")
    menu = database.list_menu_items(connection, restaurant_id)
    if not menu:
        print("This restaurant has no menu items.")
        return
    for item in menu:
        state = "available" if item["available"] else "unavailable"
        print(f"{item['id']}: {item['name']} - Rs. {item['price']:.2f} ({state})")

    name = _read_validated("Customer name: ", validate_name, "Enter a valid name.")
    phone = _read_validated(
        "Indian phone (10 digits): ",
        validate_phone,
        "Enter a 10-digit number starting with 6, 7, 8 or 9.",
    )
    customer = next(
        (row for row in database.list_customers(connection) if row["phone"] == phone),
        None,
    )
    if customer is None:
        email = _read_optional("Email (optional)")
        if email and not validate_email(email):
            raise ValueError("Enter a valid email address.")
        customer_id = database.create_customer(
            connection, Customer(name=name, phone=phone, email=email)
        )
        connection.commit()
    else:
        customer_id = customer["id"]

    items: dict[int, int] = {}
    while True:
        item_id = _read_int("Menu item ID (0 to finish): ", minimum=0)
        if item_id == 0:
            break
        if item_id not in {item["id"] for item in menu}:
            print("Select a menu item ID from the list.")
            continue
        quantity = _read_int("Quantity: ", minimum=1)
        items[item_id] = items.get(item_id, 0) + quantity
    discount = _read_float("Discount amount (0 if none): ", minimum=0)
    try:
        bill = manager.place_order(
            customer_id, restaurant_id, items, discount=discount
        )
        print(f"Order #{bill['order_id']} placed.")
    except InvalidOrderError as error:
        print(f"Invalid order: {error}")
    except ItemUnavailableError as error:
        print(f"Unavailable item: {error}")
    except InsufficientStockError as error:
        print(f"Insufficient stock: {error}")


def manage_orders(connection: sqlite3.Connection, manager: OrderManager) -> None:
    """Display orders and process one status update or cancellation."""
    rows = database.list_orders(connection)
    _print_rows(rows)
    if not rows:
        return
    print("1. Update status  2. Cancel latest eligible order  0. Back")
    action = _read("Choose action: ")
    try:
        if action == "1":
            order_id = _choose_record(rows, "order")
            print("1. Preparing  2. Served  3. Billed")
            statuses = {"1": "Preparing", "2": "Served", "3": "Billed"}
            while True:
                status_choice = _read("Next status: ")
                if status_choice in statuses:
                    break
                print("Choose 1, 2 or 3.")
            manager.update_status(order_id, statuses[status_choice])
            print("Order status updated.")
        elif action == "2":
            if manager.cancel_order():
                print("Latest eligible order cancelled and stock restored.")
            else:
                print("No cancellable order is on this manager's undo stack.")
        elif action != "0":
            print("Invalid choice.")
    except (InvalidOrderError, sqlite3.Error) as error:
        print(f"Could not update order: {error}")


def show_inventory(connection: sqlite3.Connection) -> None:
    """Show ingredient levels and allow a user to restock one ingredient."""
    _print_rows(get_inventory(connection))
    shortages = check_low_stock(connection)
    if shortages:
        print("\nLow stock; contact these suppliers:")
        _print_rows(shortages)
    else:
        print("No ingredients are at or below their reorder levels.")
    if _read_optional("Restock an ingredient? (yes/no)", "no").casefold() not in {
        "yes",
        "y",
    }:
        return
    try:
        ingredient_id = _choose_record(database.list_ingredients(connection), "ingredient")
        amount = _read_float("Quantity to add: ", minimum=0.000001)
        new_quantity = restock_ingredient(connection, ingredient_id, amount)
        print(f"Restocked. New quantity: {new_quantity:g}")
    except (ValueError, sqlite3.Error) as error:
        print(f"Could not restock ingredient: {error}")


def add_review(connection: sqlite3.Connection) -> None:
    """Add a review after extracting the rating and mentioned menu items."""
    restaurant_id = _choose_record(database.list_restaurants(connection), "restaurant")
    customer_id = _choose_record(database.list_customers(connection), "customer")
    menu = database.list_menu_items(connection, restaurant_id)
    menu_names = [item["name"] for item in menu]
    while True:
        feedback = _read("Review text (include a rating like 4/5): ")
        rating = extract_rating(feedback)
        if rating is not None:
            break
        print("Could not find a rating from 1 to 5; include e.g. '4/5' or '5 stars'.")
    mentioned_items = extract_food_items(feedback, menu_names)
    print(f"Detected rating: {rating}/5")
    print(
        "Detected menu items: "
        + (", ".join(mentioned_items) if mentioned_items else "none")
    )
    review_id = database.create_review(
        connection,
        Review(customer_id, restaurant_id, rating, feedback),
    )
    connection.commit()
    print(f"Review saved with ID {review_id}.")


def analyse_reviews(connection: sqlite3.Connection) -> None:
    """Display rating, review, sentiment, complaint, and order analytics."""
    analyses = (
        ("Average rating per restaurant", analytics.average_rating_per_restaurant),
        ("Rating distribution", analytics.rating_distribution),
        ("Rating statistics (NumPy)", analytics.rating_statistics),
        ("Frequently mentioned menu items", analytics.most_mentioned_food_items),
        ("Monthly review trend", analytics.monthly_review_trend),
        ("Review sentiment", analytics.review_sentiment),
        ("Complaint keyword frequency", analytics.complaint_keyword_frequency),
        ("Best-selling items", analytics.best_selling_items),
        ("Revenue per restaurant", analytics.revenue_per_restaurant),
        ("Peak order hours", analytics.peak_order_hours),
    )
    for title, analyze in analyses:
        print(f"\n{title}")
        print("-" * len(title))
        result = analyze(connection)
        if hasattr(result, "empty"):
            print(result.to_string(index=False) if not result.empty else "No data available.")
        else:
            print(result)
    if _read_optional("Add a customer review? (yes/no)", "no").casefold() in {
        "yes",
        "y",
    }:
        try:
            add_review(connection)
        except (ValueError, sqlite3.Error) as error:
            print(f"Could not save review: {error}")


def run_scraper() -> None:
    """Prompt for a website and invoke the robots-aware scraper."""
    url = _read_optional("Website URL (blank uses local sample)")
    result = scraper.scrape_website(url or None)
    print(result.get("message", "Scraping finished."))
    print(f"Source: {result.get('source', 'local fallback')}")
    print(f"Restaurant: {result.get('restaurant', {}).get('name', 'Unknown')}")
    print(f"Menu items: {len(result.get('menu', []))}")
    print(f"Safety guidelines: {len(result.get('food_safety_guidelines', []))}")
    if "save_error" in result:
        print(result["save_error"])


def print_main_menu() -> None:
    """Print the top-level terminal menu."""
    print("\nFood Safety, Restaurant Management and Customer Review Analysis System")
    print("1. Manage details (restaurants, menu items, customers, suppliers)")
    print("2. Place an order")
    print("3. Update order status / cancel order")
    print("4. Inventory alerts and restock")
    print("5. Run web scraper")
    print("6. Analyse reviews / add a review")
    print("7. Generate reports")
    print("8. Exit")


def main() -> None:
    """Initialize the database and run the guarded interactive menu loop."""
    connection: sqlite3.Connection | None = None
    try:
        connection = database.connect_database()
        database.seed_sample_data(connection)
        order_manager = OrderManager(connection)
        print("Sample data is ready.")
        while True:
            print_main_menu()
            choice = _read("Choose an option (1-8): ")
            try:
                if choice == "1":
                    manage_details(connection)
                elif choice == "2":
                    place_order(connection, order_manager)
                elif choice == "3":
                    manage_orders(connection, order_manager)
                elif choice == "4":
                    show_inventory(connection)
                elif choice == "5":
                    run_scraper()
                elif choice == "6":
                    analyse_reviews(connection)
                elif choice == "7":
                    if connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
                        made = reports.place_sample_orders(connection)
                        if made:
                            print(f"Added {len(made)} sample orders for the sales report.")
                    reports.generate_all_reports(connection)
                elif choice == "8":
                    print("Goodbye.")
                    return
                else:
                    print("Invalid choice. Enter a number from 1 to 8.")
            except (InvalidOrderError, ItemUnavailableError, InsufficientStockError) as error:
                print(f"Order could not be processed: {error}")
            except (ValueError, sqlite3.Error, OSError) as error:
                print(f"Action failed: {error}")
    except (sqlite3.Error, OSError) as error:
        print(f"Could not start the application: {error}")
    except (EOFError, KeyboardInterrupt):
        print("\nInput ended; exiting.")
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    main()
