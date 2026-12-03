"""Whisky Brother: reads the shop's public Shopify product feed (fixture holds real-shaped products)."""

import json
from pathlib import Path

from pricepulse.money import is_suspect
from pricepulse.scrapers.base import StoreHealth, SweepTerm, check_items
from pricepulse.scrapers.stores import ACTIVE_SCRAPERS, WhiskyBrother, find_scraper
from run_scrapers import read_terms

FEED = json.loads((Path(__file__).parent / "fixtures" / "whisky-brother" / "products_page.json").read_text())


def _items():
    return WhiskyBrother().parse_json(FEED, "Liquor")


def test_keeps_whisky_drops_events_and_wine():
    names = {i.name for i in _items()}
    assert "Deanston Virgin Oak Scotch Whisky" in names
    assert "Macallan Archival Series Folio 5" in names
    assert not any("Festival" in n or "Syrah" in n for n in names)


def test_price_size_link_stock_and_was_price():
    by = {i.name: i for i in _items()}
    d = by["Deanston Virgin Oak Scotch Whisky"]
    assert (d.price, d.size, d.category, d.brand) == (600.0, "750ml", "Liquor", "Deanston")
    assert d.url == "https://www.whiskybrother.com/products/deanston-virgin-oak-scotch-whisky"
    assert d.barcode == "" and d.in_stock
    m = by["Macallan Archival Series Folio 5"]
    assert m.price == 45000.0 and not m.in_stock
    g = by["Glenfiddich 16 Year Old Aston Martin"]
    assert (g.price, g.promo_price, g.size) == (1495.0, 1295.0, "750ml")


def test_liquor_over_5000_is_not_suspect_but_groceries_is():
    assert (
        not is_suspect(45000, "Liquor") and is_suspect(45000, "Groceries") and is_suspect(100000.01, "Liquor")
    )
    h = StoreHealth(store="Whisky Brother", region="x", pricing="national", terms_total=1, started="")
    assert len(check_items(_items(), h)) == 4 and h.suspect == []


def test_search_answers_from_the_downloaded_list():
    s = WhiskyBrother()
    s._catalogue = _items()
    sweep = s.search(None, SweepTerm("single malt whisky"), "Liquor")
    assert sweep == [] or all(h.rank == 1 for h in sweep)
    allw = s.search(None, SweepTerm("whisky"), "Liquor")
    assert {h.rank for h in allw} == {1} and len(allw) == 4
    assert s.search(None, "castle lite", "Liquor") == []
    plain = s.search(None, "whisky", "Liquor")
    assert [h.rank for h in plain] == [1, 2, 3]


def test_is_active_and_premium_words_are_sweep_terms():
    assert WhiskyBrother in ACTIVE_SCRAPERS and find_scraper("whisky brother") is WhiskyBrother
    terms = dict(read_terms(Path(__file__).parent.parent / "products.txt"))
    for w in ("macallan 25", "japanese whisky", "30 year old whisky", "lagavulin"):
        assert w in terms and terms[w] == "Liquor"
    import run_scrapers

    flags = {
        t: isinstance(t, SweepTerm)
        for t, _ in run_scrapers.read_terms(Path(__file__).parent.parent / "products.txt")
    }
    assert flags["lagavulin"] and not flags["castle lite 24 x 340ml"]
