"""Flask application factory and the initial restaurant dashboard."""

import math
import os
from pathlib import Path
import secrets
import sqlite3
from threading import Lock

import numpy as np
import pandas as pd
from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)

if __package__:
    from . import analytics, database, reports, scraper
    from .exceptions import (
        InsufficientStockError,
        InvalidOrderError,
        ItemUnavailableError,
        RestaurantError,
    )
    from .inventory import (
        check_low_stock,
        get_inventory,
        refresh_menu_availability,
        restock_ingredient,
    )
    from .models import Customer, MenuItem, Restaurant, Review, Supplier
    from .order_manager import OrderManager
    from .validators import (
        extract_complaint_keywords,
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
    from exceptions import (
        InsufficientStockError,
        InvalidOrderError,
        ItemUnavailableError,
        RestaurantError,
    )
    from inventory import (
        check_low_stock,
        get_inventory,
        refresh_menu_availability,
        restock_ingredient,
    )
    from models import Customer, MenuItem, Restaurant, Review, Supplier
    from order_manager import OrderManager
    from validators import (
        extract_complaint_keywords,
        extract_food_items,
        extract_rating,
        validate_email,
        validate_name,
        validate_phone,
    )


def create_app(db_path: str | Path | None = None) -> Flask:
    """Create the Flask app with one shared database and order manager."""
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.secret_key = os.environ.get("RESTAURANT_SYSTEM_SECRET_KEY") or secrets.token_hex(32)
    app.config["PROPAGATE_EXCEPTIONS"] = False

    selected_path = Path(db_path or database.DEFAULT_DATABASE_PATH)
    if str(db_path or selected_path) != ":memory:":
        selected_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(str(db_path or selected_path), check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    database.initialize_database(connection)
    existing_data = connection.execute(
        """
        SELECT
            EXISTS(SELECT 1 FROM restaurants)
            OR EXISTS(SELECT 1 FROM menu_items)
            OR EXISTS(SELECT 1 FROM customers)
            OR EXISTS(SELECT 1 FROM suppliers)
            OR EXISTS(SELECT 1 FROM ingredients)
            OR EXISTS(SELECT 1 FROM orders)
            OR EXISTS(SELECT 1 FROM reviews)
        """
    ).fetchone()[0]
    if not existing_data:
        database.seed_sample_data(connection)

    db_lock = Lock()
    order_manager = OrderManager(connection)
    app.extensions["restaurant_system"] = {
        "connection": connection,
        "lock": db_lock,
        "order_manager": order_manager,
    }

    @app.before_request
    def lock_database_for_request() -> None:
        """Serialize access to the shared SQLite connection for each request."""
        db_lock.acquire()
        g.restaurant_db_lock_acquired = True

    @app.teardown_request
    def unlock_database_after_request(error: BaseException | None = None) -> None:
        """Release the shared connection lock even when a request fails."""
        if getattr(g, "restaurant_db_lock_acquired", False):
            db_lock.release()
            g.restaurant_db_lock_acquired = False

    @app.get("/")
    def dashboard():
        """Show core record counts, sales totals, and low-stock warnings."""
        counts = {
            "restaurants": connection.execute(
                "SELECT COUNT(*) FROM restaurants"
            ).fetchone()[0],
            "menu_items": connection.execute(
                "SELECT COUNT(*) FROM menu_items"
            ).fetchone()[0],
            "customers": connection.execute(
                "SELECT COUNT(*) FROM customers"
            ).fetchone()[0],
            "orders": connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
        }
        revenue_by_restaurant = analytics.revenue_per_restaurant(connection)
        total_revenue = float(revenue_by_restaurant["revenue"].sum())
        low_stock = check_low_stock(connection)
        return render_template(
            "dashboard.html",
            counts=counts,
            total_revenue=total_revenue,
            low_stock=low_stock,
        )

    entity_config = {
        "restaurants": {
            "label": "Restaurants",
            "singular": "restaurant",
            "list": database.list_restaurants,
            "get": database.get_restaurant,
            "create": database.create_restaurant,
            "update": database.update_restaurant,
            "delete": database.delete_restaurant,
            "fields": ("name", "address", "phone", "email"),
        },
        "menu-items": {
            "label": "Menu items",
            "singular": "menu item",
            "list": database.list_menu_items,
            "get": database.get_menu_item,
            "create": database.create_menu_item,
            "update": database.update_menu_item,
            "delete": database.delete_menu_item,
            "fields": ("restaurant_id", "name", "price", "description", "available"),
        },
        "customers": {
            "label": "Customers",
            "singular": "customer",
            "list": database.list_customers,
            "get": database.get_customer,
            "create": database.create_customer,
            "update": database.update_customer,
            "delete": database.delete_customer,
            "fields": ("name", "phone", "email", "address"),
        },
        "suppliers": {
            "label": "Suppliers",
            "singular": "supplier",
            "list": database.list_suppliers,
            "get": database.get_supplier,
            "create": database.create_supplier,
            "update": database.update_supplier,
            "delete": database.delete_supplier,
            "fields": ("name", "phone", "email", "address"),
        },
    }

    def get_entity_config(entity: str) -> dict:
        config = entity_config.get(entity)
        if config is None:
            from flask import abort

            abort(404)
        return config

    def entity_form_values(entity: str, form) -> tuple[dict, list[str]]:
        """Parse and validate a submitted entity form without writing to SQLite."""
        values: dict = {}
        errors: list[str] = []
        if entity == "restaurants":
            values = {
                "name": form.get("name", "").strip(),
                "address": form.get("address", "").strip(),
                "phone": form.get("phone", "").strip(),
                "email": form.get("email", "").strip(),
            }
            if not values["name"]:
                errors.append("Restaurant name is required.")
        elif entity == "menu-items":
            try:
                values["restaurant_id"] = int(form.get("restaurant_id", ""))
                if database.get_restaurant(connection, values["restaurant_id"]) is None:
                    errors.append("Select an existing restaurant.")
            except (TypeError, ValueError):
                errors.append("Select a valid restaurant.")
            values["name"] = form.get("name", "").strip()
            values["description"] = form.get("description", "").strip()
            if not values["name"]:
                errors.append("Menu item name is required.")
            try:
                values["price"] = float(form.get("price", ""))
                if values["price"] < 0:
                    errors.append("Price cannot be negative.")
            except (TypeError, ValueError):
                errors.append("Enter a valid price.")
            values["available"] = form.get("available") == "on"
        elif entity == "customers":
            values = {
                "name": form.get("name", "").strip(),
                "phone": form.get("phone", "").strip(),
                "email": form.get("email", "").strip(),
                "address": form.get("address", "").strip(),
            }
            if not validate_name(values["name"]):
                errors.append("Enter a valid customer name.")
            if not validate_phone(values["phone"]):
                errors.append("Enter a 10-digit Indian phone starting with 6-9.")
            if values["email"] and not validate_email(values["email"]):
                errors.append("Enter a valid email address.")
        else:
            values = {
                "name": form.get("name", "").strip(),
                "phone": form.get("phone", "").strip(),
                "email": form.get("email", "").strip(),
                "address": form.get("address", "").strip(),
            }
            if not values["name"]:
                errors.append("Supplier name is required.")
            if values["email"] and not validate_email(values["email"]):
                errors.append("Enter a valid email address.")
        return values, errors

    def render_entity_form(
        entity: str,
        config: dict,
        title: str,
        values: dict,
        errors: list[str] | None = None,
    ):
        return render_template(
            "entity_form.html",
            entity=entity,
            config=config,
            title=title,
            values=values,
            errors=errors or [],
            restaurants=database.list_restaurants(connection),
        )

    def friendly_integrity_message(error: sqlite3.IntegrityError) -> str:
        """Translate common SQLite constraint messages into user-safe wording."""
        message = str(error).casefold()
        if "unique constraint" in message:
            if "customers.phone" in message:
                return "A customer with that phone number already exists."
            if "restaurants.name" in message:
                return "A restaurant with that name already exists."
            if "suppliers.name" in message:
                return "A supplier with that name already exists."
            return "A record with those unique details already exists."
        if "foreign key constraint" in message:
            return "This record is being used by an order or another record and cannot be deleted."
        return "The record conflicts with existing data and could not be saved."

    @app.get("/manage/<entity>")
    def manage_entity(entity: str):
        config = get_entity_config(entity)
        if entity == "menu-items":
            rows = connection.execute(
                """
                SELECT menu_items.*, restaurants.name AS restaurant_name
                FROM menu_items
                JOIN restaurants ON restaurants.id = menu_items.restaurant_id
                ORDER BY menu_items.id
                """
            ).fetchall()
            records = [dict(row) for row in rows]
        else:
            records = config["list"](connection)
        return render_template(
            "entity_list.html",
            entity=entity,
            config=config,
            records=records,
        )

    @app.route("/manage/<entity>/new", methods=["GET", "POST"])
    def create_entity(entity: str):
        config = get_entity_config(entity)
        if request.method == "GET":
            return render_entity_form(
                entity, config, f"Add {config['singular']}", {}
            )
        values, errors = entity_form_values(entity, request.form)
        if errors:
            return render_entity_form(
                entity, config, f"Add {config['singular']}", request.form, errors
            ), 400
        try:
            config["create"](connection, _entity_model(entity, values))
            connection.commit()
        except sqlite3.IntegrityError as error:
            connection.rollback()
            return render_entity_form(
                entity,
                config,
                f"Add {config['singular']}",
                request.form,
                [friendly_integrity_message(error)],
            ), 400
        flash(f"{config['singular'].capitalize()} added.", "success")
        return redirect(url_for("manage_entity", entity=entity))

    @app.route("/manage/<entity>/<int:record_id>/edit", methods=["GET", "POST"])
    def edit_entity(entity: str, record_id: int):
        config = get_entity_config(entity)
        record = config["get"](connection, record_id)
        if record is None:
            from flask import abort

            abort(404)
        if request.method == "GET":
            return render_entity_form(
                entity, config, f"Edit {config['singular']}", record
            )
        values, errors = entity_form_values(entity, request.form)
        if errors:
            return render_entity_form(
                entity, config, f"Edit {config['singular']}", request.form, errors
            ), 400
        try:
            if config["update"](connection, record_id, **values):
                connection.commit()
                flash(f"{config['singular'].capitalize()} updated.", "success")
            else:
                flash("No changes were made.", "info")
        except sqlite3.IntegrityError as error:
            connection.rollback()
            return render_entity_form(
                entity,
                config,
                f"Edit {config['singular']}",
                request.form,
                [friendly_integrity_message(error)],
            ), 400
        return redirect(url_for("manage_entity", entity=entity))

    @app.post("/manage/<entity>/<int:record_id>/delete")
    def delete_entity(entity: str, record_id: int):
        config = get_entity_config(entity)
        try:
            if config["delete"](connection, record_id):
                connection.commit()
                flash(f"{config['singular'].capitalize()} deleted.", "success")
            else:
                flash(f"{config['singular'].capitalize()} was not found.", "warning")
        except sqlite3.IntegrityError as error:
            connection.rollback()
            flash(friendly_integrity_message(error), "danger")
        return redirect(url_for("manage_entity", entity=entity))

    @app.route("/order", methods=["GET", "POST"])
    def place_order():
        restaurants = database.list_restaurants(connection)
        selected_restaurant_id: int | None = None
        menu: list[dict] = []
        form_values = request.form if request.method == "POST" else {}
        errors: list[str] = []

        if request.method == "POST":
            try:
                selected_restaurant_id = int(request.form.get("restaurant_id", ""))
                if database.get_restaurant(connection, selected_restaurant_id) is None:
                    errors.append("Select an existing restaurant.")
            except (TypeError, ValueError):
                errors.append("Select a valid restaurant.")

        if selected_restaurant_id is None and restaurants:
            try:
                selected_restaurant_id = int(request.args.get("restaurant_id", ""))
            except (TypeError, ValueError):
                selected_restaurant_id = None
        if selected_restaurant_id is not None:
            menu = database.list_menu_items(connection, selected_restaurant_id)

        if request.method == "POST" and not errors:
            customer_name = request.form.get("customer_name", "").strip()
            customer_phone = request.form.get("customer_phone", "").strip()
            customer_email = request.form.get("customer_email", "").strip()
            if not validate_name(customer_name):
                errors.append("Enter a valid customer name.")
            if not validate_phone(customer_phone):
                errors.append("Enter a 10-digit Indian phone starting with 6-9.")
            if customer_email and not validate_email(customer_email):
                errors.append("Enter a valid email address.")

            items: dict[int, int] = {}
            menu_by_id = {item["id"]: item for item in menu}
            for field_name, raw_quantity in request.form.items():
                if not field_name.startswith("quantity_") or not raw_quantity.strip():
                    continue
                raw_id = field_name.removeprefix("quantity_")
                try:
                    menu_item_id = int(raw_id)
                    quantity = int(raw_quantity)
                except ValueError:
                    errors.append("Menu item IDs and quantities must be whole numbers.")
                    continue
                if menu_item_id not in menu_by_id:
                    errors.append("The order contains a menu item not in this restaurant.")
                    continue
                if quantity < 0:
                    errors.append("Item quantities cannot be negative.")
                elif quantity > 0:
                    items[menu_item_id] = quantity
            try:
                discount = float(request.form.get("discount", "0").strip() or "0")
            except ValueError:
                discount = -1.0
            if discount < 0:
                errors.append("Enter a valid non-negative rupee discount.")
            if not items:
                errors.append("Enter a quantity for at least one menu item.")

            if not errors:
                customer = next(
                    (
                        row
                        for row in database.list_customers(connection)
                        if row["phone"] == customer_phone
                    ),
                    None,
                )
                try:
                    if customer is None:
                        customer_id = database.create_customer(
                            connection,
                            Customer(
                                name=customer_name,
                                phone=customer_phone,
                                email=customer_email,
                            ),
                        )
                        connection.commit()
                    else:
                        customer_id = customer["id"]
                    bill = order_manager.place_order(
                        customer_id=customer_id,
                        restaurant_id=selected_restaurant_id,
                        items=items,
                        discount=discount,
                        priority=request.form.get("priority") == "on",
                    )
                    return render_template(
                        "order_result.html",
                        bill=bill,
                        restaurant=database.get_restaurant(
                            connection, selected_restaurant_id
                        ),
                        items=[
                            {
                                "name": menu_by_id[item_id]["name"],
                                "quantity": quantity,
                                "unit_price": menu_by_id[item_id]["price"],
                            }
                            for item_id, quantity in items.items()
                        ],
                    )
                except (InvalidOrderError, ItemUnavailableError, InsufficientStockError) as error:
                    errors.append(str(error))
                except sqlite3.IntegrityError:
                    connection.rollback()
                    errors.append(
                        "A customer with that phone number already exists. "
                        "Please check the customer details and try again."
                    )

        return render_template(
            "order_form.html",
            restaurants=restaurants,
            selected_restaurant_id=selected_restaurant_id,
            menu=menu,
            values=form_values,
            errors=errors,
        ), 400 if errors else 200

    @app.get("/orders")
    def orders_page():
        """List orders with their customer, restaurant, and processing status."""
        rows = connection.execute(
            """
            SELECT orders.*, customers.name AS customer_name,
                   restaurants.name AS restaurant_name
            FROM orders
            JOIN customers ON customers.id = orders.customer_id
            JOIN restaurants ON restaurants.id = orders.restaurant_id
            ORDER BY orders.created_at DESC, orders.id DESC
            """
        ).fetchall()
        return render_template("orders.html", orders=[dict(row) for row in rows])

    @app.post("/orders/<int:order_id>/advance")
    def advance_order(order_id: int):
        order = database.get_order(connection, order_id)
        if order is None:
            flash(f"Order {order_id} was not found.", "warning")
            return redirect(url_for("orders_page"))
        next_status = {
            "Placed": "Preparing",
            "Preparing": "Served",
            "Served": "Billed",
        }.get(order["status"])
        if next_status is None:
            flash(f"Order {order_id} cannot advance from {order['status']}.", "warning")
            return redirect(url_for("orders_page"))
        try:
            order_manager.update_status(order_id, next_status)
            connection.commit()
        except RestaurantError as error:
            flash(str(error), "danger")
        else:
            flash(f"Order {order_id} is now {next_status}.", "success")
        return redirect(url_for("orders_page"))

    @app.get("/orders/<int:order_id>/bill")
    def order_bill(order_id: int):
        order = database.get_order(connection, order_id)
        if order is None:
            flash(f"Order {order_id} was not found.", "warning")
            return redirect(url_for("orders_page"))
        bill = order_manager.generate_bill(order_id)
        lines = connection.execute(
            """
            SELECT order_items.quantity, order_items.unit_price,
                   menu_items.name AS menu_item_name
            FROM order_items
            JOIN menu_items ON menu_items.id = order_items.menu_item_id
            WHERE order_items.order_id = ?
            ORDER BY order_items.id
            """,
            (order_id,),
        ).fetchall()
        return render_template(
            "order_bill.html",
            order=order,
            bill=bill,
            lines=[dict(line) for line in lines],
        )

    @app.post("/orders/<int:order_id>/cancel")
    def cancel_placed_order(order_id: int):
        try:
            order_manager.cancel_placed_order(order_id)
        except RestaurantError as error:
            flash(str(error), "danger")
        else:
            flash(f"Order {order_id} was cancelled and its stock restored.", "success")
        return redirect(url_for("orders_page"))

    @app.post("/orders/process-next")
    def process_next_order():
        order = order_manager.next_order()
        if order is None:
            flash("There are no placed orders waiting to be processed.", "info")
            return redirect(url_for("orders_page"))
        try:
            order_manager.update_status(order["id"], "Preparing")
            connection.commit()
        except RestaurantError as error:
            flash(str(error), "danger")
        else:
            flash(f"Order {order['id']} is now Preparing.", "success")
        return redirect(url_for("orders_page"))

    @app.get("/inventory")
    def inventory_page():
        stock = get_inventory(connection)
        low_stock = check_low_stock(connection)
        unavailable = [
            item for item in database.list_menu_items(connection) if not item["available"]
        ]
        return render_template(
            "inventory.html",
            ingredients=stock,
            low_stock=low_stock,
            low_stock_ids={item["id"] for item in low_stock},
            unavailable_menu_items=unavailable,
        )

    @app.post("/inventory/restock")
    def restock_inventory():
        try:
            ingredient_id = int(request.form.get("ingredient_id", ""))
            quantity = float(request.form.get("quantity", ""))
            new_quantity = restock_ingredient(connection, ingredient_id, quantity)
            connection.commit()
        except (TypeError, ValueError) as error:
            flash(str(error) or "Enter a valid restock amount.", "danger")
        else:
            flash(f"Stock updated. New quantity: {new_quantity:g}.", "success")
        return redirect(url_for("inventory_page"))

    @app.get("/recipes")
    def recipes_page():
        recipes = database.list_recipes(connection)
        menu_items = {
            item["id"]: item for item in database.list_menu_items(connection)
        }
        ingredients = {
            item["id"]: item for item in database.list_ingredients(connection)
        }
        recipe_rows = [
            {
                **recipe,
                "menu_item_name": menu_items[recipe["menu_item_id"]]["name"],
                "ingredient_name": ingredients[recipe["ingredient_id"]]["name"],
                "unit": ingredients[recipe["ingredient_id"]]["unit"],
            }
            for recipe in recipes
        ]
        return render_template(
            "recipes.html",
            recipes=recipe_rows,
            menu_items=list(menu_items.values()),
            ingredients=list(ingredients.values()),
        )

    @app.post("/recipes/new")
    def create_recipe():
        try:
            menu_item_id = int(request.form.get("menu_item_id", ""))
            ingredient_id = int(request.form.get("ingredient_id", ""))
            quantity = float(request.form.get("quantity", ""))
            if database.get_menu_item(connection, menu_item_id) is None:
                raise ValueError("Select an existing menu item.")
            if database.get_ingredient(connection, ingredient_id) is None:
                raise ValueError("Select an existing ingredient.")
            if not math.isfinite(quantity) or quantity <= 0:
                raise ValueError("Recipe quantity must be greater than zero.")
            database.create_recipe(connection, menu_item_id, ingredient_id, quantity)
            refresh_menu_availability(connection)
            connection.commit()
        except ValueError as error:
            connection.rollback()
            flash(str(error) or "Enter a valid recipe quantity.", "danger")
        except sqlite3.IntegrityError:
            connection.rollback()
            flash("That ingredient already appears in this menu item's recipe.", "danger")
        else:
            flash("Recipe ingredient added.", "success")
        return redirect(url_for("recipes_page"))

    @app.post("/recipes/<int:menu_item_id>/<int:ingredient_id>/edit")
    def edit_recipe(menu_item_id: int, ingredient_id: int):
        try:
            quantity = float(request.form.get("quantity", ""))
            if not math.isfinite(quantity) or quantity <= 0:
                raise ValueError("Recipe quantity must be greater than zero.")
            if not database.update_recipe(
                connection, menu_item_id, ingredient_id, quantity
            ):
                flash("Recipe row was not found.", "warning")
                return redirect(url_for("recipes_page"))
            refresh_menu_availability(connection)
            connection.commit()
        except ValueError as error:
            connection.rollback()
            flash(str(error) or "Enter a valid recipe quantity.", "danger")
        else:
            flash("Recipe quantity updated.", "success")
        return redirect(url_for("recipes_page"))

    @app.post("/recipes/<int:menu_item_id>/<int:ingredient_id>/delete")
    def delete_recipe(menu_item_id: int, ingredient_id: int):
        if database.delete_recipe(connection, menu_item_id, ingredient_id):
            refresh_menu_availability(connection)
            connection.commit()
            flash("Recipe ingredient removed.", "success")
        else:
            flash("Recipe row was not found.", "warning")
        return redirect(url_for("recipes_page"))

    @app.route("/reviews", methods=["GET", "POST"])
    def reviews_page():
        restaurants = database.list_restaurants(connection)
        customers = database.list_customers(connection)
        preview = None
        errors: list[str] = []
        form_values = request.form if request.method == "POST" else {}

        if request.method == "POST":
            action = request.form.get("action", "preview")
            try:
                restaurant_id = int(request.form.get("restaurant_id", ""))
                customer_id = int(request.form.get("customer_id", ""))
            except ValueError:
                errors.append("Choose a valid restaurant and customer.")
                restaurant_id = customer_id = 0

            feedback = request.form.get("feedback", "").strip()
            if not feedback:
                errors.append("Enter review text.")
            if not any(row["id"] == restaurant_id for row in restaurants):
                errors.append("Choose an existing restaurant.")
            if not any(row["id"] == customer_id for row in customers):
                errors.append("Choose an existing customer.")
            rating = extract_rating(feedback)
            if rating is None:
                errors.append('No rating found. Include a rating such as "4/5".')

            if not errors:
                menu_names = [
                    item["name"]
                    for item in database.list_menu_items(connection, restaurant_id)
                ]
                preview = {
                    "restaurant_id": restaurant_id,
                    "customer_id": customer_id,
                    "feedback": feedback,
                    "rating": rating,
                    "food_items": extract_food_items(feedback, menu_names),
                    "complaints": extract_complaint_keywords(feedback),
                }
                if action == "save":
                    try:
                        review_id = database.create_review(
                            connection,
                            Review(
                                customer_id=customer_id,
                                restaurant_id=restaurant_id,
                                rating=rating,
                                feedback=feedback,
                            ),
                        )
                        connection.commit()
                    except sqlite3.IntegrityError:
                        connection.rollback()
                        errors.append("This review already exists for that customer.")
                    else:
                        flash(f"Review #{review_id} saved.", "success")
                        return redirect(url_for("reviews_page"))

        reviews = database.list_reviews(connection)
        sentiment_by_id = {
            int(row["id"]): row["sentiment"]
            for row in analytics.review_sentiment(connection).to_dict(
                orient="records"
            )
        }
        review_rows = [
            {**review, "sentiment": sentiment_by_id.get(review["id"], "neutral")}
            for review in reviews
        ]
        return render_template(
            "reviews.html",
            restaurants=restaurants,
            customers=customers,
            form_values=form_values,
            preview=preview,
            errors=errors,
            reviews=review_rows,
        ), 400 if errors else 200

    def json_safe(value):
        """Convert analytics values into JSON-safe Python scalars and strings."""
        if isinstance(value, pd.Timestamp):
            return value.isoformat()
        if isinstance(value, np.generic):
            return json_safe(value.item())
        if value is None or value is pd.NA:
            return None
        if isinstance(value, dict):
            return {str(key): json_safe(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [json_safe(item) for item in value]
        if pd.isna(value):
            return None
        return value

    def frame_records(frame: pd.DataFrame) -> list[dict]:
        """Convert a DataFrame to records with normalized missing and date values."""
        return json_safe(frame.to_dict(orient="records"))

    @app.get("/analytics")
    def analytics_page():
        """Show all analytics outputs and chart-ready series."""
        tables = {
            "Review data": analytics.load_reviews(connection),
            "Order data": analytics.load_orders(connection),
            "Average rating per restaurant": analytics.average_rating_per_restaurant(
                connection
            ),
            "Rating distribution": analytics.rating_distribution(connection)
            .rename_axis("rating")
            .reset_index(name="review_count"),
            "Rating statistics": pd.DataFrame(
                list(analytics.rating_statistics(connection).items()),
                columns=["statistic", "value"],
            ),
            "Most mentioned food items": analytics.most_mentioned_food_items(
                connection
            ),
            "Monthly review trend": analytics.monthly_review_trend(connection),
            "Review sentiment": analytics.review_sentiment(connection),
            "Complaint keyword frequency": analytics.complaint_keyword_frequency(
                connection
            ),
            "Best-selling items": analytics.best_selling_items(connection),
            "Revenue per restaurant": analytics.revenue_per_restaurant(connection),
            "Peak order hours": analytics.peak_order_hours(connection),
        }
        table_html = {
            title: frame.to_html(
                index=False,
                escape=True,
                classes="table table-striped table-hover align-middle mb-0",
                border=0,
                na_rep="—",
            )
            for title, frame in tables.items()
        }

        average_ratings = tables["Average rating per restaurant"]
        trend = tables["Monthly review trend"]
        best_sellers = tables["Best-selling items"]
        peak_hours = tables["Peak order hours"]
        chart_data = {
            "ratings": {
                "labels": average_ratings["restaurant_name"].tolist(),
                "values": average_ratings["average_rating"].tolist(),
            },
            "monthly": {
                "labels": trend["month"].tolist(),
                "values": trend["review_count"].tolist(),
            },
            "best_sellers": {
                "labels": best_sellers["menu_item_name"].tolist(),
                "values": best_sellers["quantity_sold"].tolist(),
            },
            "peak_hours": {
                "labels": peak_hours["hour"].tolist(),
                "values": peak_hours["order_count"].tolist(),
            },
        }
        return render_template(
            "analytics.html",
            tables=table_html,
            chart_data=json_safe(chart_data),
        )

    reports_output_dir = Path(__file__).parent / "reports_output"
    report_specs = {
        "sales": (reports.generate_sales_report, "sales_report"),
        "inventory": (reports.generate_inventory_report, "inventory_report"),
        "customer_feedback": (
            reports.generate_customer_feedback_report,
            "customer_feedback_report",
        ),
    }

    @app.route("/reports", methods=["GET", "POST"])
    def reports_page():
        if request.method == "POST" and request.form.get("action") == "sample_orders":
            try:
                created = reports.place_sample_orders(connection)
            except (RestaurantError, ValueError) as error:
                flash(str(error), "danger")
            else:
                message = (
                    f"Added {len(created)} sample orders."
                    if created
                    else "No sample orders were added (orders may already exist or no eligible items are available)."
                )
                flash(message, "success" if created else "info")
            return redirect(url_for("reports_page"))

        report_frames = {
            name: generator(connection, reports_output_dir)
            for name, (generator, _) in report_specs.items()
        }
        report_tables = {
            name: frame.to_html(
                index=False,
                escape=True,
                classes="table table-striped table-hover align-middle mb-0",
                border=0,
                na_rep="—",
            )
            for name, frame in report_frames.items()
        }
        report_files = {
            name: filename
            for name, (_, filename) in report_specs.items()
        }
        return render_template(
            "reports.html",
            report_tables=report_tables,
            report_files=report_files,
        )

    @app.get("/reports/download/<report_name>/<file_type>")
    def download_report(report_name: str, file_type: str):
        if report_name not in report_specs or file_type not in {"csv", "xlsx"}:
            from flask import abort

            abort(404)
        filename = f"{report_specs[report_name][1]}.{file_type}"
        return send_from_directory(
            reports_output_dir,
            filename,
            as_attachment=True,
        )

    @app.route("/scraper", methods=["GET", "POST"])
    def scraper_page():
        result = None
        url = ""
        if request.method == "POST":
            url = request.form.get("url", "").strip()
            try:
                result = scraper.scrape_website(url or None)
            except (OSError, ValueError) as error:
                flash(f"Could not load scraper results: {error}", "danger")
        return render_template("scraper.html", result=result, url=url)

    @app.errorhandler(RestaurantError)
    def handle_restaurant_error(error: RestaurantError):
        flash(str(error), "danger")
        return redirect(url_for("dashboard"))

    @app.errorhandler(ValueError)
    def handle_value_error(error: ValueError):
        flash(str(error), "danger")
        return redirect(url_for("dashboard"))

    @app.errorhandler(sqlite3.IntegrityError)
    def handle_integrity_error(error: sqlite3.IntegrityError):
        app.logger.info("Rejected database operation: %s", error)
        flash(
            "That record conflicts with existing data or is currently in use.",
            "danger",
        )
        return redirect(url_for("dashboard"))

    @app.errorhandler(404)
    def page_not_found(error):
        return render_template("404.html"), 404

    @app.errorhandler(500)
    def internal_server_error(error):
        return render_template("500.html"), 500

    return app


def _entity_model(entity: str, values: dict):
    """Build the existing dataclass used by the database create helpers."""
    model_types = {
        "restaurants": Restaurant,
        "menu-items": MenuItem,
        "customers": Customer,
        "suppliers": Supplier,
    }
    return model_types[entity](**values)


if __name__ == "__main__":
    application = create_app()
    application.run(
        host="127.0.0.1",
        port=5000,
        threaded=False,
        use_reloader=False,
    )
