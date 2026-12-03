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
