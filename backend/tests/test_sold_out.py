"""A bottle a store still lists but has sold out is shown and marked; it never wins "best price"."""

from datetime import datetime

from conftest import row

from pricepulse.ingest import ingest_items
from pricepulse.queries import latest_prices

T = datetime(2026, 12, 4, 12, 0)


def _prices(session, name):
    out = latest_prices(session, "paarl", q=name)
    assert len(out) == 1
    return next(iter(out.values()))


def test_sold_out_is_stored_shown_and_cleared_when_back_in_stock(session, settings):
    sold = {**row("Whisky Brother", "Macallan 18 Year Old 750ml", 9999.0), "in_stock": False}
    ingest_items(session, [sold], "paarl", T, settings)
    pp = _prices(session, "macallan")
    assert [p.in_stock for p in pp.prices] == [False]
    back = {**sold, "in_stock": True}
    ingest_items(session, [back], "paarl", T, settings)
    assert _prices(session, "macallan").prices[0].in_stock is True


def test_a_sold_out_price_does_not_win_best_price(session, settings):
    rows = [
        {**row("Whisky Brother", "Macallan 18 Year Old 750ml", 8000.0), "in_stock": False},
        row("Checkers", "Macallan 18 Year Old 750ml", 9500.0),
    ]
    ingest_items(session, rows, "paarl", T, settings)
    pp = _prices(session, "macallan")
    assert pp.best.store == "Checkers"
    only = [{**row("Whisky Brother", "Glenfiddich 21 Year Old 750ml", 5000.0), "in_stock": False}]
    ingest_items(session, only, "paarl", T, settings)
    assert _prices(session, "glenfiddich").best.store == "Whisky Brother"  # all sold out: still shown


def test_rows_without_the_field_are_in_stock(session, settings):
    ingest_items(session, [row("Checkers", "Castle Lite 6 x 330ml", 99.0)], "paarl", T, settings)
    assert _prices(session, "castle").prices[0].in_stock is True
