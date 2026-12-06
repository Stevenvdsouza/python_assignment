"""Transactional order placement, queue processing, cancellation, and billing."""

import heapq
import math
import sqlite3
from collections import deque
from datetime import datetime

if __package__:
    from . import database
    from .exceptions import (
        InsufficientStockError,
        InvalidOrderError,
        ItemUnavailableError,
    )
    from .inventory import refresh_menu_availability
    from .models import Order
else:
    import database
    from exceptions import InsufficientStockError, InvalidOrderError, ItemUnavailableError
    from inventory import refresh_menu_availability
    from models import Order


GST_RATE = 0.05
_VALID_TRANSITIONS = {
    "Placed": "Preparing",
    "Preparing": "Served",
    "Served": "Billed",
}


class OrderManager:
    """Manage a database connection and in-memory order-processing structures."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.normal_order_queue: deque[int] = deque()
        self.priority_order_queue: list[tuple[int, int, int]] = []
        self.undo_stack: list[int] = []
        self._priority_sequence = 0

    def place_order(
        self,
        customer_id: int,
        restaurant_id: int,
        items: dict[str | int, int],
        discount: float = 0.0,
        priority: bool = False,
        priority_level: int = 0,
    ) -> dict:
        """Validate, stock, persist, enqueue, and print an order bill.

        Item keys may be menu-item IDs or names belonging to the selected
        restaurant. A discount is a fixed currency amount applied after GST.
        """
        if not isinstance(items, dict) or not items:
            raise InvalidOrderError("An order must contain at least one menu item")
        if (
            not isinstance(discount, (int, float))
            or not math.isfinite(discount)
            or discount < 0
        ):
            raise InvalidOrderError("Discount must be a non-negative amount")

        if database.get_restaurant(self.connection, restaurant_id) is None:
            raise InvalidOrderError(f"Restaurant {restaurant_id} does not exist")
        if database.get_customer(self.connection, customer_id) is None:
            raise InvalidOrderError(f"Customer {customer_id} does not exist")

        item_ids_seen: set[int] = set()
        resolved_items: dict[int, int] = {}
        menu_item_rows: dict[int, dict] = {}
        for item_key, quantity in items.items():
            if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                raise InvalidOrderError("Each item quantity must be a positive integer")
            menu_item = self._find_menu_item(restaurant_id, item_key)
            if menu_item is None:
                raise InvalidOrderError(f"Menu item {item_key!r} does not exist")
            menu_item_id = int(menu_item["id"])
            if menu_item_id in item_ids_seen:
                raise InvalidOrderError("The same menu item was supplied more than once")
            item_ids_seen.add(menu_item_id)
            if not menu_item["available"]:
                raise ItemUnavailableError(f"{menu_item['name']} is unavailable")
            resolved_items[menu_item_id] = quantity
            menu_item_rows[menu_item_id] = menu_item

        stock_needed = self._get_stock_requirements(resolved_items)
        self._check_stock(stock_needed)

        subtotal = sum(
            float(menu_item_rows[item_id]["price"]) * quantity
            for item_id, quantity in resolved_items.items()
        )
        gst = round(subtotal * GST_RATE, 2)
        if discount > subtotal + gst:
            raise InvalidOrderError("Discount cannot exceed the bill total")
        total = round(subtotal + gst - discount, 2)

        order = Order(
            customer_id=customer_id,
            restaurant_id=restaurant_id,
            items={str(item_id): quantity for item_id, quantity in resolved_items.items()},
            total_amount=total,
            status="Placed",
            created_at=datetime.now(),
        )
        with self.connection:
            self._check_stock(stock_needed)
            for ingredient_id, quantity_needed in stock_needed.items():
                cursor = self.connection.execute(
                    """
                    UPDATE ingredients
                    SET quantity = quantity - ?
                    WHERE id = ? AND quantity >= ?
                    """,
                    (quantity_needed, ingredient_id, quantity_needed),
                )
                if cursor.rowcount != 1:
                    ingredient = self.connection.execute(
                        "SELECT name FROM ingredients WHERE id = ?", (ingredient_id,)
                    ).fetchone()
                    name = ingredient["name"] if ingredient else str(ingredient_id)
                    raise InsufficientStockError(f"Insufficient stock for {name}")

            order_id = database.create_order(self.connection, order)
            for menu_item_id, quantity in resolved_items.items():
                database.create_order_item(
                    self.connection,
                    order_id,
                    menu_item_id,
                    quantity,
                    float(menu_item_rows[menu_item_id]["price"]),
                )
            refresh_menu_availability(self.connection)

        self.undo_stack.append(order_id)
        if priority:
            heapq.heappush(
                self.priority_order_queue,
                (priority_level, self._priority_sequence, order_id),
            )
            self._priority_sequence += 1
        else:
            self.normal_order_queue.append(order_id)

        bill = {
            "order_id": order_id,
            "subtotal": round(subtotal, 2),
            "gst": gst,
            "discount": round(float(discount), 2),
            "total": total,
        }
        self._print_bill(bill, menu_item_rows, resolved_items)
        return bill

    def cancel_order(self, order_id: int | None = None) -> bool:
        """Cancel the latest placed order (or a specified top-of-stack order)."""
        if not self.undo_stack:
            return False
        target_id = self.undo_stack[-1]
        if order_id is not None and order_id != target_id:
            raise InvalidOrderError("Orders must be cancelled in reverse placement order")

        order = database.get_order(self.connection, target_id)
        if order is None or order["status"] != "Placed":
            raise InvalidOrderError("Only a placed order can be cancelled")
        stock_to_restore = self._get_order_stock_requirements(target_id)
        with self.connection:
            for ingredient_id, quantity in stock_to_restore.items():
                self.connection.execute(
                    "UPDATE ingredients SET quantity = quantity + ? WHERE id = ?",
                    (quantity, ingredient_id),
                )
            if not database.update_order(self.connection, target_id, status="Cancelled"):
                raise InvalidOrderError(f"Order {target_id} does not exist")
            refresh_menu_availability(self.connection)
        self.undo_stack.pop()
        return True

    def cancel_placed_order(self, order_id: int) -> bool:
        """Cancel any placed order and restore its recipe ingredient stock."""
        order = database.get_order(self.connection, order_id)
        if order is None or order["status"] != "Placed":
            raise InvalidOrderError("Only a placed order can be cancelled")

        stock_to_restore = self._get_order_stock_requirements(order_id)
        with self.connection:
            for ingredient_id, quantity in stock_to_restore.items():
                self.connection.execute(
                    "UPDATE ingredients SET quantity = quantity + ? WHERE id = ?",
                    (quantity, ingredient_id),
                )
            if not database.update_order(self.connection, order_id, status="Cancelled"):
                raise InvalidOrderError(f"Order {order_id} does not exist")
            refresh_menu_availability(self.connection)

        if order_id in self.undo_stack:
            self.undo_stack.remove(order_id)
        return True

    def next_order(self) -> dict | None:
        """Dequeue the next active order, preferring priority by lowest level."""
        while self.priority_order_queue or self.normal_order_queue:
            if self.priority_order_queue:
                _, _, order_id = heapq.heappop(self.priority_order_queue)
            else:
                order_id = self.normal_order_queue.popleft()
            order = database.get_order(self.connection, order_id)
            if order is not None and order["status"] == "Placed":
                return order
        return None

    def update_status(self, order_id: int, new_status: str) -> bool:
        """Advance an order by one permitted status step."""
        order = database.get_order(self.connection, order_id)
        if order is None:
            raise InvalidOrderError(f"Order {order_id} does not exist")
        expected_status = _VALID_TRANSITIONS.get(order["status"])
        if new_status != expected_status:
            raise InvalidOrderError(
                f"Invalid status transition: {order['status']} -> {new_status}"
            )
        updated = database.update_order(self.connection, order_id, status=new_status)
        if new_status == "Preparing" and order_id in self.undo_stack:
            self.undo_stack.remove(order_id)
        return updated

    def generate_bill(self, order_id: int, discount: float = 0.0) -> dict:
        """Calculate and print a bill for an existing order."""
        order = database.get_order(self.connection, order_id)
        if order is None:
            raise InvalidOrderError(f"Order {order_id} does not exist")
        lines = self.connection.execute(
            """
            SELECT order_items.*, menu_items.name AS menu_item_name
            FROM order_items
            JOIN menu_items ON menu_items.id = order_items.menu_item_id
            WHERE order_items.order_id = ?
            ORDER BY order_items.id
            """,
            (order_id,),
        ).fetchall()
        lines = [dict(line) for line in lines]
        if not lines:
            raise InvalidOrderError(f"Order {order_id} has no items")
        subtotal = round(
            sum(float(line["unit_price"]) * line["quantity"] for line in lines), 2
        )
        gst = round(subtotal * GST_RATE, 2)
        if discount < 0 or discount > subtotal + gst:
            raise InvalidOrderError("Discount must be between zero and the bill total")
        bill = {
            "order_id": order_id,
            "subtotal": subtotal,
            "gst": gst,
            "discount": round(float(discount), 2),
            "total": round(subtotal + gst - discount, 2),
        }
        self._print_bill_from_lines(bill, lines)
        return bill

    def _find_menu_item(self, restaurant_id: int, item_key: str | int) -> dict | None:
        if isinstance(item_key, bool):
            return None
        if isinstance(item_key, int):
            menu_item = database.get_menu_item(self.connection, item_key)
            if menu_item and menu_item["restaurant_id"] == restaurant_id:
                return menu_item
            return None
        if isinstance(item_key, str) and item_key.strip():
            row = self.connection.execute(
                """
                SELECT * FROM menu_items
                WHERE restaurant_id = ? AND name = ? COLLATE NOCASE
                """,
                (restaurant_id, item_key.strip()),
            ).fetchone()
            return dict(row) if row is not None else None
        return None

    def _get_stock_requirements(self, items: dict[int, int]) -> dict[int, float]:
        stock_needed: dict[int, float] = {}
        for menu_item_id, order_quantity in items.items():
            recipes = database.list_recipes(self.connection, menu_item_id)
            for recipe in recipes:
                ingredient_id = int(recipe["ingredient_id"])
                stock_needed[ingredient_id] = stock_needed.get(ingredient_id, 0.0) + (
                    float(recipe["quantity"]) * order_quantity
                )
        return stock_needed

    def _check_stock(self, stock_needed: dict[int, float]) -> None:
        for ingredient_id, quantity_needed in stock_needed.items():
            ingredient = self.connection.execute(
                "SELECT name, quantity FROM ingredients WHERE id = ?",
                (ingredient_id,),
            ).fetchone()
            if ingredient is None or float(ingredient["quantity"]) < quantity_needed:
                ingredient_name = ingredient["name"] if ingredient else str(ingredient_id)
                available = float(ingredient["quantity"]) if ingredient else 0.0
                raise InsufficientStockError(
                    f"Insufficient stock for {ingredient_name}: "
                    f"need {quantity_needed:g}, have {available:g}"
                )

    def _get_order_stock_requirements(self, order_id: int) -> dict[int, float]:
        order_items = database.list_order_items(self.connection, order_id)
        quantities = {
            int(row["menu_item_id"]): int(row["quantity"]) for row in order_items
        }
        return self._get_stock_requirements(quantities)

    @staticmethod
    def _print_bill(
        bill: dict,
        menu_item_rows: dict[int, dict],
        items: dict[int, int],
    ) -> None:
        print(f"\n{'=' * 38}")
        print(f"Bill for Order #{bill['order_id']}")
        print(f"{'-' * 38}")
        for item_id, quantity in items.items():
            item = menu_item_rows[item_id]
            print(
                f"{item['name']:<24} x {quantity:<3} "
                f"Rs. {float(item['price']) * quantity:>8.2f}"
            )
        OrderManager._print_bill_totals(bill)

    @staticmethod
    def _print_bill_from_lines(bill: dict, lines: list[dict]) -> None:
        print(f"\n{'=' * 38}")
        print(f"Bill for Order #{bill['order_id']}")
        print(f"{'-' * 38}")
        for line in lines:
            print(
                f"{line['menu_item_name']:<24} x {line['quantity']:<3} "
                f"Rs. {float(line['unit_price']) * line['quantity']:>8.2f}"
            )
        OrderManager._print_bill_totals(bill)

    @staticmethod
    def _print_bill_totals(bill: dict) -> None:
        print(f"{'-' * 38}")
        print(f"{'Subtotal':<24} Rs. {bill['subtotal']:>8.2f}")
        print(f"{'GST (5%)':<24} Rs. {bill['gst']:>8.2f}")
        print(f"{'Discount':<24} Rs. {bill['discount']:>8.2f}")
        print(f"{'Total':<24} Rs. {bill['total']:>8.2f}")
        print(f"{'=' * 38}\n")
