"""Dataclasses representing the main restaurant-system records."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Restaurant:
    """A restaurant and its basic contact information."""

    name: str
    address: str = ""
    phone: str = ""
    email: str = ""
    id: int | None = None


@dataclass
class MenuItem:
    """A dish sold by a restaurant."""

    name: str
    price: float
    restaurant_id: int | None = None
    description: str = ""
    available: bool = True
    id: int | None = None


@dataclass
class Customer:
    """A customer and their contact information."""

    name: str
    phone: str
    email: str = ""
    address: str = ""
    id: int | None = None


@dataclass
class Supplier:
    """A supplier that can provide ingredients."""

    name: str
    phone: str = ""
    email: str = ""
    address: str = ""
    id: int | None = None


@dataclass
class Ingredient:
    """An ingredient currently tracked in restaurant inventory."""

    name: str
    quantity: float
    unit: str
    supplier_id: int | None = None
    reorder_level: float = 0.0
    id: int | None = None


@dataclass
class Order:
    """A customer's order, with item quantities keyed by menu-item name."""

    customer_id: int
    restaurant_id: int
    items: dict[str, int] = field(default_factory=dict)
    total_amount: float = 0.0
    status: str = "pending"
    created_at: datetime = field(default_factory=datetime.now)
    id: int | None = None


@dataclass
class Review:
    """Customer feedback for a restaurant."""

    customer_id: int
    restaurant_id: int
    rating: int
    feedback: str
    created_at: datetime = field(default_factory=datetime.now)
    id: int | None = None
