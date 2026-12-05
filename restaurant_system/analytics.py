"""Pandas and NumPy analytics for restaurant reviews, sales, and orders."""

from collections import Counter
import re
import sqlite3

import numpy as np
import pandas as pd

if __package__:
    from .validators import extract_complaint_keywords, extract_food_items
else:
    from validators import extract_complaint_keywords, extract_food_items


POSITIVE_WORDS = {
    "amazing",
    "delicious",
    "excellent",
    "fresh",
    "friendly",
    "good",
    "great",
    "lovely",
    "nice",
    "prompt",
    "tasty",
    "wonderful",
}
NEGATIVE_WORDS = {
    "bad",
    "bland",
    "cold",
    "dirty",
    "late",
    "missing",
    "rude",
    "slow",
    "spoiled",
    "stale",
    "terrible",
    "wrong",
}
_WORD_RE = re.compile(r"\b[\w'-]+\b", re.UNICODE)


def load_reviews(connection: sqlite3.Connection) -> pd.DataFrame:
    """Load reviews with restaurant names and parsed pandas timestamps."""
    frame = pd.read_sql_query(
        """
        SELECT reviews.id, reviews.restaurant_id, restaurants.name AS restaurant_name,
               reviews.customer_id, reviews.rating, reviews.feedback, reviews.created_at
        FROM reviews
        JOIN restaurants ON restaurants.id = reviews.restaurant_id
        ORDER BY reviews.created_at, reviews.id
        """,
        connection,
    )
    frame["created_at"] = pd.to_datetime(frame["created_at"], errors="coerce")
    return frame


def load_orders(connection: sqlite3.Connection) -> pd.DataFrame:
    """Load order lines with restaurant, menu item, and parsed order timestamps."""
    frame = pd.read_sql_query(
        """
        SELECT orders.id AS order_id, orders.restaurant_id,
               restaurants.name AS restaurant_name, orders.customer_id,
               orders.status, orders.created_at, orders.total_amount,
               order_items.menu_item_id, menu_items.name AS menu_item_name,
               order_items.quantity, order_items.unit_price,
               order_items.quantity * order_items.unit_price AS line_revenue
        FROM orders
        JOIN restaurants ON restaurants.id = orders.restaurant_id
        LEFT JOIN order_items ON order_items.order_id = orders.id
        LEFT JOIN menu_items ON menu_items.id = order_items.menu_item_id
        ORDER BY orders.created_at, orders.id, order_items.id
        """,
        connection,
    )
    frame["created_at"] = pd.to_datetime(frame["created_at"], errors="coerce")
    return frame


def average_rating_per_restaurant(connection: sqlite3.Connection) -> pd.DataFrame:
    """Return each restaurant's average rating and review count."""
    restaurants = pd.read_sql_query(
        "SELECT id AS restaurant_id, name AS restaurant_name FROM restaurants "
        "ORDER BY name",
        connection,
    )
    reviews = load_reviews(connection)
    if reviews.empty:
        restaurants["average_rating"] = np.nan
        restaurants["review_count"] = 0
        return restaurants

    averages = (
        reviews.groupby(["restaurant_id", "restaurant_name"], as_index=False)
        .agg(average_rating=("rating", "mean"), review_count=("rating", "count"))
    )
    result = restaurants.merge(
        averages[["restaurant_id", "average_rating", "review_count"]],
        on="restaurant_id",
        how="left",
    )
    result["review_count"] = result["review_count"].fillna(0).astype(int)
    return result


def rating_distribution(connection: sqlite3.Connection) -> pd.Series:
    """Return counts for ratings 1 through 5, including zero-count ratings."""
    ratings = load_reviews(connection)["rating"]
    distribution = ratings.value_counts().reindex(range(1, 6), fill_value=0)
    distribution.index.name = "rating"
    distribution.name = "review_count"
    return distribution.astype(int)


def rating_statistics(connection: sqlite3.Connection) -> dict[str, float | int]:
    """Calculate rating count, NumPy standard deviation, and quartile percentiles."""
    ratings = load_reviews(connection)["rating"].dropna().to_numpy(dtype=float)
    if ratings.size == 0:
        return {
            "count": 0,
            "standard_deviation": 0.0,
            "percentile_25": 0.0,
            "percentile_50": 0.0,
            "percentile_75": 0.0,
        }
    return {
        "count": int(ratings.size),
        "standard_deviation": float(np.std(ratings)),
        "percentile_25": float(np.percentile(ratings, 25)),
        "percentile_50": float(np.percentile(ratings, 50)),
        "percentile_75": float(np.percentile(ratings, 75)),
    }


def most_mentioned_food_items(connection: sqlite3.Connection) -> pd.DataFrame:
    """Count menu items mentioned in review text using the shared validator."""
    reviews = load_reviews(connection)
    if reviews.empty:
        return pd.DataFrame(columns=["food_item", "mention_count"])
    menu_items = pd.read_sql_query(
        "SELECT name FROM menu_items ORDER BY name", connection
    )["name"].tolist()
    counts: Counter[str] = Counter()
    for feedback in reviews["feedback"].fillna(""):
        counts.update(extract_food_items(str(feedback), menu_items))
    return pd.DataFrame(
        [
            {"food_item": name, "mention_count": count}
            for name, count in counts.most_common()
        ],
        columns=["food_item", "mention_count"],
    )


def monthly_review_trend(connection: sqlite3.Connection) -> pd.DataFrame:
    """Resample reviews by calendar month, returning counts and average rating."""
    reviews = load_reviews(connection)
    columns = ["month", "review_count", "average_rating"]
    if reviews.empty or reviews["created_at"].notna().sum() == 0:
        return pd.DataFrame(columns=columns)
    dated = reviews.dropna(subset=["created_at"]).set_index("created_at")
    monthly = dated.resample("MS").agg(
        review_count=("id", "count"), average_rating=("rating", "mean")
    )
    monthly.index.name = "month"
    return monthly.reset_index()[columns]


def review_sentiment(connection: sqlite3.Connection) -> pd.DataFrame:
    """Count simple positive and negative keywords for each review."""
    reviews = load_reviews(connection)
    columns = [
        "id",
        "restaurant_id",
        "restaurant_name",
        "rating",
        "positive_word_count",
        "negative_word_count",
        "sentiment",
    ]
    if reviews.empty:
        return pd.DataFrame(columns=columns)

    results: list[dict] = []
    for review in reviews.to_dict(orient="records"):
        words = [word.casefold() for word in _WORD_RE.findall(str(review["feedback"]))]
        positive_count = sum(word in POSITIVE_WORDS for word in words)
        negative_count = sum(word in NEGATIVE_WORDS for word in words)
        if positive_count > negative_count:
            label = "positive"
        elif negative_count > positive_count:
            label = "negative"
        else:
            label = "neutral"
        results.append(
            {
                "id": review["id"],
                "restaurant_id": review["restaurant_id"],
                "restaurant_name": review["restaurant_name"],
                "rating": review["rating"],
                "positive_word_count": positive_count,
                "negative_word_count": negative_count,
                "sentiment": label,
            }
        )
    return pd.DataFrame(results, columns=columns)


def complaint_keyword_frequency(
    connection: sqlite3.Connection, restaurant_id: int | None = None
) -> pd.DataFrame:
    """Count complaint keywords using the existing feedback validator."""
    reviews = load_reviews(connection)
    if restaurant_id is not None:
        reviews = reviews[reviews["restaurant_id"] == restaurant_id]
    counts: Counter[str] = Counter()
    for feedback in reviews["feedback"].fillna(""):
        counts.update(extract_complaint_keywords(str(feedback)))
    return pd.DataFrame(
        [
            {"keyword": keyword, "mention_count": count}
            for keyword, count in counts.most_common()
        ],
        columns=["keyword", "mention_count"],
    )


def best_selling_items(connection: sqlite3.Connection) -> pd.DataFrame:
    """Rank menu items by sold quantity and revenue."""
    orders = load_orders(connection)
    columns = ["restaurant_name", "menu_item_name", "quantity_sold", "revenue"]
    if orders.empty:
        return pd.DataFrame(columns=columns)
    sold = orders[
        orders["menu_item_id"].notna()
        & orders["status"].str.casefold().ne("cancelled")
    ]
    if sold.empty:
        return pd.DataFrame(columns=columns)
    result = (
        sold.groupby(["restaurant_name", "menu_item_name"], as_index=False)
        .agg(quantity_sold=("quantity", "sum"), revenue=("line_revenue", "sum"))
        .sort_values(["quantity_sold", "revenue"], ascending=[False, False])
        .reset_index(drop=True)
    )
    result["quantity_sold"] = result["quantity_sold"].astype(int)
    return result[columns]


def revenue_per_restaurant(connection: sqlite3.Connection) -> pd.DataFrame:
    """Return total non-cancelled order revenue per restaurant, including zeros."""
    restaurants = pd.read_sql_query(
        "SELECT id AS restaurant_id, name AS restaurant_name FROM restaurants "
        "ORDER BY name",
        connection,
    )
    orders = pd.read_sql_query(
        """
        SELECT restaurant_id, COUNT(*) AS order_count,
               SUM(total_amount) AS revenue
        FROM orders
        WHERE lower(status) != 'cancelled'
        GROUP BY restaurant_id
        """,
        connection,
    )
    result = restaurants.merge(orders, on="restaurant_id", how="left")
    result["order_count"] = result["order_count"].fillna(0).astype(int)
    result["revenue"] = result["revenue"].fillna(0.0)
    return result


def peak_order_hours(connection: sqlite3.Connection) -> pd.DataFrame:
    """Count non-cancelled orders by hour of day (0 through 23)."""
    orders = pd.read_sql_query(
        """
        SELECT created_at FROM orders
        WHERE lower(status) != 'cancelled'
        """,
        connection,
    )
    columns = ["hour", "order_count"]
    if orders.empty:
        return pd.DataFrame(columns=columns)
    timestamps = pd.to_datetime(orders["created_at"], errors="coerce").dropna()
    if timestamps.empty:
        return pd.DataFrame(columns=columns)
    counts = timestamps.dt.hour.value_counts().sort_index()
    return pd.DataFrame(
        {"hour": counts.index.astype(int), "order_count": counts.values.astype(int)}
    ).reset_index(drop=True)
