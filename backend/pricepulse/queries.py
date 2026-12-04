"""Read-side queries shared by the API and the admin CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from .db import Listing, Price, Product, ScrapeRun, Store, utcnow
from .phones import normalise_phone, pretty_phone
from .sizes import Size


@dataclass
class StorePrice:
    """The latest price of one product at one store in one region."""

    store: str
    price_cents: int
    promo_cents: int | None
    url: str
    scraped_at: datetime
    is_sample: bool
    local: bool = False  # a local (private) store, not a national chain
    image: str = ""  # picture link of this store's item ("" = none)
    store_id: int = 0
    town: str = ""  # local stores only: shown to shoppers
    address: str = ""
    phone: str = ""
    whatsapp: str = ""
    condition: str = ""  # New / Refurbished ("" = not stated)
    sub: str = ""  # sub-category (Electronics: Laptops, Desktops, ...)
    in_stock: bool = True  # False = listed by the store but sold out

    @property
    def effective_cents(self) -> int:
        """What the shopper pays: the promo price when there is one."""
        return self.promo_cents if self.promo_cents is not None else self.price_cents


GRACE_DAYS = 3  # a paying store stays visible this long after its paid-until date


class Scope(str):
    """A shopper's region (a province) plus the local stores near the shopper (within 100 km of their
    town). It behaves as the region string; ``near`` lists the local store ids that may be shown.
    A plain string region (tests, old callers) keeps the old rule: every row in that region."""

    near: frozenset[int]

    def __new__(cls, region: str, near=()):  # noqa: ANN001, ANN204
        obj = super().__new__(cls, region)
        obj.near = frozenset(near)
        return obj


def scope_price(region):  # noqa: ANN001, ANN201
    """SQL on ``Price`` alone (for sub-queries): this region's rows, plus the near local stores' rows."""
    if isinstance(region, Scope):
        return or_(
            Price.region == str(region),
            Price.listing_id.in_(select(Listing.id).where(Listing.store_id.in_(region.near))),
        )
    return Price.region == region


def scope_rows(region):  # noqa: ANN001, ANN201
    """SQL needing Price, Listing and Store joined: chain rows of this region; local rows only of the
    stores near the shopper."""
    if isinstance(region, Scope):
        return or_(
            and_(Price.region == str(region), Store.kind != "local"),
            and_(Store.kind == "local", Listing.store_id.in_(region.near)),
        )
    return Price.region == region


def store_live():  # noqa: ANN201
    """SQL test: may shoppers see this store? It must be switched on and, when it has a
    paid-until date, not more than GRACE_DAYS past it."""
    return and_(
        Store.active.is_(True),
        or_(Store.paid_until.is_(None), Store.paid_until > utcnow() - timedelta(days=GRACE_DAYS)),
    )


@dataclass
class ProductPrices:
    """A product with its latest price per store."""

    product: Product
    prices: list[StorePrice] = field(default_factory=list)

    @property
    def best(self) -> StorePrice | None:
        """Cheapest price; a sold-out price only wins when every store is sold out."""
        pool = [p for p in self.prices if p.in_stock] or self.prices
        return min(pool, key=lambda p: (p.effective_cents, p.store)) if pool else None

    def size(self) -> Size | None:
        p = self.product
        return Size(qty=p.qty, unit=p.unit, pack=p.pack, by_weight=p.by_weight) if p.unit else None


def latest_prices(
    session: Session,
    region: str,
    product_ids: list[int] | None = None,
    q: str | None = None,
    category: str | None = None,
) -> dict[int, ProductPrices]:
    """Latest price per listing in ``region``, grouped by product.

    When one store has two listings for the same product, the cheaper one wins.
    """
    latest = (
        select(Price.listing_id, func.max(Price.scraped_at).label("at"))
        .where(scope_price(region))
        .group_by(Price.listing_id)
        .subquery()
    )
    stmt = (
        select(Price, Listing, Store, Product)
        .join(latest, (latest.c.listing_id == Price.listing_id) & (latest.c.at == Price.scraped_at))
        .join(Listing, Listing.id == Price.listing_id)
        .join(Store, Store.id == Listing.store_id)
        .join(Product, Product.id == Listing.product_id)
        .where(scope_rows(region), Listing.active.is_(True), store_live())
    )
    if product_ids:
        stmt = stmt.where(Product.id.in_(product_ids))
    if category:
        stmt = stmt.where(Product.category == category)
    if q:
        for word in q.lower().split()[:6]:
            like = f"%{word}%"
            stmt = stmt.where(
                or_(
                    func.lower(Product.name).like(like),
                    func.lower(Product.brand).like(like),
                    func.lower(Product.size_text).like(like),
                )
            )
    out: dict[int, ProductPrices] = {}
    for price, listing, store, product in session.execute(stmt):
        pp = out.setdefault(product.id, ProductPrices(product=product))
        sp = StorePrice(
            store=store.name,
            price_cents=price.price_cents,
            promo_cents=price.promo_cents,
            url=listing.url,
            scraped_at=price.scraped_at,
            is_sample=price.is_sample,
            local=store.kind == "local",
            image=listing.image_url or "",
            store_id=store.id,
            town=store.town if store.kind == "local" else "",
            address=store.address if store.kind == "local" else "",
            phone=pretty_phone(normalise_phone(store.phone) or store.phone) if store.kind == "local" else "",
            whatsapp=normalise_phone(store.whatsapp or store.phone) if store.kind == "local" else "",
            condition=listing.condition or "",
            sub=listing.department if store.kind == "local" else "",
            in_stock=listing.in_stock is not False,
        )
        current = next((x for x in pp.prices if x.store == store.name), None)
        if current is None:
            pp.prices.append(sp)
        elif sp.effective_cents < current.effective_cents:
            pp.prices[pp.prices.index(current)] = sp
    for pp in out.values():
        pp.prices.sort(key=lambda p: (p.effective_cents, p.store))
    return out


def first_image(prices: list[StorePrice]) -> str:
    """The first picture among a product's store prices; a local store's own picture comes first."""
    for sp in sorted(prices, key=lambda x: not x.local):
        if sp.image:
            return sp.image
    return ""


def product_images(session: Session, product_ids: list[int]) -> dict[int, str]:
    """One picture link per product (local stores first), for the catalogue list."""
    if not product_ids:
        return {}
    stmt = (
        select(Listing.product_id, Listing.image_url, Store.kind)
        .join(Store, Store.id == Listing.store_id)
        .where(
            Listing.product_id.in_(product_ids),
            Listing.image_url != "",
            Listing.active.is_(True),
            store_live(),
        )
        .order_by(Listing.id)
    )
    out: dict[int, str] = {}
    for pid, url, kind in session.execute(stmt):
        if pid not in out or (kind == "local" and out[pid][1] != "local"):
            out[pid] = (url, kind)
    return {k: v[0] for k, v in out.items()}


def regions_with_data(session: Session) -> dict[str, datetime]:
    """Each region that has prices, with its newest scrape time."""
    rows = session.execute(select(Price.region, func.max(Price.scraped_at)).group_by(Price.region))
    return {r: at for r, at in rows}


def last_success_per_store(session: Session) -> dict[str, ScrapeRun]:
    """Most recent ok/partial (or sample) run per store."""
    runs = session.scalars(
        select(ScrapeRun)
        .where(ScrapeRun.status.in_(["ok", "partial", "sample"]))
        .order_by(ScrapeRun.finished_at.desc())
    ).all()
    out: dict[str, ScrapeRun] = {}
    for r in runs:
        out.setdefault(r.store, r)
    return out


def visible_clause():  # noqa: ANN201
    """SQL test: is this product shown to shoppers?

    The admin's choice wins ("show" / "hide"). Otherwise a product is hidden only when every one
    of its listings is a lesser search hit (rank 2 or lower); it is shown when some store's listing
    is the best match for a search word, or has no rank yet (loaded before ranking existed).
    The hidden products stay in the database.
    """
    best_or_unknown = exists(
        select(1)
        .select_from(Listing)
        .join(Store, Store.id == Listing.store_id)
        .where(
            Listing.product_id == Product.id,
            Listing.active.is_(True),
            store_live(),
            or_(Listing.hit_rank.is_(None), Listing.hit_rank <= 1),
        )
        .correlate(Product)
    )
    return or_(Product.visibility == "show", and_(Product.visibility == "auto", best_or_unknown))
