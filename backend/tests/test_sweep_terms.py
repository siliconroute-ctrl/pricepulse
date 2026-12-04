"""Whisky-style search words keep every hit; ordinary words keep three."""

from pricepulse.scrapers.base import BaseScraper, Item, SweepTerm
from run_scrapers import read_terms


class Fake(BaseScraper):
    name = "Fake"
    search_url = "http://x/{q}"

    def _search_page(self, page, term, category):
        return [
            Item(
                store="Fake", name=f"Whisky Brand {i} 750ml", price=100.0 + i, size="750ml", category="Liquor"
            )
            for i in range(10)
        ]


def test_directive_marks_sweep_terms(tmp_path):
    f = tmp_path / "p.txt"
    f.write_text(
        "# category: Liquor\nplain\n# keep all matches: yes\nwhisky\n# keep all matches: no\nafter\n"
    )
    t = read_terms(f)
    assert [isinstance(x, SweepTerm) for x, _ in t] == [False, True, False]
    assert {c for _, c in t} == {"Liquor"}


def test_sweep_keeps_all_hits_rank_one_and_plain_keeps_three():
    s = Fake()
    sweep = s.search(None, SweepTerm("whisky"), "Liquor")
    assert len(sweep) == 10 and {h.rank for h in sweep} == {1}
    plain = s.search(None, "whisky", "Liquor")
    assert [h.rank for h in plain] == [1, 2, 3]


def test_woolworths_is_searched_for_liquor_and_flags_bottles_as_liquor():
    from pricepulse.scrapers.stores import Woolworths
    from run_scrapers import terms_for

    class A:
        term = None
        limit = 0

    terms = [("milk", "Fresh"), (SweepTerm("whisky"), "Liquor")]
    assert [t for t, _ in terms_for(Woolworths, terms, A())] == ["milk", "whisky"]
    feed = {
        "response": {
            "results": [
                {
                    "value": "Jameson Irish Whiskey 750ml",
                    "data": {"url": "/x/p", "p30": 399.0, "id": "1", "liquor": 1},
                }
            ]
        }
    }
    items = Woolworths().parse_json(feed, "Groceries")
    assert [i.category for i in items] == ["Liquor"]


def test_whisky_and_whiskey_are_one_word_when_keeping_hits():
    from pricepulse.scrapers.base import relevant

    assert relevant("whisky", "Jameson Irish Whiskey Bottle 750ml")
    assert relevant("irish whiskey", "Jameson Select Reserve Irish Whisky 750ml")
    assert not relevant("whisky", "Whiskas Cat Food 1kg")


class Toys(BaseScraper):
    name = "Toys"
    search_url = "http://x/{q}"

    def _search_page(self, page, term, category):
        names = ["Bell's Original Blended Scotch Whisky 750ml", "2 Sided House Shaped Mirror with Bell"]
        return [Item(store="Toys", name=n, price=99.0, size="", category="Liquor") for n in names]


def test_liquor_search_leaves_out_a_toy_that_shares_the_brand_word():
    hits = Toys().search(None, SweepTerm("bell's"), "Liquor")
    assert [h.name for h in hits] == ["Bell's Original Blended Scotch Whisky 750ml"]
