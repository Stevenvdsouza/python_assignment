"""Domain-specific exceptions used by the restaurant system."""


class RestaurantError(Exception):
    """Base class for expected restaurant-system errors."""


class InvalidOrderError(RestaurantError):
    """Raised when an order is malformed or cannot be processed."""


class ItemUnavailableError(RestaurantError):
    """Raised when an order contains a menu item that is unavailable."""


class InsufficientStockError(RestaurantError):
    """Raised when inventory cannot satisfy an order."""


class ValidationError(RestaurantError):
    """Raised by application workflows when user-provided data is invalid."""
