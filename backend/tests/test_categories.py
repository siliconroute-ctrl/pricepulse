"""Category fixes: water is groceries, never fresh produce."""

from conftest import row
from sqlalchemy import select

from pricepulse.categories import adjust_category
from pricepulse.db import Listing, Product, session_factory, utcnow
from pricepulse.ingest import ingest_items, rematch


def test_water_is_never_fresh():
    assert adjust_category("aQuellé Watermelon Flavoured Sparkling Water 500ml", "Fresh") == "Groceries"
    assert adjust_category("Still Water 5L", "Fresh") == "Groceries"
    assert adjust_category("Watermelon 1kg", "Fresh") == "Fresh"  # the fruit is still fresh
    assert adjust_category("Castle Lite 6 x 340ml", "Liquor") == "Liquor"
    assert adjust_category("Rose Water 100ml", "Health & Beauty") == "Health & Beauty"


def test_ingest_files_flavoured_water_under_groceries_and_rematch_fixes_old_data(settings):
    rows = [row("Checkers", "aQuellé Watermelon Flavoured Sparkling Water 500ml", 12.99, category="Fresh")]
    with session_factory(settings.database_url).begin() as s:
        ingest_items(s, rows, "paarl", utcnow(), settings)
        p = s.scalars(select(Product)).one()
        assert p.category == "Groceries"
        # data loaded before the rule existed
        p.category = "Fresh"
        s.scalars(select(Listing)).one().category = "Fresh"
    with session_factory(settings.database_url).begin() as s:
        rematch(s, settings)
        assert s.scalars(select(Product)).one().category == "Groceries"
        assert s.scalars(select(Listing)).one().category == "Groceries"


def test_whisky_bottles_are_liquor_but_not_whisky_foods_or_pet_food():
    assert adjust_category("Johnnie Walker Red Label Whisky 750ml", "Groceries") == "Liquor"
    assert adjust_category("Jack Daniel's Bourbon 1L", "Groceries") == "Liquor"
    assert adjust_category("Whiskas Chicken Cat Food 1kg", "Groceries") == "Groceries"
    assert adjust_category("Whisky Sauce 250ml", "Groceries") == "Groceries"
    assert adjust_category("Whisky Biltong 100g", "Groceries") == "Groceries"


def test_liqueur_chocolate_is_food_not_liquor():
    assert adjust_category("White Chocolate Whisky Cream Liqueurs 125 g", "Liquor") == "Groceries"
    assert adjust_category("Amarula Cream Liqueur 750ml", "Liquor") == "Liquor"
