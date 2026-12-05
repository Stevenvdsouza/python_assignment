"""Tests for customer-data validation and feedback extraction."""

import pytest

from restaurant_system.validators import (
    extract_complaint_keywords,
    extract_dates,
    extract_food_items,
    extract_order_ids,
    extract_rating,
    validate_email,
    validate_name,
    validate_phone,
)


@pytest.mark.parametrize(
    "value",
    ["Aarav Sharma", "Mary-Jane O'Neil", "R. Kumar", "  Ananya  "],
)
def test_validate_name_accepts_names(value: str) -> None:
    assert validate_name(value)


@pytest.mark.parametrize("value", ["", "   ", "John123", "John_Doe", "John@", None])
def test_validate_name_rejects_invalid_values(value: str | None) -> None:
    assert not validate_name(value)


@pytest.mark.parametrize("value", ["9876543210", "6123456789", "7000000000"])
def test_validate_phone_accepts_indian_mobile_numbers(value: str) -> None:
    assert validate_phone(value)


@pytest.mark.parametrize(
    "value",
    ["5876543210", "987654321", "09876543210", "+919876543210", "98A6543210", ""],
)
def test_validate_phone_rejects_invalid_values(value: str) -> None:
    assert not validate_phone(value)


@pytest.mark.parametrize("value", ["person@example.com", "first.last+tag@food.in"])
def test_validate_email_accepts_common_addresses(value: str) -> None:
    assert validate_email(value)


@pytest.mark.parametrize(
    "value", ["", "person@", "@example.com", "person@example", "two@@example.com"]
)
def test_validate_email_rejects_invalid_addresses(value: str) -> None:
    assert not validate_email(value)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Rating: 4/5", 4), ("The food gets 5 stars!", 5), ("Only 2 star", 2)],
)
def test_extract_rating(text: str, expected: int) -> None:
    assert extract_rating(text) == expected


def test_extract_rating_returns_none_when_rating_is_absent_or_invalid() -> None:
    assert extract_rating("Rated 6/5") is None
    assert extract_rating("There were 4 dishes") is None


def test_extract_food_items_uses_word_boundaries_and_feedback_order() -> None:
    menu = ["Veg Burger", "Burger", "Masala Dosa", "Dosa"]
    assert extract_food_items(
        "The masala dosa was great; the burger was cold.", menu
    ) == ["Masala Dosa", "Burger"]


def test_extract_dates_returns_only_real_dates_in_text_order() -> None:
    assert extract_dates("Ordered 2025-02-01 and delivered 5/2/2025; not 31/2/2025") == [
        "2025-02-01",
        "5/2/2025",
    ]


def test_extract_order_ids_is_case_insensitive() -> None:
    assert extract_order_ids("See ord123 and ORD45, not XORD9.") == ["ORD123", "ORD45"]


def test_extract_complaint_keywords_matches_whole_words() -> None:
    assert extract_complaint_keywords("Cold food, late delivery and rude staff.") == [
        "cold",
        "late",
        "rude",
    ]
    assert extract_complaint_keywords("The colder dish was fine.") == []
