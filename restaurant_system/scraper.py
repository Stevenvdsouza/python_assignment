"""Robots-aware restaurant website scraping with a local HTML fallback."""

import csv
import json
from pathlib import Path
import urllib.robotparser
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup


DATA_DIR = Path(__file__).parent / "data"
DEFAULT_FALLBACK_FILE = DATA_DIR / "sample_restaurant.html"
USER_AGENT = "RestaurantSafetyStudentProject/1.0"
REQUEST_TIMEOUT = 10


def parse_restaurant_html(html: str) -> dict:
    """Extract restaurant details, menu rows, and safety guidelines from HTML."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1")
    restaurant_name = heading.get_text(" ", strip=True) if heading else ""

    info: dict[str, str] = {"name": restaurant_name}
    for field_name in ("address", "phone", "email", "hours"):
        element = soup.select_one(f".{field_name}, [itemprop='{field_name}']")
        if element:
            info[field_name] = element.get_text(" ", strip=True)
    if not info.get("address"):
        address = soup.find("address")
        if address:
            info["address"] = address.get_text(" ", strip=True)
    if not info.get("email"):
        email_link = soup.select_one("a[href^='mailto:']")
        if email_link:
            info["email"] = email_link.get("href", "").removeprefix("mailto:")

    menu: list[dict[str, str]] = []
    menu_table = soup.select_one("table#menu") or soup.find("table")
    if menu_table:
        rows = menu_table.find_all("tr")
        headers = [
            cell.get_text(" ", strip=True).casefold()
            for cell in rows[0].find_all(["th", "td"])
        ] if rows else []
        for row in rows[1:] if headers else rows:
            cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
            if not cells or not any(cells):
                continue
            lowered_headers = headers or ["name", "description", "price"]
            values = {
                lowered_headers[index]: cell
                for index, cell in enumerate(cells)
                if index < len(lowered_headers)
            }
            item_name = _first_value(values, ("item", "name", "menu item", "dish"))
            if not item_name:
                continue
            menu.append(
                {
                    "name": item_name,
                    "description": _first_value(values, ("description", "details")),
                    "price": _first_value(values, ("price", "price (inr)", "cost")),
                }
            )

    guidelines: list[str] = []
    for section in soup.find_all(["section", "div"]):
        heading = section.find(["h2", "h3"])
        if heading and "safety" in heading.get_text(" ", strip=True).casefold():
            guidelines.extend(
                item.get_text(" ", strip=True) for item in section.find_all("li")
            )
    if not guidelines:
        guidelines = [
            item.get_text(" ", strip=True)
            for item in soup.select("#food-safety-guidelines li")
        ]

    return {
        "restaurant": info,
        "menu": menu,
        "food_safety_guidelines": guidelines,
    }


def _first_value(values: dict[str, str], options: tuple[str, ...]) -> str:
    for key, value in values.items():
        if any(option in key for option in options):
            return value
    return ""


def _check_robots(url: str, user_agent: str) -> tuple[bool, str]:
    """Fetch and evaluate robots.txt before making the page request."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False, "URL must use http or https"
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    response = requests.get(
        robots_url,
        headers={"User-Agent": user_agent},
        timeout=REQUEST_TIMEOUT,
    )
    if response.status_code in {401, 403}:
        return False, "robots.txt is not publicly accessible; skipping the website"
    if response.status_code == 404:
        return True, "robots.txt was not found; no crawl restrictions were published"
    response.raise_for_status()

    parser = urllib.robotparser.RobotFileParser()
    parser.set_url(robots_url)
    parser.parse(response.text.splitlines())
    allowed = parser.can_fetch(user_agent, url)
    return allowed, "Allowed by robots.txt" if allowed else "Disallowed by robots.txt"


def _load_fallback(fallback_file: str | Path) -> dict:
    path = Path(fallback_file)
    html = path.read_text(encoding="utf-8")
    result = parse_restaurant_html(html)
    result["source"] = f"local fallback: {path.name}"
    return result


def _save_results(result: dict, output_dir: str | Path) -> None:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "scraped_restaurant_data.json"
    with json_path.open("w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    restaurant = result.get("restaurant", {})
    with (directory / "scraped_restaurant_info.csv").open(
        "w", encoding="utf-8", newline=""
    ) as file:
        writer = csv.DictWriter(file, fieldnames=list(restaurant) or ["name"])
        writer.writeheader()
        writer.writerow(restaurant)

    menu = result.get("menu", [])
    menu_fields = ["name", "description", "price"]
    with (directory / "scraped_menu.csv").open(
        "w", encoding="utf-8", newline=""
    ) as file:
        writer = csv.DictWriter(file, fieldnames=menu_fields)
        writer.writeheader()
        writer.writerows(menu)

    with (directory / "food_safety_guidelines.csv").open(
        "w", encoding="utf-8", newline=""
    ) as file:
        writer = csv.writer(file)
        writer.writerow(["guideline"])
        writer.writerows([[guideline] for guideline in result.get("food_safety_guidelines", [])])


def scrape_website(
    url: str | None = None,
    output_dir: str | Path = DATA_DIR,
    fallback_file: str | Path = DEFAULT_FALLBACK_FILE,
    user_agent: str = USER_AGENT,
) -> dict:
    """Scrape a robots-permitted URL or parse local sample HTML on failure.

    Network and HTTP errors never prevent the local fallback from being used.
    The returned data includes ``source`` and, if applicable, ``message``.
    """
    result: dict
    if not url or not url.strip():
        result = _load_fallback(fallback_file)
        result["message"] = "No URL supplied; used the local sample."
    else:
        try:
            allowed, reason = _check_robots(url.strip(), user_agent)
            if not allowed:
                result = _load_fallback(fallback_file)
                result["message"] = f"{reason}; used the local sample."
            else:
                response = requests.get(
                    url.strip(),
                    headers={"User-Agent": user_agent},
                    timeout=REQUEST_TIMEOUT,
                )
                response.raise_for_status()
                result = parse_restaurant_html(response.text)
                result["source"] = url.strip()
                result["message"] = reason
        except requests.RequestException as error:
            result = _load_fallback(fallback_file)
            result["message"] = (
                f"Website request failed ({error.__class__.__name__}); "
                "used the local sample."
            )
        except (ValueError, OSError) as error:
            result = _load_fallback(fallback_file)
            result["message"] = f"Could not access website ({error}); used the local sample."

    try:
        _save_results(result, output_dir)
    except OSError as error:
        result["save_error"] = f"Could not save scraped data: {error}"
    return result
