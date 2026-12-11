"""Classify captured payments against the item ledger using exact BRL amounts."""

from decimal import Decimal


def payment_issue(order, payments, items):
    """Return (issue, gross disputed BRL) before refund history and policy."""
    captures = [p for p in payments if p["status"] == "captured"]
    total = sum((Decimal(str(p["payment_value"])) for p in captures), Decimal("0"))
    status = order["order_status"]
    if total > 0 and status in {"canceled", "unavailable"}:
        return f"{status}_order_paid", total

    seen = set()
    duplicate = Decimal("0")
    for payment in captures:
        amount = Decimal(str(payment["payment_value"]))
        auth = payment.get("authorization_id")
        if auth and (auth, amount) in seen:
            duplicate += amount
        seen.add((auth, amount))
    if duplicate > 0:
        return "duplicate_charge", duplicate

    if items and captures:
        expected = sum(
            Decimal(str(i["price"])) + Decimal(str(i["freight_value"])) for i in items
        )
        if total > expected:
            return "payment_mismatch", total - expected
        if total == expected and len(captures) > 1:
            return "valid_split_payment", Decimal("0")
    return None, Decimal("0")
