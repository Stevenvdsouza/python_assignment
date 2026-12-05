"""Ingredient stock checks, supplier shortage reports, and restocking."""

import sqlite3
import math

if __package__:
    from .database import update_ingredient
else:
    from database import update_ingredient


def refresh_menu_availability(connection: sqlite3.Connection) -> None:
    """Mark recipe-backed dishes unavailable when stock cannot cover one serving."""
    connection.execute(
        """
        UPDATE menu_items
        SET available = CASE
            WHEN EXISTS (
                SELECT 1
                FROM recipes
                JOIN ingredients ON ingredients.id = recipes.ingredient_id
                WHERE recipes.menu_item_id = menu_items.id
                  AND ingredients.quantity < recipes.quantity
            ) THEN 0
            ELSE 1
        END
        WHERE EXISTS (
            SELECT 1 FROM recipes WHERE recipes.menu_item_id = menu_items.id
        )
        """
    )


def check_low_stock(connection: sqlite3.Connection) -> list[dict]:
    """Return ingredients at or below reorder level with supplier contact details."""
    rows = connection.execute(
        """
        SELECT ingredients.id, ingredients.name, ingredients.quantity,
               ingredients.unit, ingredients.reorder_level,
               suppliers.id AS supplier_id, suppliers.name AS supplier_name,
               suppliers.phone AS supplier_phone, suppliers.email AS supplier_email
        FROM ingredients
        LEFT JOIN suppliers ON suppliers.id = ingredients.supplier_id
        WHERE ingredients.quantity <= ingredients.reorder_level
        ORDER BY ingredients.name
        """
    ).fetchall()
    return [dict(row) for row in rows]


def get_shortages(connection: sqlite3.Connection) -> list[dict]:
    """List low-stock ingredients and the supplier to contact for each one."""
    return check_low_stock(connection)


def restock_ingredient(
    connection: sqlite3.Connection, ingredient_id: int, quantity: float
) -> float:
    """Add positive stock and refresh menu availability; return the new quantity."""
    if not isinstance(quantity, (int, float)) or not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("Restock quantity must be greater than zero")

    with connection:
        ingredient = connection.execute(
            "SELECT quantity FROM ingredients WHERE id = ?", (ingredient_id,)
        ).fetchone()
        if ingredient is None:
            raise ValueError(f"Ingredient {ingredient_id} does not exist")
        new_quantity = float(ingredient["quantity"]) + quantity
        if not update_ingredient(connection, ingredient_id, quantity=new_quantity):
            raise RuntimeError(f"Could not update ingredient {ingredient_id}")
        refresh_menu_availability(connection)
    return new_quantity


def get_inventory(connection: sqlite3.Connection) -> list[dict]:
    """Return current stock with associated supplier names."""
    rows = connection.execute(
        """
        SELECT ingredients.*, suppliers.name AS supplier_name,
               suppliers.phone AS supplier_phone
        FROM ingredients
        LEFT JOIN suppliers ON suppliers.id = ingredients.supplier_id
        ORDER BY ingredients.name
        """
    ).fetchall()
    return [dict(row) for row in rows]
