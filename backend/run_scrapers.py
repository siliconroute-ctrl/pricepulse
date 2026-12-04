"""Run the store scrapers and save prices.

Examples:
    python run_scrapers.py --region western-cape
    python run_scrapers.py --region western-cape --store Checkers --debug
    python run_scrapers.py --region all
    python run_scrapers.py --region western-cape --every 6        # keep running every 6 hours

Writes data/latest_{region}.json (atomically), a timestamped history copy, a health
report data/health_{region}.json, and loads the prices into the database unless
--no-db is given.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

from pricepulse.bundle import write_bundle
from pricepulse.config import BACKEND_DIR, get_settings
from pricepulse.ingest import sa_now
from pricepulse.regions import load_regions, valid_region
from pricepulse.scrapers.base import (
    BaseScraper,
    BlockedError,
    Item,
    StoreHealth,
    SweepTerm,
    WrongAddressError,
    check_items,
)
from pricepulse.scrapers.stores import ACTIVE_SCRAPERS, ALL_SCRAPERS, find_scraper

log = logging.getLogger("pricepulse.run")


def read_terms(path: Path) -> list[tuple[str, str]]:
    """Read products.txt into (term, category) pairs. '# category: X' sets the category."""
    terms: list[tuple[str, str]] = []
    category = "Groceries"
    sweep = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            body = line.lstrip("#").strip()
            if body.lower().startswith("category:"):
                category = body.split(":", 1)[1].strip() or "Groceries"
            elif body.lower().startswith("keep all matches:"):
                sweep = body.split(":", 1)[1].strip().lower() in ("yes", "true", "on")
            continue
        terms.append((SweepTerm(line) if sweep else line, category))
    return terms


def filter_terms(terms: list[tuple[str, str]], category: str | None) -> list[tuple[str, str]]:
    """Keep only the search terms of one category (case does not matter), or all when empty."""
    if not category:
        return terms
    return [t for t in terms if t[1].lower() == category.strip().lower()]


def choose_terms(
    products_file: Path,
    category: str | None,
    explicit: list[str] | None,
    server_file: Path | None = None,
) -> list[tuple[str, str]]:
    """Search terms to use: ones typed with --term, else products.txt plus the server's list.

    The server's list (essential items added in the admin area, saved by fetch_terms.py) adds
    words that products.txt does not have; a word in both is searched once, with products.txt's category.
    """
    if explicit:
        return [(t.strip(), category or "Groceries") for t in explicit if t.strip()]
    terms = read_terms(products_file)
    if server_file is not None and server_file.exists():
        have = {t.lower() for t, _ in terms}
        for term, cat in read_terms(server_file):
            if term.lower() not in have:
                have.add(term.lower())
                terms.append((term, cat))
    return filter_terms(terms, category)


def write_atomic(path: Path, data: dict) -> None:
    """Write JSON to a temp file then rename, so readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def terms_for(cls: type[BaseScraper], terms: list[tuple[str, str]], args) -> list[tuple[str, str]]:
    """The terms one store is searched for: typed --term words always; else its own categories."""
    if not args.term and cls.categories is not None:
        terms = [t for t in terms if t[1] in cls.categories]
    return terms[: args.limit] if args.limit else terms


def scrape_store(
    cls: type[BaseScraper], browser, region: str, setting: dict, terms: list[tuple[str, str]], args
) -> tuple[list[Item], StoreHealth]:
    """Run one store. Never raises: problems end up in the health report."""
    settings = get_settings()
    regions = load_regions(str(settings.regions_file))
    health = StoreHealth(
        store=cls.name,
        region=region,
        pricing=regions.pricing_mode(cls.name),
        terms_total=len(terms),
        started=sa_now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    scraper = cls(
        region=region,
        region_setting=setting,
        debug=args.debug,
        debug_dir=BACKEND_DIR / "debug",
        fixture_dir=(BACKEND_DIR / "tests" / "fixtures" / "live") if args.save_fixtures else None,
    )
    items: list[Item] = []
    shown = 0
    context = browser.new_context(**scraper.context_options(browser))
    page = context.new_page()
    try:
        scraper.setup(page)
        for term, category in terms:
            try:
                found = scraper.search(page, term, category)
            except BlockedError as exc:
                health.status = "blocked"
                health.errors.append(f"Blocked: {exc}")
                health.terms_missing.extend(t for t, _ in terms[terms.index((term, category)) :])
                break
            except WrongAddressError as exc:
                if health.terms_found > 0:
                    # The address worked for other searches, so this 404 only means "no results
                    # for this term" (Pick n Pay answers 404 for some searches): carry on.
                    found = []
                else:
                    health.status = "failed"
                    health.errors.append(str(exc))
                    health.terms_missing.extend(t for t, _ in terms[terms.index((term, category)) :])
                    break
            except Exception as exc:  # noqa: BLE001 - one term must not stop the store
                health.errors.append(f"{term}: {exc}")
                found = []
            found = check_items(found, health)
            if found:
                health.terms_found += 1
                by_url = {i.url: i for i in items if i.url}
                for i in found:
                    old = by_url.get(i.url) if i.url else None
                    if old is None:
                        items.append(i)
                    elif i.rank and (not old.rank or i.rank < old.rank):
                        old.term, old.rank = (
                            i.term,
                            i.rank,
                        )  # same product from two searches: keep its best rank
                for it in found:
                    if args.debug and shown < 5:
                        shown += 1
                        tags = (
                            (f" (promo R{it.promo_price:.2f})" if it.promo_price else "")
                            + (" [SPECIAL]" if it.special else "")
                            + ("" if it.in_stock else " [OUT OF STOCK]")
                            + (f" [{it.deal}]" if it.deal else "")
                        )
                        print(f"   {it.name} | {it.size or '-'} | R{it.price:.2f}{tags}")
                        print(f"      {it.url}")
            else:
                health.terms_missing.append(term)
            scraper.pause()
    except Exception as exc:  # noqa: BLE001 - setup failure fails this store only
        health.status = "failed"
        health.errors.append(f"Could not open the website: {exc}")
    finally:
        context.close()
    partial = getattr(scraper, "partial_reason", "")
    if partial and health.status == "ok":
        health.errors.append(partial)
        health.status = "partial"
    health.catalogue_read = len(getattr(scraper, "_catalogue", None) or [])
    health.items = len(items)
    health.finish()
    return items, health


def previous_rows(path: Path, store: str) -> list[dict]:
    """Rows for ``store`` from the last good file, kept when this run failed."""
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    stamp = data.get("scraped_at", "")
    out = []
    for row in data.get("items", []):
        if row.get("store") == store:
            row.setdefault("scraped_at", stamp)
            out.append(row)
    return out


def other_stores(path: Path, ran: set[str]) -> list[str]:
    """Stores in the last file that were not part of this run."""
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("items", [])
    except (ValueError, AttributeError):
        return []
    return sorted({r.get("store", "") for r in rows} - ran - {""})


def run_once(args) -> int:
    """One full run. Returns 0 when at least one store worked."""
    settings = get_settings()
    regions = load_regions(str(settings.regions_file))
    terms = choose_terms(
        Path(args.products), args.category, args.term, settings.data_dir / "server_terms.txt"
    )
    if not terms:
        print(f"No search terms in category '{args.category}'. See the '# category:' lines in products.txt.")
        return 2
    if args.region == "all":
        region_list = list(regions.regions)
    else:
        region_list = [args.region]
    classes = ACTIVE_SCRAPERS
    if args.store:
        classes = []
        for name in args.store:
            cls = find_scraper(name)
            if not cls:
                print(f"Unknown store '{name}'. Known: {', '.join(c.name for c in ALL_SCRAPERS)}")
                return 2
            classes.append(cls)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "Playwright is not installed. Run: pip install -r requirements-scraper.txt "
            "then: python -m playwright install chromium"
        )
        return 2

    towns = ", ".join(regions.regions[r].name for r in region_list)
    print(f"Towns served by this run ({len(region_list)}): {towns}.")
    if len(region_list) > 1:
        print("Each store is searched ONCE; its default prices are shared by all of these towns.")
    any_ok = False
    first_healths: list[StoreHealth] = []
    national_cache: dict[str, tuple[list[Item], StoreHealth]] = {}
    with sync_playwright() as pw:
        launch = {"headless": not args.show}
        if os.environ.get("PP_CHROMIUM_PATH"):
            launch["executable_path"] = os.environ["PP_CHROMIUM_PATH"]
        browser = pw.chromium.launch(**launch)
        for region in region_list:
            started = sa_now()
            print(f"\nPricePulse scrape for {regions.regions[region].name} - {started:%d %b %Y, %H:%M}")
            all_rows: list[dict] = []
            healths: list[StoreHealth] = []
            latest = settings.data_dir / f"latest_{region}.json"
            for cls in classes:
                store_terms = terms_for(cls, terms, args)
                if not store_terms:
                    print(f"  {cls.name}: nothing to search here (it does not carry this category).")
                    continue
                mode = regions.pricing_mode(cls.name)
                setting = regions.store_setting(region, cls.name)
                if mode in ("national", "unknown") and cls.name in national_cache:
                    items, health0 = national_cache[cls.name]
                    health = StoreHealth(**{**health0.__dict__, "region": region})
                    bundle_wanted = False
                    print(f"  {cls.name}: same prices nationally, reusing the first region's results.")
                else:
                    print(f"  {cls.name}: searching {len(store_terms)} products...")
                    store_started, bundle_wanted = time.time(), bool(args.save_fixtures)
                    items, health = scrape_store(cls, browser, region, setting, store_terms, args)
                    if mode in ("national", "unknown"):
                        national_cache[cls.name] = (items, health)
                    # Stagger stores with a random pause.
                    time.sleep(random.uniform(2, 6))
                healths.append(health)
                print("  " + health.summary())
                if bundle_wanted:
                    try:
                        bundle = write_bundle(
                            BACKEND_DIR / "send_to_claude",
                            cls.name,
                            cls.slug,
                            region,
                            health.summary(),
                            [i.to_dict() for i in items],
                            [
                                BACKEND_DIR / "tests" / "fixtures" / "live" / cls.slug,
                                BACKEND_DIR / "debug" / cls.slug,
                            ],
                            store_started,
                        )
                        print(f"  Send this ONE file to Claude: {bundle}")
                    except Exception as exc:  # noqa: BLE001 - a bundle is a convenience, never a failure
                        print(f"  (Could not make the bundle file: {exc})")
                if items:
                    all_rows.extend(i.to_dict() for i in items)
                    any_ok = True
                else:
                    kept = previous_rows(latest, cls.name)
                    if kept:
                        print(f"  {cls.name}: kept {len(kept)} prices from the last good run.")
                        all_rows.extend(kept)
            # Stores not part of this run (e.g. --store Checkers) keep their last rows.
            ran = {c.name for c in classes}
            for name in other_stores(latest, ran):
                all_rows.extend(previous_rows(latest, name))
            stamp = started.strftime("%Y-%m-%d %H:%M")
            payload = {"region": region, "scraped_at": stamp, "items": all_rows}
            if all_rows:
                write_atomic(latest, payload)
                hist = settings.data_dir / "history" / f"{region}_{started:%Y%m%d_%H%M}.json"
                write_atomic(hist, payload)
            else:
                print("  Nothing found at any store. The previous price file was left as it was.")
            report = {
                "region": region,
                "started": started.isoformat(timespec="seconds"),
                "stores": [h.__dict__ for h in healths],
            }
            write_atomic(settings.data_dir / f"health_{region}.json", report)
            if not args.no_db and all_rows:
                load_into_db(payload, healths, settings)
            print_report(region, healths, all_rows)
            if not first_healths:
                first_healths = healths
        browser.close()
    # Real runs only: not a test run (--limit, --term) and not --no-alert.
    if first_healths and not (args.no_alert or args.limit or args.term):
        from pricepulse.alerts import alert_if_needed

        alert_if_needed(first_healths, settings.data_dir / "alerts_state.json", f"{sa_now():%d %b %Y, %H:%M}")
    return 0 if any_ok else 1


def load_into_db(payload: dict, healths: list[StoreHealth], settings) -> None:
    from pricepulse.db import ScrapeRun, session_factory, utcnow
    from pricepulse.ingest import ingest_items, parse_scraped_at

    Session = session_factory(settings.database_url)
    with Session.begin() as s:
        when = parse_scraped_at(payload["scraped_at"])
        fresh = [r for r in payload["items"] if "scraped_at" not in r]
        report = ingest_items(s, fresh, payload["region"], when, settings)
        for h in healths:
            s.add(
                ScrapeRun(
                    store=h.store,
                    region=h.region,
                    started_at=when,
                    finished_at=utcnow(),
                    status=h.status,
                    item_count=h.items,
                    terms_total=h.terms_total,
                    terms_missing="\n".join(h.terms_missing),
                    error="\n".join(h.errors)[:4000],
                )
            )
    print("  Database: " + report.summary())


def print_report(region: str, healths: list[StoreHealth], rows: list[dict]) -> None:
    stores = {r["store"] for r in rows}
    suspect = sum(len(h.suspect) for h in healths)
    print(f"\nSummary for {region}: {len(rows)} prices from {len(stores)} stores.")
    if suspect:
        print(f"  {suspect} prices look wrong (under R1 or over R5000). Check data/health_{region}.json.")
    blocked = [h.store for h in healths if h.status == "blocked"]
    if blocked:
        print("  Blocked by: " + ", ".join(blocked) + ". These were skipped; the others carried on.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Scrape store prices for PricePulse ZA.")
    ap.add_argument("--region", default="all", help="region name from regions.yaml, or 'all'")
    ap.add_argument("--store", action="append", help="only this store (repeat for more)")
    ap.add_argument("--products", default=str(BACKEND_DIR / "products.txt"))
    ap.add_argument("--no-alert", action="store_true", help="do not email about failed stores")
    ap.add_argument("--limit", type=int, default=0, help="only the first N search terms")
    ap.add_argument(
        "--term",
        action="append",
        help='search this instead of products.txt (repeat for more), e.g. --term "milk 2l"',
    )
    ap.add_argument("--category", help='only terms of one category, e.g. "Health & Beauty" or Liquor')
    ap.add_argument(
        "--debug", action="store_true", help="print the first rows and save pages when nothing is found"
    )
    ap.add_argument("--save-fixtures", action="store_true", help="save raw pages to tests/fixtures/live/")
    ap.add_argument("--show", action="store_true", help="show the browser window")
    ap.add_argument("--no-db", action="store_true", help="only write the JSON files")
    ap.add_argument("--every", type=float, default=0, help="repeat every N hours")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(message)s",
        datefmt="%H:%M:%S",
    )
    settings = get_settings()
    regions = load_regions(str(settings.regions_file))
    if args.region != "all" and (not valid_region(args.region) or args.region not in regions.regions):
        print(f"Unknown region '{args.region}'. Known: {', '.join(regions.regions)}")
        return 2
    if not args.every:
        return run_once(args)
    while True:
        code = run_once(args)
        wait = args.every * 3600 + random.uniform(0, 600)
        nxt = sa_now() + timedelta(seconds=wait)
        print(f"Next run at {nxt:%H:%M} South African time (exit code this run: {code}).")
        time.sleep(wait)


if __name__ == "__main__":
    sys.exit(main())
