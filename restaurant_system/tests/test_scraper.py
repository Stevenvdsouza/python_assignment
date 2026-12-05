"""Offline tests for local HTML scraping and network fallback behavior."""

from pathlib import Path
import json

import requests

from restaurant_system import scraper


def test_parse_local_sample_html_extracts_restaurant_menu_and_guidelines() -> None:
    html = scraper.DEFAULT_FALLBACK_FILE.read_text(encoding="utf-8")
    result = scraper.parse_restaurant_html(html)

    assert result["restaurant"]["name"] == "Spice Garden Family Kitchen"
    assert result["restaurant"]["address"] == (
        "24 Residency Road, Bengaluru, Karnataka 560025"
    )
    assert len(result["menu"]) == 4
    assert result["menu"][0] == {
        "name": "Paneer Tikka",
        "description": "Char-grilled paneer with mint chutney",
        "price": "280",
    }
    assert len(result["food_safety_guidelines"]) == 5
    assert any("raw ingredients" in line for line in result["food_safety_guidelines"])


def test_blank_url_uses_fallback_and_exports_csv_and_json(tmp_path) -> None:
    result = scraper.scrape_website(
        url=None,
        output_dir=tmp_path,
        fallback_file=scraper.DEFAULT_FALLBACK_FILE,
    )

    assert result["restaurant"]["name"] == "Spice Garden Family Kitchen"
    assert result["source"].startswith("local fallback")
    assert (tmp_path / "scraped_restaurant_data.json").is_file()
    assert (tmp_path / "scraped_restaurant_info.csv").is_file()
    assert (tmp_path / "scraped_menu.csv").is_file()
    assert (tmp_path / "food_safety_guidelines.csv").is_file()
    saved = json.loads((tmp_path / "scraped_restaurant_data.json").read_text())
    assert saved["menu"][0]["name"] == "Paneer Tikka"


def test_disallowed_url_is_skipped_and_local_fallback_used(tmp_path, monkeypatch) -> None:
    requests_seen: list[str] = []

    class FakeResponse:
        status_code = 200
        text = "User-agent: *\nDisallow: /private"

        def raise_for_status(self) -> None:
            return None

    def fake_get(url, **kwargs):
        requests_seen.append(url)
        return FakeResponse()

    monkeypatch.setattr(scraper.requests, "get", fake_get)
    result = scraper.scrape_website(
        "https://example.test/private/menu",
        output_dir=tmp_path,
    )

    assert requests_seen == ["https://example.test/robots.txt"]
    assert "Disallowed" in result["message"]
    assert result["restaurant"]["name"] == "Spice Garden Family Kitchen"


def test_network_failure_falls_back_without_crashing(tmp_path, monkeypatch) -> None:
    def fail_request(*args, **kwargs):
        raise requests.Timeout("test timeout")

    monkeypatch.setattr(scraper.requests, "get", fail_request)
    result = scraper.scrape_website(
        "https://example.test/menu",
        output_dir=tmp_path,
    )

    assert "request failed" in result["message"]
    assert result["restaurant"]["name"] == "Spice Garden Family Kitchen"


def test_parser_handles_missing_sections() -> None:
    result = scraper.parse_restaurant_html("<html><body><h1>Small Cafe</h1></body></html>")
    assert result == {
        "restaurant": {"name": "Small Cafe"},
        "menu": [],
        "food_safety_guidelines": [],
    }
