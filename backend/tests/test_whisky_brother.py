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
    assert (d.price, d.size, d.category, d.brand) == (600.0, "750ml", "Liquor", "")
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


class _Resp:
    def __init__(self, status, body):
        self.status, self._body = status, body

    def text(self):
        return self._body

    def json(self):
        import json as _j

        return _j.loads(self._body)


class _Page:
    """Answers the product feed from a list of (status, body) replies, then an empty page."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0
        self.request = self

    def get(self, url, **kw):
        self.calls += 1
        return _Resp(*(self.replies.pop(0) if self.replies else (200, '{"products": []}')))


def _one_page():
    return json.dumps(FEED)


def test_a_refusal_says_the_code_page_and_first_words():
    import pytest

    from pricepulse.scrapers.base import BlockedError

    s = WhiskyBrother()
    s.retry_429_waits = (0, 0, 0)
    with pytest.raises(BlockedError) as e:
        s._load_catalogue(_Page([(403, "Access  denied \n by the shop")]))
    assert (
        "HTTP 403" in str(e.value)
        and "page 1" in str(e.value)
        and "Access denied by the shop" in str(e.value)
    )


def test_429_is_retried_patiently_but_a_403_is_not():
    import pytest

    from pricepulse.scrapers.base import BlockedError

    s = WhiskyBrother()
    s.retry_429_waits = (0, 0, 0)
    s.pause = lambda: None
    page = _Page([(429, "slow down"), (200, _one_page())])
    assert s._load_catalogue(page)  # got the products after the retry
    s2 = WhiskyBrother()
    s2.retry_429_waits = (0, 0, 0)
    with pytest.raises(BlockedError):
        s2._load_catalogue(_Page([(429, "x")] * 4))
    p3 = _Page([(403, "no"), (200, _one_page())])
    with pytest.raises(BlockedError):
        WhiskyBrother()._load_catalogue(p3)
    assert p3.calls == 1


def test_the_one_file_report_shows_why_a_store_was_blocked():
    from pricepulse.scrapers.base import StoreHealth

    h = StoreHealth(store="Whisky Brother", region="x", terms_total=5, started="")
    h.status = "blocked"
    h.errors.append("Blocked: HTTP 403 on products.json page 1: Access denied")
    assert "BLOCKED" in h.summary() and "HTTP 403 on products.json page 1" in h.summary()


def test_throttled_after_two_pages_keeps_those_pages_and_says_why():
    s = WhiskyBrother()
    s.retry_429_waits = (0, 0, 0)
    s.pause = lambda: None
    page = _Page([(200, _one_page()), (200, _one_page()), (429, "Too many requests")] + [(429, "x")] * 3)
    items = s._load_catalogue(page)
    assert items and "Throttled, kept the first 2 page(s)" in s.partial_reason
    assert "HTTP 429 on products.json page 3" in s.partial_reason


def test_retry_after_is_honoured(monkeypatch):
    import pricepulse.scrapers.stores as st

    slept = []
    monkeypatch.setattr(st.time, "sleep", lambda x: slept.append(x))
    s = WhiskyBrother()
    s.pause = lambda: None

    class R(_Resp):
        headers = {"retry-after": "7"}

    class P(_Page):
        def get(self, url, **kw):
            self.calls += 1
            if self.calls == 1:
                return R(429, "slow")
            return _Resp(200, _one_page() if self.calls == 2 else '{"products": []}')

    assert s._load_catalogue(P([]))
    assert slept[0] == 7


def test_page_one_throttled_for_good_is_blocked_with_reason():
    import pytest

    from pricepulse.scrapers.base import BlockedError

    s = WhiskyBrother()
    s.retry_429_waits = (0, 0, 0)
    with pytest.raises(BlockedError, match="HTTP 429 on products.json page 1"):
        s._load_catalogue(_Page([(429, "x")] * 4))


def test_advent_calendars_and_dram_packs_are_kept_and_the_vendor_is_not_the_brand():
    feed = {
        "products": [
            {
                "title": "WhiskyBrother Advent Calendar 2026",
                "handle": "whiskybrother-advent-calendar",
                "vendor": "WhiskyBrother",
                "product_type": "Whisky",
                "tags": ["whisky"],
                "variants": [{"price": "2190.00", "available": False}],
                "body_html": "",
            }
        ]
    }
    items = WhiskyBrother().parse_json(feed, "Liquor")
    assert [i.name for i in items] == ["WhiskyBrother Advent Calendar 2026"]
    assert items[0].brand == "" and items[0].in_stock is False


def test_report_shows_first_error_and_a_read_list_with_no_match_is_not_a_failure():
    from pricepulse.scrapers.base import StoreHealth

    h = StoreHealth(store="Whisky Brother", region="x", terms_total=5, started="")
    h.errors.append("Throttled, kept the first 2 page(s): HTTP 429 on products.json page 3")
    h.catalogue_read = 480
    h.terms_missing = ["a", "b"]
    h.finish()
    assert h.status == "partial"
    assert "480 items" in h.summary() and "none matched" in h.summary()
    assert "first: Throttled, kept the first 2 page(s)" in h.summary()
    h2 = StoreHealth(store="Whisky Brother", region="x", terms_total=5, started="")
    h2.finish()
    assert h2.status == "failed"
