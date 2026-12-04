"""Category corrections applied to what the stores' searches return.

A listing gets the category of the search word that found it ("watermelon" is searched under
Fresh), so a flavoured water found by that search would be filed as fresh produce. These small
rules fix such cases by the item's own name. Each rule only moves an item OUT of a wrong category.
"""

from __future__ import annotations

import re


def _words(name: str) -> set[str]:
    return set(re.findall(r"[a-z]+", (name or "").lower()))


_WHISKY_WORDS = {"whisky", "whiskey", "whiskies", "bourbon", "scotch"}
_BOTTLE_SIZE = r"\d\s*(ml|cl|l|ltr|litre|litres)\b"
_LIQUOR_FOODS = {"chocolate", "chocolates", "cake", "cakes", "sweets", "truffles", "fudge", "biscuits"}
_NOT_A_BOTTLE = {
    "sauce", "biltong", "fudge", "cake", "glaze", "marinade", "chocolate", "chocolates", "sweets",
    "chips", "crisps", "snack", "seasoning", "spice", "rub", "dressing", "ice", "cream", "pie",
    "sausage", "jerky", "beans", "mustard", "gravy", "pet", "dog", "cat",
}  # fmt: skip


# Words that say an item is a drink (the word alone is enough, no size needed).
_DRINK_WORDS = {
    "whisky", "whiskey", "whiskies", "bourbon", "scotch", "brandy", "cognac", "vodka", "gin", "rum",
    "tequila", "mezcal", "liqueur", "liqueurs", "schnapps", "amarula", "wine", "wines", "merlot",
    "shiraz", "cabernet", "sauvignon", "chardonnay", "chenin", "pinotage", "rose", "rosé", "riesling",
    "champagne", "sparkling", "brut", "classique", "sherry", "vermouth", "beer",
    "lager", "ale", "stout", "pilsner", "ipa", "cider", "cooler", "coolers", "spirit", "spirits",
    "malt", "ouzo", "grappa", "absinthe", "kirsch", "witblits", "mampoer", "sake", "mead",
    "brewery", "distillery", "premix", "keg",
}  # fmt: skip
# Household and toy words that decide an item is not a drink even if a size such as 500ml is present.
_NOT_A_DRINK = {
    "mirror", "mirrors", "toy", "toys", "sanitizer", "sanitiser", "soap", "shampoo", "conditioner",
    "lotion", "cleaner", "detergent", "polish", "candle", "candles", "perfume", "deodorant", "spray",
    "bird", "budgie", "cage", "cat", "dog", "puppy", "kitten", "litter", "leash", "collar", "chew",
    "bleach", "softener", "freshener", "glue", "paint", "oil", "battery", "batteries", "bulb",
}  # fmt: skip


_GLASSWARE = {"glass", "glasses", "tumbler", "tumblers", "decanter", "decanters", "flask", "coaster"}


def looks_like_drink(name: str, size: str = "") -> bool:
    """True when a Liquor listing really is a drink: a drink word in its name, or a bottle size (ml, cl,
    litres) and no household or toy word. A search word such as "bell's" also finds "Mirror with Bell"."""
    words = _words(name)
    if words & _GLASSWARE:
        return False  # whisky glasses and decanters are not whisky
    if words & _DRINK_WORDS:
        return True
    if words & _NOT_A_DRINK:
        return False
    return bool(re.search(_BOTTLE_SIZE, f"{name or ''} {size or ''}".lower()))


def is_not_a_drink(name: str) -> bool:
    """Positive evidence only: a household, pet or glassware word and no drink word (glassware always).
    A drink with no drink word and no size in its name ("Castle Lite") is NOT caught, so liquor is never
    moved out of Liquor (and so out of the under-18 filter) on a guess."""
    words = _words(name)
    if words & _GLASSWARE:
        return True
    return bool(words & _NOT_A_DRINK) and not words & _DRINK_WORDS


def adjust_category(name: str, category: str) -> str:
    """Fix the category by the item's own name.

    Bottled, sparkling and flavoured water are shelf groceries, never fresh produce. A bottle of
    whisky, whiskey or bourbon (a size in ml or litres, no food word such as "sauce") is Liquor
    whichever search found it.
    """
    words = _words(name)
    if category == "Liquor" and is_not_a_drink(name):
        return "Other"  # a toy or household item caught by a brand word (Bell's, Gordon's...)
    if category == "Fresh" and "water" in words:
        return "Groceries"
    # a liqueur chocolate or cake is a food, not a bottle (no ml or litre size in its name)
    if category == "Liquor" and words & _LIQUOR_FOODS and not re.search(_BOTTLE_SIZE, (name or "").lower()):
        return "Groceries"
    if (
        category != "Liquor"
        and words & _WHISKY_WORDS
        and not words & _NOT_A_BOTTLE
        and re.search(_BOTTLE_SIZE, (name or "").lower())
    ):
        return "Liquor"
    return category


# Sub-categories (department) and the New / Refurbished label for the stores that sell them. This is
# one small list so the owner's full category database can replace it later.
SUBCATEGORIES: dict[str, list[str]] = {
    "Electronics": [
        "Laptops",
        "Desktops",
        "Screens",
        "Peripherals",
        "Mobile phones (Samsung / Android)",
        "iPhones",
    ],
}
CONDITIONS = ("New", "Refurbished")

_SUB_WORDS = {
    "laptop": "Laptops",
    "notebook": "Laptops",
    "desktop": "Desktops",
    "pc": "Desktops",
    "monitor": "Screens",
    "screen": "Screens",
    "display": "Screens",
    "peripheral": "Peripherals",
    "iphone": "iPhones",
    "ios": "iPhones",
    "android": "Mobile phones (Samsung / Android)",
    "samsung": "Mobile phones (Samsung / Android)",
    "phone": "Mobile phones (Samsung / Android)",
    "mobile": "Mobile phones (Samsung / Android)",
    **{
        w: "Peripherals"
        for w in (
            "mouse",
            "mice",
            "keyboard",
            "headset",
            "webcam",
            "speaker",
            "printer",
            "router",
            "usb",
            "cable",
            "charger",
            "dock",
            "hub",
            "adapter",
            "drive",
        )
    },
}


def clean_condition(text: str) -> str:
    """ "refurb", "Refurbished", "pre-owned" -> Refurbished; "new", "brand new" -> New; else ''."""
    t = re.sub(r"[^a-z]", "", (text or "").lower())
    if not t:
        return ""
    if t.startswith(("refurb", "preowned", "used", "secondhand", "reconditioned", "renewed")):
        return "Refurbished"
    if t in ("new", "brandnew", "newitem", "sealed"):
        return "New"
    return ""


def clean_subcategory(category: str, text: str) -> tuple[str, bool]:
    """Match what a store typed to our list for its category: (name, known). An unlisted value is kept
    as typed (``known`` False) so the preview can flag it; blank gives ('', True)."""
    t = re.sub(r"\s+", " ", (text or "").strip())[:60]
    if not t:
        return "", True
    names = SUBCATEGORIES.get(category)
    if not names:
        return t, True  # this category has no list: keep whatever the store typed
    for n in names:
        if n.lower() == t.lower():
            return n, True
    for w in re.findall(r"[a-z]+", t.lower()):
        hit = _SUB_WORDS.get(w) or _SUB_WORDS.get(w.rstrip("s"))
        if hit:
            return hit, True
    return t, False


# The categories a local store owner can choose at sign-up (one per store, fixed afterwards).
SIGNUP_CATEGORIES = ["Electronics", "Stationery", "Pets", "Health & Beauty", "Fresh", "Liquor", "Groceries"]
