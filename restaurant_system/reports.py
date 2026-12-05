"""Terminal and CSV/Excel reports for restaurant operations."""

from pathlib import Path
import sqlite3

import pandas as pd

if __package__:
    from . import analytics, database
    from .inventory import get_inventory, get_shortages
    from .order_manager import OrderManager
else:
    import analytics
    import database
    from inventory import get_inventory, get_shortages
    from order_manager import OrderManager


DEFAULT_REPORTS_DIR = Path(__file__).parent / "reports_output"


def _export_report(
    frame: pd.DataFrame, report_name: str, output_dir: str | Path
) -> tuple[Path, Path]:
    """Write one report to CSV and Excel and return both output paths."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    csv_path = directory / f"{report_name}.csv"
    excel_path = directory / f"{report_name}.xlsx"
    frame.to_csv(csv_path, index=False)
    frame.to_excel(excel_path, index=False)
    return csv_path, excel_path


def _print_report(title: str, frame: pd.DataFrame) -> None:
    """Print a title and a readable DataFrame table."""
    print(f"\n{title}")
    print("=" * len(title))
    if frame.empty:
        print("No data available.")
    else:
        print(frame.to_string(index=False))


def generate_sales_report(
    connection: sqlite3.Connection,
    output_dir: str | Path = DEFAULT_REPORTS_DIR,
) -> pd.DataFrame:
    """Print and export restaurant-wise order counts and sales revenue."""
    report = analytics.revenue_per_restaurant(connection)
    _print_report("Restaurant-wise Sales Report", report)
    _export_report(report, "sales_report", output_dir)
    return report


def generate_inventory_report(
    connection: sqlite3.Connection,
    output_dir: str | Path = DEFAULT_REPORTS_DIR,
) -> pd.DataFrame:
    """Print and export stock levels, shortage flags, and supplier contacts."""
    inventory = pd.DataFrame(
        get_inventory(connection),
        columns=[
            "id",
            "name",
            "quantity",
            "unit",
            "supplier_id",
            "reorder_level",
            "supplier_name",
            "supplier_phone",
        ],
    )
    shortage_ids = {row["id"] for row in get_shortages(connection)}
    if inventory.empty:
        inventory["low_stock"] = pd.Series(dtype=bool)
    else:
        inventory["low_stock"] = inventory["id"].isin(shortage_ids)
    _print_report("Inventory and Supplier Shortages Report", inventory)
    _export_report(inventory, "inventory_report", output_dir)
    return inventory


def generate_customer_feedback_report(
    connection: sqlite3.Connection,
    output_dir: str | Path = DEFAULT_REPORTS_DIR,
) -> pd.DataFrame:
    """Print and export restaurant review metrics, sentiment, and complaints."""
    ratings = analytics.average_rating_per_restaurant(connection)
    sentiments = analytics.review_sentiment(connection)
    if sentiments.empty:
        sentiment_counts = pd.DataFrame(
            columns=["restaurant_id", "positive_reviews", "negative_reviews"]
        )
    else:
        sentiment_counts = (
            sentiments.assign(
                is_positive=sentiments["sentiment"].eq("positive"),
                is_negative=sentiments["sentiment"].eq("negative"),
            )
            .groupby("restaurant_id", as_index=False)
            .agg(
                positive_reviews=("is_positive", "sum"),
                negative_reviews=("is_negative", "sum"),
            )
        )
    report = ratings.merge(sentiment_counts, on="restaurant_id", how="left")
    for column in ("positive_reviews", "negative_reviews"):
        report[column] = report[column].fillna(0).astype(int)

    keyword_summaries: dict[int, str] = {}
    for restaurant_id in report["restaurant_id"]:
        keyword_counts = analytics.complaint_keyword_frequency(
            connection, int(restaurant_id)
        )
        keyword_summaries[int(restaurant_id)] = ", ".join(
            f"{row.keyword}: {row.mention_count}"
            for row in keyword_counts.itertuples(index=False)
        )
    report["complaint_keywords"] = report["restaurant_id"].map(keyword_summaries)
    _print_report("Customer Feedback Report", report)
    _export_report(report, "customer_feedback_report", output_dir)
    return report


def generate_all_reports(
    connection: sqlite3.Connection,
    output_dir: str | Path = DEFAULT_REPORTS_DIR,
) -> dict[str, pd.DataFrame]:
    """Generate, print, and export the three standard reports."""
    return {
        "sales": generate_sales_report(connection, output_dir),
        "inventory": generate_inventory_report(connection, output_dir),
        "customer_feedback": generate_customer_feedback_report(connection, output_dir),
    }


def place_sample_orders(
    connection: sqlite3.Connection, order_count: int = 3
) -> list[dict]:
    """Place a few real sample orders through OrderManager if none exist yet."""
    if order_count < 0:
        raise ValueError("order_count must not be negative")
    existing_orders = connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    if existing_orders or order_count == 0:
        return []

    customers = database.list_customers(connection)
    menu_items = connection.execute(
        """
        SELECT menu_items.id, menu_items.restaurant_id, menu_items.name,
               menu_items.available
        FROM menu_items
        ORDER BY menu_items.restaurant_id, menu_items.id
        """
    ).fetchall()
    if not customers or not menu_items:
        return []

    stock_remaining = {
        row["id"]: float(row["quantity"])
        for row in connection.execute("SELECT id, quantity FROM ingredients")
    }
    candidates: list[tuple[int, int]] = []
    eligible_items: list[tuple[int, int, dict[int, float]]] = []
    for item in menu_items:
        if not item["available"]:
            continue
        recipes = database.list_recipes(connection, item["id"])
        needed = {row["ingredient_id"]: float(row["quantity"]) for row in recipes}
        eligible_items.append((item["id"], item["restaurant_id"], needed))

    while eligible_items and len(candidates) < order_count:
        made_progress = False
        for menu_item_id, restaurant_id, needed in eligible_items:
            if not all(
                stock_remaining.get(ingredient_id, 0) >= qty
                for ingredient_id, qty in needed.items()
            ):
                continue
            candidates.append((menu_item_id, restaurant_id))
            for ingredient_id, qty in needed.items():
                stock_remaining[ingredient_id] -= qty
            made_progress = True
            if len(candidates) >= order_count:
                break
        if not made_progress:
            break
    if not candidates:
        return []

    manager = OrderManager(connection)
    bills: list[dict] = []
    for index, (menu_item_id, restaurant_id) in enumerate(candidates):
        customer_id = customers[index % len(customers)]["id"]
        bill = manager.place_order(
            customer_id=customer_id,
            restaurant_id=restaurant_id,
            items={menu_item_id: 1},
        )
        bills.append(bill)
    return bills
