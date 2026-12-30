"""Optional ordered custom pricing rules for Docsity premium points."""


def _matches(meta, rule):
    for field in ("unit_code", "subject", "doc_type", "typology", "academic_year"):
        if field not in rule:
            continue
        expected = str(rule[field]).strip().casefold()
        actual = str(meta.get(field) or "").strip().casefold()
        if field == "unit_code":
            expected = " ".join(expected.split())
            actual = " ".join(actual.split())
        if expected != actual:
            return False
    return True


def select_price(meta: dict, default: int, rules) -> int:
    """Return the last matching rule's price, otherwise the configured default."""
    price = default
    for rule in rules or []:
        if not isinstance(rule, dict) or "price_points" not in rule:
            raise ValueError("Each price rule must be an object with price_points")
        if _matches(meta, rule):
            price = rule["price_points"]
    try:
        price = int(price)
    except (TypeError, ValueError) as error:
        raise ValueError("Price must be a whole number of premium points") from error
    if not 20 <= price <= 500:
        raise ValueError("Docsity premium-point prices must be between 20 and 500")
    return price
