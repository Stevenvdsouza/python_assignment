# Restaurant Safety System

A Python restaurant-management project with a terminal application and a Flask
web application backed by SQLite.

## Run the web application

From the folder containing the `restaurant_system` package, run:

```powershell
python -m restaurant_system.app
```

Then open <http://127.0.0.1:5000> in a browser. Install project dependencies
first if needed:

```powershell
python -m pip install -r restaurant_system/requirements.txt
```

The web application includes these pages:

- Dashboard
- Manage restaurants, menu items, customers, and suppliers
- Place orders
- Orders, billing, processing, and cancellation
- Inventory and restocking
- Recipes
- Customer reviews and sentiment
- Analytics and charts
- Sales, inventory, and customer feedback reports
- Website scraper with a local sample fallback

## Terminal application

The Flask site is an additional interface; the terminal application remains
available. Run it with:

```powershell
python -m restaurant_system.main
```

## Tests

Run the test suite from the package's parent folder:

```powershell
python -m pytest restaurant_system/tests -q
```
