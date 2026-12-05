"""Tests for review and order analytics."""

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from restaurant_system.analytics import (
    average_rating_per_restaurant,
    best_selling_items,
    complaint_keyword_frequency,
    load_orders,
    load_reviews,
    monthly_review_trend,
    most_mentioned_food_items,
    peak_order_hours,
    rating_distribution,
    rating_statistics,
    revenue_per_restaurant,
    review_sentiment,
)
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
)
from restaurant_system.models import (
    Customer,
    Ingredient,
    MenuItem,
    Order,
    Restaurant,
    Review,
)


@pytest.fixture
def connection(tmp_path):
    """Provide an isolated SQLite database with review and order data."""
    conn = connect_database(tmp_path / "analytics_test.db")
    restaurant_id = create_restaurant(conn, Restaurant("Analytics Cafe"))
    no_review_id = create_restaurant(conn, Restaurant("Quiet Cafe"))
    customer_id = create_customer(conn, Customer("Asha Rao", "9876543210"))
    ingredient_id = create_ingredient(conn, Ingredient("Rice", 20, "kg"))
    menu_item_id = create_menu_item(
        conn, MenuItem("Rice Bowl", 200, restaurant_id)
    )
    create_recipe(conn, menu_item_id, ingredient_id, 0.5)
    create_review(
        conn,
        Review(
            customer_id,
            restaurant_id,
            5,
            "The Rice Bowl was delicious and fresh.",
            datetime(2025, 1, 15, 11),
        ),
    )
    create_review(
        conn,
        Review(
            customer_id,
            restaurant_id,
            2,
            "The Rice Bowl was cold and late.",
            datetime(2025, 2, 10, 14),
        ),
    )
    first_order_id = create_order(
        conn,
        Order(
            customer_id,
            restaurant_id,
            total_amount=420,
            status="Placed",
            created_at=datetime(2025, 1, 15, 13),
        ),
    )
    create_order_item(conn, first_order_id, menu_item_id, 2, 200)
    second_order_id = create_order(
        conn,
        Order(
            customer_id,
            restaurant_id,
            total_amount=210,
            status="Cancelled",
            created_at=datetime(2025, 1, 15, 18),
        ),
    )
    create_order_item(conn, second_order_id, menu_item_id, 1, 200)
    yield conn, restaurant_id, no_review_id
    conn.close()


def test_load_functions_return_parsed_dataframes(connection) -> None:
    conn, _, _ = connection
    reviews = load_reviews(conn)
    orders = load_orders(conn)
    assert isinstance(reviews, pd.DataFrame)
    assert isinstance(reviews.loc[0, "created_at"], pd.Timestamp)
    assert isinstance(orders, pd.DataFrame)
    assert isinstance(orders.loc[0, "created_at"], pd.Timestamp)


def test_average_ratings_include_restaurants_without_reviews(connection) -> None:
    conn, restaurant_id, no_review_id = connection
    averages = average_rating_per_restaurant(conn).set_index("restaurant_id")
    assert averages.loc[restaurant_id, "average_rating"] == pytest.approx(3.5)
    assert averages.loc[restaurant_id, "review_count"] == 2
    assert averages.loc[no_review_id, "review_count"] == 0
    assert pd.isna(averages.loc[no_review_id, "average_rating"])


def test_rating_distribution_and_numpy_statistics(connection) -> None:
    conn, _, _ = connection
    assert rating_distribution(conn).to_dict() == {
        1: 0,
        2: 1,
        3: 0,
        4: 0,
        5: 1,
    }
    stats = rating_statistics(conn)
    assert stats["standard_deviation"] == pytest.approx(np.std([5, 2]))
    assert stats["percentile_50"] == pytest.approx(3.5)


def test_food_mentions_complaints_and_keyword_sentiment(connection) -> None:
    conn, _, _ = connection
    foods = most_mentioned_food_items(conn)
    assert foods.iloc[0]["food_item"] == "Rice Bowl"
    assert foods.iloc[0]["mention_count"] == 2
    complaints = complaint_keyword_frequency(conn).set_index("keyword")
    assert complaints.loc["cold", "mention_count"] == 1
    assert complaints.loc["late", "mention_count"] == 1
    sentiment = review_sentiment(conn)
    assert sentiment["sentiment"].tolist() == ["positive", "negative"]


def test_monthly_review_trend_resamples_monthly(connection) -> None:
    conn, _, _ = connection
    trend = monthly_review_trend(conn)
    assert trend["review_count"].tolist() == [1, 1]
    assert trend["month"].dt.strftime("%Y-%m").tolist() == ["2025-01", "2025-02"]


def test_sales_and_order_hour_analytics_ignore_cancelled_orders(connection) -> None:
    conn, restaurant_id, _ = connection
    best_sellers = best_selling_items(conn)
    assert best_sellers.iloc[0]["quantity_sold"] == 2
    assert best_sellers.iloc[0]["revenue"] == 400
    revenue = revenue_per_restaurant(conn).set_index("restaurant_id")
    assert revenue.loc[restaurant_id, "revenue"] == 420
    assert revenue.loc[restaurant_id, "order_count"] == 1
    assert peak_order_hours(conn).to_dict("records") == [
        {"hour": 13, "order_count": 1}
    ]


def test_empty_reviews_and_orders_are_handled(tmp_path) -> None:
    connection = connect_database(tmp_path / "empty.db")
    try:
        assert load_reviews(connection).empty
        assert load_orders(connection).empty
        assert average_rating_per_restaurant(connection).empty
        assert rating_distribution(connection).sum() == 0
        assert rating_statistics(connection)["count"] == 0
        assert most_mentioned_food_items(connection).empty
        assert monthly_review_trend(connection).empty
        assert review_sentiment(connection).empty
        assert complaint_keyword_frequency(connection).empty
        assert best_selling_items(connection).empty
        assert revenue_per_restaurant(connection).empty
        assert peak_order_hours(connection).empty
    finally:
        connection.close()
