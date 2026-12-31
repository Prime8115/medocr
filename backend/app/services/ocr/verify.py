"""The verification layer: every extraction checked against itself.

An Indian tax invoice states most of its figures more than once - each line's
tax is its taxable value at a printed rate, the tax totals are the sum of the
lines, the grand total is the taxable value plus the tax, and the total is
spelled out again in words. A value that was misread breaks at least one of
those identities. This module runs all of them and reports, per check:

    pass     - the figures agree;
    fail     - they do not, and these fields are implicated;
    skipped  - the bill does not print what the check needs.

`skipped` is never `fail`: a bill that simply does not print a gross or a net
column must not be flagged for it, or the verdict would cry wolf and stop
being read.

The result is stored as `meta.verification`. Passing arithmetic is distinct
from complete extraction. Failed checks and required-field gaps must be
acknowledged against the paper before approval; skipped checks remain visible.

This wraps the integrity checks in invoice_checks - it does not re-implement
them - and adds the identities those did not cover.
"""
import datetime as _dt
import itertools
import re
from typing import Dict, Iterable, List, Optional

from app.services.ocr.invoice_header import gstin_is_valid

# The rates GST is actually charged at, whole and split into CGST + SGST halves.
_GST_RATES = (0.0, 0.1, 0.125, 0.25, 0.5, 1.0, 1.5, 2.5, 3.0, 5.0, 6.0, 7.5, 9.0,
              12.0, 14.0, 18.0, 28.0)
_HEADS = ("cgst", "sgst", "igst", "utgst")
# Confidence given to a field implicated by a failed check, so the review
# screen's existing "needs check" highlighting picks it up.
_FLAGGED_CONFIDENCE = 0.4
_DERIVED_CONFIDENCE = 0.85

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


# ----------------------------------------------------------------- helpers ---

def _v(leaf) -> str:
    return str((leaf or {}).get("value") or "").strip() if isinstance(leaf, dict) else ""


def _n(leaf) -> Optional[float]:
    raw = _v(leaf).replace(",", "").replace("₹", "")
    m = re.search(r"-?\d*\.?\d+", raw)
    if not m:
        return None
    try:
        return float(m.group())
    except ValueError:
        return None


def _close(a: float, b: float, abs_tol: float, rel_tol: float) -> bool:
    return abs(a - b) <= max(abs_tol, abs(b) * rel_tol)


def _year(y: int) -> int:
    return y + 2000 if y < 100 else y


def parse_month(text: str) -> Optional[tuple]:
    """(year, month) from any date form these invoices print, or None.

    Month precision is deliberate: expiries are printed as "Oct-27", "11/2026"
    or "31-May-27", and a month is all a pharmacy compares them by.
    """
    s = (text or "").strip().lower()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.fullmatch(r"(\d{1,2})[./\-](\d{1,2})[./\-](\d{2,4})", s)
    if m:
        return _year(int(m.group(3))), int(m.group(2))
    m = re.fullmatch(r"(?:\d{1,2}[\s./\-])?([a-z]{3})[a-z]*[\s./\-](\d{2,4})", s)
    if m and m.group(1) in _MONTHS:
        return _year(int(m.group(2))), _MONTHS[m.group(1)]
    m = re.fullmatch(r"(\d{1,2})[./\-](\d{2,4})", s)
    if m and 1 <= int(m.group(1)) <= 12:
        return _year(int(m.group(2))), int(m.group(1))
    return None


class _Checks:
    """Collects check results and the fields each failure implicates."""

    def __init__(self) -> None:
        self.items: List[dict] = []

    def add(self, check_id: str, label: str, status: str, message: str = "",
            fields: Iterable[str] = ()) -> None:
        self.items.append({
            "id": check_id, "label": label, "status": status,
            "message": message, "fields": sorted(set(fields)),
        })


def _line(i: int, key: str) -> str:
    return f"line_items[{i}].{key}"


# ------------------------------------------------------------------ checks ---

def _check_reconciliation(c: _Checks, report: dict, printed: Optional[str] = None) -> None:
    ok = report.get("total_reconciles")
    if ok is True:
        c.add("total_reconciles", "Lines add up to the bill total", "pass",
              f"Matched as {report.get('total_reconciled_by') or 'the printed total'}.")
    elif ok is False:
        c.add("total_reconciles", "Lines add up to the bill total", "fail",
              f"The lines add up to {report.get('line_items_total')}, which does not reach "
              f"the total printed on the bill{f' ({printed})' if printed else ''}.", ["invoice.total_amount"])
    else:
        c.add("total_reconciles", "Lines add up to the bill total", "fail",
              "The bill's total could not be read, so the lines cannot be checked against it.",
              ["invoice.total_amount"])


def _check_item_count(c: _Checks, report: dict, items: List[dict]) -> None:
    stated = report.get("stated_item_count")
    if not stated:
        c.add("item_count", "Item count matches the bill", "skipped")
    elif stated == len(items):
        c.add("item_count", "Item count matches the bill", "pass", f"{stated} items, as stated.")
    else:
        c.add("item_count", "Item count matches the bill", "fail",
              f"The bill states {stated} items; {len(items)} were read.")


def _check_gstins(c: _Checks, fields: dict) -> None:
    names = {"supplier": "Supplier", "bill_to": "Bill-to", "ship_to": "Ship-to"}
    for party, name in names.items():
        value = _v((fields.get(party) or {}).get("gstin"))
        check_id = f"gstin_{party}"
        if not value:
            c.add(check_id, f"{name} GSTIN is valid", "skipped")
        elif gstin_is_valid(value):
            c.add(check_id, f"{name} GSTIN is valid", "pass")
        else:
            c.add(check_id, f"{name} GSTIN is valid", "fail",
                  f"{value} fails the GSTIN check digit - a character was misread.",
                  [f"{party}.gstin"])


def _check_supplier_pan(c: _Checks, fields: dict) -> None:
    sup = fields.get("supplier") or {}
    gstin, pan = _v(sup.get("gstin")).upper(), _v(sup.get("pan")).upper()
    if not gstin or not pan or len(gstin) != 15:
        c.add("supplier_pan", "Supplier PAN matches its GSTIN", "skipped")
    elif gstin[2:12] == pan:
        c.add("supplier_pan", "Supplier PAN matches its GSTIN", "pass")
    else:
        c.add("supplier_pan", "Supplier PAN matches its GSTIN", "fail",
              f"PAN {pan} is not the one inside GSTIN {gstin}.",
              ["supplier.gstin", "supplier.pan"])


def _check_line_arithmetic(c: _Checks, items: List[dict]) -> None:
    bad, tested = [], 0
    for i, it in enumerate(items):
        qty, rate, amount = _n(it.get("quantity")), _n(it.get("rate")), _n(it.get("amount"))
        if not qty or not rate or not amount or amount <= 0:
            continue
        # The line before its discount, where the bill prints it: Cipla
        # Health takes 57% off a lotion, and quantity x rate is the base value.
        amount = _n(it.get("gross_amount")) or amount
        tested += 1
        # Discounts shrink a line, tax-inclusive amounts inflate it; only a gross
        # mismatch means a misread column (same band as invoice_checks).
        if not 0.5 <= amount / (qty * rate) <= 1.5:
            bad.append(i)
    _verdict(c, "line_arithmetic", "Quantity x rate matches each line", tested, bad,
             "quantity x rate is nowhere near the amount",
             lambda i: [_line(i, "quantity"), _line(i, "rate"), _line(i, "amount")])


def _check_line_tax(c: _Checks, items: List[dict], fields: Optional[dict] = None) -> None:
    bad, tested = [], 0
    # A bill-wide discount taken before the tax (Hindustan Capsule's 3%):
    # each line is taxed on its share of the bill's printed taxable value.
    amounts = [_n(it.get("amount")) for it in items]
    taxable_total = _n(((fields or {}).get("invoice") or {}).get("total_taxable_amount"))
    line_sum = sum(a for a in amounts if a is not None)
    bill_share = (taxable_total / line_sum if taxable_total and line_sum > 0 and None not in amounts
                  and 0.5 <= taxable_total / line_sum < 1 else None)
    for i, it in enumerate(items):
        taxable = _n(it.get("amount"))
        if not taxable:
            continue
        for head in _HEADS:
            rate, tax = _n(it.get(f"{head}_percent")), _n(it.get(f"{head}_amount"))
            if rate is None or tax is None or rate == 0:
                continue
            tested += 1
            # ...or its value after the line's own discount % (Aurowin's 5%,
            # Sumbiotic's 10%: the tax is charged on what is left).
            disc = _n(it.get("discount_percent"))
            bases = [taxable]
            if disc and 0 < disc < 100:
                bases.append(taxable * (1 - disc / 100.0))
            # ...or after its own discount in money: Pfizer prints DALACIN's
            # 49,770.60 with "Additional Discount 2,488.53-" under it.
            off = _n(it.get("discount_amount"))
            if off and 0 < off < taxable:
                bases.append(taxable - off)
            if bill_share:
                bases.append(taxable * bill_share)
            if not any(_close(b * rate / 100.0, tax, 0.10, 0.01) for b in bases):
                bad.append((i, head))
    _verdict(c, "line_tax", "Each line's tax is its taxable value at the rate", tested,
             bad, "the tax is not the taxable value at the printed rate",
             lambda b: [_line(b[0], f"{b[1]}_amount"), _line(b[0], f"{b[1]}_percent"),
                        _line(b[0], "amount")],
             describe=lambda b: f"line {b[0] + 1} {b[1].upper()}")


def _check_line_net(c: _Checks, items: List[dict], combined: bool = False) -> None:
    # A bill printing one "SGST/UTGST" figure shows it under both heads; it is
    # one tax, so it is added once.
    heads = tuple(h for h in _HEADS if not (combined and h == "utgst"))
    bad, tested = [], 0
    for i, it in enumerate(items):
        net, taxable = _n(it.get("net_amount")), _n(it.get("amount"))
        taxes = [_n(it.get(f"{h}_amount")) for h in heads]
        known = [t for t in taxes if t is not None]
        # Only a net the bill PRINTED tests anything - one we added up passes
        # by construction.
        if net is None or taxable is None or not known or (it.get("net_amount") or {}).get(
                "confidence", 1.0) not in (None, 1.0):
            continue
        tested += 1
        if not _close(taxable + sum(known), net, 0.5, 0.005):
            bad.append(i)
    _verdict(c, "line_net", "Each line's net is its taxable value plus tax", tested, bad,
             "taxable value plus tax does not give the net amount",
             lambda i: [_line(i, "net_amount"), _line(i, "amount")])


def _uniform_cash_discount(items: List[dict]) -> Optional[float]:
    """The share of every line left after a cash discount the bill takes off
    each taxable value and prints no column for - Centaur: "Cash Discount is
    deducted directly from Taxable Value column", 0.5% on every line. None
    unless every line with a gross shows the same share, below one."""
    shares = []
    for it in items:
        gross, disc, taxable = (_n(it.get("gross_amount")), _n(it.get("discount_amount")) or 0.0,
                                _n(it.get("amount")))
        if gross and taxable and gross - disc > 0:
            shares.append(taxable / (gross - disc))
    if len(shares) < 2 or not 0.9 <= min(shares) < 0.9999 or max(shares) - min(shares) > 0.0005:
        return None
    return sum(shares) / len(shares)


def _check_line_discount(c: _Checks, items: List[dict]) -> None:
    bad, tested = [], 0
    share = _uniform_cash_discount(items) or 1.0
    for i, it in enumerate(items):
        gross, disc, taxable = (_n(it.get("gross_amount")), _n(it.get("discount_amount")),
                                _n(it.get("amount")))
        # Not a free line: Cipla Health values its free strips and their
        # discount, and charges nothing for them.
        if gross is None or disc is None or taxable is None or disc == 0 or taxable == 0:
            continue
        tested += 1
        if not _close(gross - disc, taxable, 0.5, 0.005) and not _close((gross - disc) * share, taxable, 0.5, 0.005):
            bad.append(i)
    _verdict(c, "line_discount", "Gross less discount gives the taxable value", tested, bad,
             "gross less discount does not give the taxable value",
             lambda i: [_line(i, "gross_amount"), _line(i, "discount_amount"), _line(i, "amount")])


def _check_head_totals(c: _Checks, fields: dict, items: List[dict]) -> None:
    invoice = fields.get("invoice") or {}
    amounts = [_n(it.get("amount")) for it in items]
    taxable = _n(invoice.get("total_taxable_amount"))
    # Only demand an exact match for the bill-wide discount calculation. On
    # ordinary bills a supplier can itself print row taxes that differ by a
    # few paise from its GST-slab footer.
    bill_discounted = (taxable is not None and amounts and all(a is not None for a in amounts)
                       and sum(amounts) - taxable > 0.01)
    bad, tested = [], 0
    for head in _HEADS:
        printed = _n(invoice.get(f"total_{head}_amount"))
        line_values = [_n(it.get(f"{head}_amount")) for it in items]
        known = [v for v in line_values if v is not None]
        if printed is None or not known or len(known) < len(items) or printed == 0:
            continue
        tested += 1
        # A supplier's printed row taxes can use a different rounding basis,
        # but taxes calculated by us must reconcile to its printed head total
        # to the paisa. The usual ₹1 tolerance hid small derived errors.
        independent_total = (invoice.get(f"total_{head}_amount") or {}).get("confidence") == 1.0
        all_derived = bill_discounted and independent_total and all(
            (it.get(f"{head}_amount") or {}).get("confidence") == _DERIVED_CONFIDENCE
            for it in items)
        tolerance = 0.005 if all_derived else 1.0
        if not _close(sum(known), printed, tolerance, 0 if all_derived else 0.002):
            bad.append(head)
    _verdict(c, "head_totals", "Tax totals equal the sum of the lines", tested, bad,
             "the printed total does not equal the lines' tax",
             lambda h: [f"invoice.total_{h}_amount"],
             describe=lambda h: h.upper())


def _check_rates_give_the_tax(c: _Checks, fields: dict, items: List[dict], combined: bool = False,
                              charges: Optional[List[dict]] = None) -> None:
    """The lines' GST rates, applied to their taxable values, give the tax the
    bill states.

    Catches a misread RATE on a bill whose lines print no tax amounts - the
    case line_tax and head_totals cannot test. MSV on production: the AI read
    two 5% lines as 12% and 18%; every other check passed. A bill-wide discount
    reduces each line's taxable value alike, so the lines are scaled to the
    bill's taxable total before the rates are applied.
    """
    label = "The lines' GST rates give the bill's tax"
    invoice = fields.get("invoice") or {}
    amounts = [_n(it.get("amount")) for it in items]
    rates = [_n(it.get("gst_percent")) for it in items]
    taxable = _n(invoice.get("total_taxable_amount"))
    tax = _n(invoice.get("total_gst_amount"))
    if tax is None:
        heads = ("cgst", "sgst", "igst") + (() if combined else ("utgst",))
        printed = [v for v in (_n(invoice.get(f"total_{h}_amount")) for h in heads) if v is not None]
        tax = sum(printed) if printed else None
    line_sum = sum(a for a in amounts if a is not None)
    # Taxable charges the bill prints with their own rate and tax (freight,
    # packing - read_rate_groups) are in its taxable value and tax but on no
    # line: Soham ERP's 520.00 at 28% is 145.60 of its 3,656.93. Taken out,
    # where the taxable value less them is what the lines add up to.
    if charges and taxable is not None and tax is not None:
        charged = sum(ch["taxable"] for ch in charges)
        if abs(taxable - charged - line_sum) <= max(0.05, 0.0005 * line_sum):
            taxable, tax = taxable - charged, tax - sum(ch["tax"] for ch in charges)
    if (not items or not tax or not taxable or line_sum <= 0
            or any(a is None for a in amounts) or any(r is None for r in rates)):
        c.add("rates_give_tax", label, "skipped")
        return
    # A line's own discount % comes off before its tax (Sumbiotic: 10% off
    # ITSUM-200, whose 1,272.90 is taxed on 1,145.61).
    # Only when the amount is plainly BEFORE that discount - quantity times a
    # price the line prints; Kanchan's amounts are already after theirs.
    own_discount = False
    for i, it in enumerate(items):
        pct, qty = _n(it.get("discount_percent")), _n(it.get("quantity"))
        prices = [_n(it.get(k)) for k in ("rate", "pts", "ptr")]
        # A rate that is a printed trade price already less this discount (Soham
        # ERP: PTR 25.00 less 1% is its Net Rate 24.75) makes quantity x rate
        # the amount AFTER the discount, not before it.
        trade = [p for p in prices[1:] if p]
        if pct and 0 < pct < 100 and prices[0] and any(
                abs(prices[0] - p * (1 - pct / 100.0)) <= 0.011 for p in trade):
            prices = prices[1:]
        before = qty and any(p and abs(qty * p - amounts[i]) <= max(0.05, 0.001 * amounts[i]) for p in prices)
        if pct and 0 < pct < 100 and before:
            amounts[i] = amounts[i] * (1 - pct / 100.0)
            own_discount = True
    line_sum = sum(amounts)
    scale = taxable / line_sum
    if own_discount:
        # A taxable total printed before those discounts (Sumbiotic's 2,719.30)
        # would scale them back up.
        scale = min(scale, 1.0)
    if not 0.5 <= scale <= 1.05:
        # The taxable total is not the lines' value less a discount: freight,
        # or a figure on another basis. Nothing to scale by with confidence.
        c.add("rates_give_tax", label, "skipped")
        return
    expected = sum(a * r / 100.0 for a, r in zip(amounts, rates)) * scale
    if own_discount and not _close(expected, tax, 1.0 + 0.02 * len(items), 0.015):
        # A "rate" may already be net of the discount printed beside it -
        # Mankind's 85.18 x 11 is its taxable 936.98, its 16.66% shown for
        # information - so the lines as they stand are the other reading.
        as_printed = sum(_n(it.get("amount")) * r / 100.0 for it, r in zip(items, rates))
        if 0.5 <= taxable / sum(_n(it.get("amount")) for it in items) <= 1.05:
            as_printed *= taxable / sum(_n(it.get("amount")) for it in items)
            if _close(as_printed, tax, 1.0 + 0.02 * len(items), 0.015):
                expected = as_printed
    if _close(expected, tax, 1.0 + 0.02 * len(items), 0.015):
        if abs(expected - tax) < 0.005:
            message = "The lines' GST rates match the bill's tax."
        elif abs(expected - tax) <= 0.01 * len(items) + 0.005:
            message = "The lines' GST rates agree with the bill's tax within rounding."
        else:
            message = (f"The rates estimate {expected:.2f}; the bill states {tax:.2f}. "
                       "The difference is within the check's tolerance.")
        c.add("rates_give_tax", label, "pass", message)
    else:
        c.add("rates_give_tax", label, "fail",
              f"The lines' rates give tax of {expected:.2f}, but the bill states {tax:.2f} - "
              "a line's GST rate may be misread.",
              [f"line_items[{i}].gst_percent" for i in range(len(items))] + ["invoice.total_gst_amount"])


def _check_rate_groups(c: _Checks, items: List[dict], report: dict) -> None:
    """Where the bill prints its lines in GST rate groups, each group's lines
    add up to its subtotal, its tax is its rate applied, and no line shows
    another rate. Checked against the lines as they stand, so a reviewer's
    edit is checked too."""
    from app.services.ocr.invoice_checks import _group_tax_agrees, match_rate_groups

    label = "Each GST group's lines give its subtotal and tax"
    groups = (report.get("rate_groups") or {}).get("groups") or []
    matched = match_rate_groups(items, groups) if groups and items else None
    if matched is None:
        c.add("rate_groups", label, "skipped")
        return
    bad, fields = [], []
    for n, (group, lines) in enumerate(zip(groups, matched), start=1):
        if not _group_tax_agrees(group, len(lines)):
            bad.append(f"group {n}: {group['rate']:g}% of {group['taxable']:.2f} is not the "
                       f"{group['tax']:.2f} the bill prints")
            fields += [f"line_items[{i}].gst_percent" for i in lines]
        for i in lines:
            rate = _n(items[i].get("gst_percent"))
            if rate is not None and abs(rate - group["rate"]) > 0.001:
                bad.append(f"line {i + 1} shows {rate:g}% in the {group['rate']:g}% group")
                fields.append(f"line_items[{i}].gst_percent")
    if bad:
        c.add("rate_groups", label, "fail", "; ".join(bad[:4]) + ".", fields)
    else:
        c.add("rate_groups", label, "pass", f"{len(matched)} group(s) checked.")


def _check_cross_foot(c: _Checks, fields: dict, report: dict) -> None:
    invoice = fields.get("invoice") or {}
    taxable, gst, total = (_n(invoice.get("total_taxable_amount")),
                           _n(invoice.get("total_gst_amount")), _n(invoice.get("total_amount")))
    derived_tax = any(
        isinstance(it.get(f"{h}_amount"), dict)
        and (it[f"{h}_amount"].get("confidence") or 1.0) < 1.0
        and it[f"{h}_amount"].get("value") not in (None, "")
        for it in fields.get("line_items") or [] for h in _HEADS
    )
    if (taxable is None or gst is None or total is None or gst == 0
            # Tax we worked out from printed rates tests nothing against the
            # bill; and a bill whose total the lines match WITHOUT tax states
            # no tax-inclusive total to foot to.
            or derived_tax or report.get("total_reconciled_by") == "lines"):
        c.add("cross_foot", "Taxable value plus GST gives the total", "skipped")
        return
    # A rupee of round-off, and anything the lines themselves already accounted
    # for (a bill-level discount the reconciliation matched) is allowed for.
    reconciled_by = report.get("total_reconciled_by") or ""
    if _close(taxable + gst, total, 1.5, 0.002) or reconciled_by.startswith("lines - "):
        c.add("cross_foot", "Taxable value plus GST gives the total", "pass")
    elif "invoice value the bill prints" in reconciled_by:
        # The bill foots to its printed invoice value, then deducts a credit
        # note or advance to reach what is payable - said in the warnings.
        c.add("cross_foot", "Taxable value plus GST gives the total", "pass",
              "Taxable value plus GST gives the invoice value the bill prints; the amount payable "
              "differs by an adjustment the bill applies itself.")
    else:
        c.add("cross_foot", "Taxable value plus GST gives the total", "fail",
              f"{taxable:.2f} + {gst:.2f} = {taxable + gst:.2f}, but the bill's total is "
              f"{total:.2f}.",
              ["invoice.total_amount", "invoice.total_taxable_amount", "invoice.total_gst_amount"])


def _check_words(c: _Checks, report: dict) -> None:
    words = report.get("total_in_words")
    if not words:
        c.add("total_in_words", "Total in words agrees with the figures", "skipped")
    elif report.get("total_in_words_disagrees"):
        c.add("total_in_words", "Total in words agrees with the figures", "fail",
              f"The bill spells out {words}, which its own figures do not add up to.",
              ["invoice.total_amount"])
    else:
        c.add("total_in_words", "Total in words agrees with the figures", "pass")


def _check_price_ladder(c: _Checks, items: List[dict]) -> None:
    bad, tested = [], 0
    for i, it in enumerate(items):
        mrp, ptr, pts, rate = (_n(it.get(k)) for k in ("mrp", "ptr", "pts", "rate"))
        if not mrp:
            continue
        prices = [p for p in (ptr, pts, rate) if p]
        if not prices:
            continue
        tested += 1
        # Trade prices sit at or below MRP, and PTS at or below PTR. A small
        # margin allows for rounding in the printed figures.
        if any(p > mrp * 1.005 for p in prices) or (ptr and pts and pts > ptr * 1.005):
            bad.append(i)
    _verdict(c, "price_ladder", "Prices sit below MRP, PTS below PTR", tested, bad,
             "a trade price is above MRP, or PTS above PTR",
             lambda i: [_line(i, k) for k in ("mrp", "ptr", "pts", "rate")])


def _check_gst_rates(c: _Checks, items: List[dict]) -> None:
    bad, tested = [], 0
    for i, it in enumerate(items):
        for key in ("gst_percent",) + tuple(f"{h}_percent" for h in _HEADS):
            rate = _n(it.get(key))
            if rate is None:
                continue
            tested += 1
            if not any(abs(rate - r) < 0.001 for r in _GST_RATES):
                bad.append((i, key))
    _verdict(c, "gst_rates", "Every tax rate is a real GST rate", tested, bad,
             "is not a GST rate", lambda b: [_line(b[0], b[1])],
             describe=lambda b: f"line {b[0] + 1} {b[1].replace('_percent', '').upper()}%")


def _check_dates(c: _Checks, fields: dict, items: List[dict], today: _dt.date,
                 goods_coming_back: bool = False) -> None:
    invoice = fields.get("invoice") or {}
    inv = parse_month(_v(invoice.get("invoice_date")))
    problems: List[str] = []
    implicated: List[str] = []
    tested = False
    if inv:
        tested = True
        if inv > (today.year, today.month):
            problems.append("the invoice date is in the future")
            implicated.append("invoice.invoice_date")
    for i, it in enumerate(items):
        exp = parse_month(_v(it.get("expiry")))
        mfg = parse_month(_v(it.get("mfg_date")))
        # Expired stock is what a credit note for non-saleable goods takes
        # back (Ajanta): expired before the note's date is its point.
        if exp and inv and not goods_coming_back:
            tested = True
            if exp < inv:
                problems.append(f"line {i + 1} expired before the invoice date")
                implicated.append(_line(i, "expiry"))
        if exp and mfg:
            tested = True
            if mfg > exp:
                problems.append(f"line {i + 1} is manufactured after it expires")
                implicated += [_line(i, "expiry"), _line(i, "mfg_date")]
    if not tested:
        c.add("dates", "Dates are possible", "skipped")
    elif problems:
        c.add("dates", "Dates are possible", "fail", "; ".join(problems[:4]).capitalize() + ".",
              implicated)
    else:
        c.add("dates", "Dates are possible", "pass")


def _check_irn(c: _Checks, fields: dict) -> None:
    """A GST IRN is exactly 64 hex characters; anything else was cut short -
    usually wrapped across lines in a narrow column, as Menarini's and JB's
    were - and would match nothing on the GST portal."""
    irn = _v((fields.get("invoice") or {}).get("irn"))
    if not irn:
        c.add("irn", "IRN is complete", "skipped")
    elif re.fullmatch(r"[0-9A-Fa-f]{64}", irn):
        c.add("irn", "IRN is complete", "pass")
    else:
        c.add("irn", "IRN is complete", "fail",
              f"The IRN read has {len(irn)} characters; a GST IRN has 64.", ["invoice.irn"])


def _check_hsn(c: _Checks, items: List[dict]) -> None:
    bad, tested = [], 0
    for i, it in enumerate(items):
        raw = _v(it.get("hsn"))
        if not raw:
            continue
        tested += 1
        if not re.fullmatch(r"\d{4}|\d{6}|\d{8}", re.sub(r"[\s.]", "", raw)):
            bad.append(i)
    _verdict(c, "hsn", "HSN codes have 4, 6 or 8 digits", tested, bad,
             "the HSN code is not 4, 6 or 8 digits", lambda i: [_line(i, "hsn")])


def _verdict(c: _Checks, check_id: str, label: str, tested: int, bad: list, problem: str,
             fields_for, describe=lambda i: f"line {i + 1}") -> None:
    """Turn a per-line test into one check: skipped, pass, or fail naming lines."""
    if not tested:
        c.add(check_id, label, "skipped")
    elif not bad:
        c.add(check_id, label, "pass", f"{tested} checked.")
    else:
        where = ", ".join(describe(b) for b in bad[:6]) + (" ..." if len(bad) > 6 else "")
        fields: List[str] = []
        for b in bad:
            fields += fields_for(b)
        c.add(check_id, label, "fail", f"{where}: {problem}.", fields)


# ------------------------------------------------------------ line verdicts ---

# The line fields a verdict vouches for: a failed check on one of these makes
# the line one to check. A 7-digit HSN or an odd expiry does not unsettle the
# figures - those checks speak for themselves.
_FIGURE = re.compile(r"quantity|free_quantity|rate|amount|gross_amount|net_amount|discount_\w+|scheme_\w+"
                     r"|cd_\w+|gst_percent|(?:cgst|sgst|igst|utgst)_(?:percent|amount)")


def _line_bases(it: dict) -> List[tuple]:
    """(how, value): what the line's amount may be, from its quantity and rate
    and the discounts it prints - each applied the ways bills apply them."""
    q, r = _n(it.get("quantity")), _n(it.get("rate"))
    if q is None or r is None:
        return []
    free = _n(it.get("free_quantity")) or 0.0
    pcts = [x for x in (_n(it.get(k)) for k in ("discount_percent", "scheme_percent", "cd_percent"))
            if x and 0 < x < 100]
    offs = [x for x in (_n(it.get(k)) for k in ("discount_amount", "cd_amount", "scheme_value")) if x and x > 0]
    out = []
    for qty, qhow in ((q, ""), (q - free, " less the free quantity") if 0 < free < q else (None, "")):
        if qty is None:
            continue
        base = qty * r
        priced = [("quantity x rate" + qhow, base)]
        for k in range(1, len(pcts) + 1):
            for combo in itertools.combinations(pcts, k):
                each = 1.0
                for p in combo:
                    each *= 1 - p / 100.0
                priced.append(("quantity x rate less its discount %" + qhow, base * each))
                priced.append(("quantity x rate less its discount %" + qhow, base * (1 - sum(combo) / 100.0)))
        for how, value in priced:
            out.append((how, value))
            for k in range(1, len(offs) + 1):
                for combo in itertools.combinations(offs, k):
                    out.append((how + " and its discount", value - sum(combo)))
    return out


def _tie(it: dict, share: Optional[float] = None) -> Optional[str]:
    """How the line's figures agree, to the paisa, or None when they do not."""
    q, r, a = _n(it.get("quantity")), _n(it.get("rate")), _n(it.get("amount"))
    if q is None or r is None or a is None:
        return None
    # Rate printed to the paisa: a quantity of 840 can be 4.20 off by rounding.
    tol = 0.02 + 0.005 * abs(q)
    for how, value in _line_bases(it):
        if abs(value - a) <= tol:
            return how
        if share and abs(value * share - a) <= tol + 0.0005 * a:
            return how + f" less the same {100 * (1 - share):.2f}% as every line of the bill"
    gross, off = _n(it.get("gross_amount")), _n(it.get("discount_amount"))
    if gross is not None and abs(q * r - gross) <= tol and off is not None and abs(gross - off - a) <= 0.02:
        return "gross less its discount"
    return None


def _unprinted_cash_discount(items: List[dict]) -> Optional[float]:
    """The share every line keeps of quantity x rate when the bill takes the
    same off each and prints no figure for it - Zuventus and Sanofi charge
    99.5% on every line, Brinton 10/11 (one in eleven free). None unless at
    least two lines show the same share to four places, from 90% to under
    100%."""
    shares = []
    for it in items:
        q, r, a = _n(it.get("quantity")), _n(it.get("rate")), _n(it.get("amount"))
        if q and r and a and q * r > 0 and _tie(it) is None:
            shares.append(a / (q * r))
    if len(shares) < 2 or not 0.9 <= min(shares) < 0.9999 or max(shares) - min(shares) > 0.0001:
        return None
    return sum(shares) / len(shares)


def _discount_fits(it: dict, how: str) -> Optional[str]:
    """None when every discount the line prints is part of its figures; else
    the discount that is not. A line can agree without its discount and still
    be right, when the discount sits elsewhere: inside the rate (Gujarat
    Enzyme's PTS 6,750 less 3% is its rate 6,547.50), in the gross (Lupin),
    in the tax base only (Aurowin taxes 95% of the amount), or as the value of
    the free goods (Troikaa). A discount none of that explains - Brinton's
    "70.20%", its rate read into the discount column - is not."""
    # The line's own discounts already in its figures, or nothing charged. A
    # bill-wide cash discount does not account for a discount printed on the
    # line: Brinton's three lines keep 10/11 of quantity x rate each, one of
    # eleven free, with the free goods' value read into "discount %".
    if "its discount" in how or "free line" in how:
        return None
    q, r, a = _n(it.get("quantity")), _n(it.get("rate")), _n(it.get("amount"))
    free = _n(it.get("free_quantity")) or 0.0
    gross, net = _n(it.get("gross_amount")), _n(it.get("net_amount"))
    heads = [(_n(it.get(f"{h}_percent")), _n(it.get(f"{h}_amount"))) for h in _HEADS]
    gst = sum(p for p, t in heads if p) or _n(it.get("gst_percent")) or 0.0
    tax = sum(t for p, t in heads if t is not None) if any(t is not None for p, t in heads) else (
        net - a if net is not None and a is not None else None)
    # Not a scheme %: it names the free goods on offer (Zydus prints "SCH%
    # 10.00" on a line charged in full, with no free goods given), not money
    # taken off the line.
    for key in ("discount_percent", "cd_percent"):
        d = _n(it.get(key))
        if not d or d <= 0:
            continue
        keep = 1 - d / 100.0
        fits = (
            (0 < d < 100 and gross is not None and _close(gross * keep, a, 0.05, 0.001))
            or (0 < d < 100 and any(p is not None and _close(p * keep, r, 0.011, 0.0005)
                                    for p in (_n(it.get(k)) for k in ("ptr", "pts", "mrp"))))
            or (0 < d < 100 and gst and tax is not None and _close(a * keep * gst / 100.0, tax, 0.1, 0.01))
            # A scheme printed as a share of the goods: 2 free on 12 is 16.66%.
            or (free and q and _close(100.0 * free / (q + free), d, 0.05, 0.0) or free and q
                and _close(100.0 * free / q, d, 0.05, 0.0))
        )
        if not fits:
            return f"{key.replace('_', ' ')} {d:g}%"
    for key in ("discount_amount", "cd_amount", "scheme_value"):
        off = _n(it.get(key))
        if not off or off <= 0:
            continue
        fits = ((free and r is not None and _close(free * r, off, 0.05, 0.001))
                or (gross is not None and _close(gross - off, a, 0.05, 0.001))
                or (gst and tax is not None and _close((a - off) * gst / 100.0, tax, 0.1, 0.01)))
        if not fits:
            return f"{key.replace('_', ' ')} {off:,.2f}"
    return None


def _fewer_units(q: float, r: float, a: float) -> Optional[str]:
    """The note for a line charged for a whole number of units fewer than it
    lists - Hetero's credit note lists 117 and credits exactly 97 x 20.38,
    the other 20 most likely free goods it does not show. Still to check: a
    quantity misread from a photo would look the same."""
    if not r or not 0 < a < q * r:
        return None
    units = a / r
    whole = round(units)
    if whole < 1 or abs(units - whole) * r > 0.011:
        return None
    return (f"The amount is exactly {whole:g} x {r:,.2f}: {q - whole:g} of the {q:g} units are not "
            "charged, most likely free goods the bill does not show. Confirm the quantity on the paper.")


def line_verdicts(items: List[dict], checks: List[dict]) -> List[dict]:
    """Each line, verified or to check, and why.

    Verified: its quantity, rate and amount agree to the paisa - after the
    discounts the line itself prints - and no check found anything wrong on
    it. A misread figure almost never lands on a value that still agrees, so
    such a line can be trusted without looking at the paper. Anything else is
    to check, saying what did not agree. This vouches for the figures only:
    names, batches and dates are not arithmetic.
    """
    implicated: Dict[int, List[str]] = {}
    for check in checks:
        if check.get("status") != "fail":
            continue
        for path in check.get("fields") or []:
            m = re.fullmatch(r"line_items\[(\d+)\]\.(\w+)", path)
            if m and _FIGURE.fullmatch(m.group(2)) and check["label"] not in implicated.setdefault(int(m.group(1)), []):
                implicated[int(m.group(1))].append(check["label"])
    share = _unprinted_cash_discount(items)
    out = []
    for i, it in enumerate(items):
        q, r, a = _n(it.get("quantity")), _n(it.get("rate")), _n(it.get("amount"))
        missing = [k for k, x in (("quantity", q), ("rate", r), ("amount", a)) if x is None]
        how = None
        if missing:
            note = f"No {' or '.join(missing)} to check the line by."
        elif a == 0:
            # Free goods (rate 0) or a line discounted to nothing - Ajanta's
            # expired returns credited at 100% special discount.
            off = _n(it.get("discount_amount"))
            # ...or a free supply the bill marks with nil tax beside it:
            # Cipla Health's "1-F" strip and Bharat's replacement stock.
            taxes = [_n(it.get(f"{h}_amount")) for h in _HEADS]
            nil_tax = any(t is not None for t in taxes) and all(not t for t in taxes)
            free = _v(it.get("free_supply")).lower() == "true" or nil_tax
            if r == 0 or free or (off is not None and abs(q * r - off) <= 0.02 + 0.005 * abs(q)):
                how = "a free line, charged nothing"
                note = "Charged nothing, as the bill shows."
            else:
                note = "Charged nothing although it has a rate - check it is free."
        else:
            how = _tie(it, share)
            note = "" if how else (_fewer_units(q, r, a) or
                                   f"Quantity x rate is {q * r:,.2f}; the amount is {a:,.2f} "
                                   "and the line prints no discount that explains it.")
        loose = _discount_fits(it, how) if how else None
        if loose:
            how, note = None, (f"Quantity x rate gives the amount, so the printed {loose} is not part "
                               "of it - check that discount against the paper.")
        elif how and implicated.get(i):
            how, note = None, "Figures agree, but: " + "; ".join(implicated[i]) + "."
        elif how:
            note = f"Amount is {how}."
        out.append({"status": "verified" if how else "check", "note": note})
    return out


# -------------------------------------------------------------------- entry ---

def verify_invoice(fields: dict, report: dict, today: Optional[_dt.date] = None,
                   extra: Optional[List[dict]] = None, page_text: Optional[str] = None) -> dict:
    """Run every check. `report` is reconcile_invoice's result (as stored in
    meta); `extra` adds checks computed elsewhere - the scan cross-read."""
    items = fields.get("line_items") or []
    today = today or _dt.date.today()
    c = _Checks()
    _check_reconciliation(c, report, ((fields.get("invoice") or {}).get("total_amount") or {}).get("value"))
    _check_cross_foot(c, fields, report)
    _check_words(c, report)
    _check_item_count(c, report, items)
    _check_head_totals(c, fields, items)
    _check_line_arithmetic(c, items)
    _check_line_tax(c, items, fields)
    _check_line_net(c, items, combined=bool(report.get("sgst_utgst_combined")))
    _check_line_discount(c, items)
    _check_price_ladder(c, items)
    _check_gst_rates(c, items)
    _check_rates_give_the_tax(c, fields, items, combined=bool(report.get("sgst_utgst_combined")),
                              charges=(report.get("rate_groups") or {}).get("charges"))
    _check_rate_groups(c, items, report)
    _check_dates(c, fields, items, today,
                 goods_coming_back=report.get("document_kind") in ("credit_note", "return"))
    _check_hsn(c, items)
    _check_irn(c, fields)
    _check_gstins(c, fields)
    _check_supplier_pan(c, fields)
    from app.services.ocr.document_kind import check as kind_check

    kind = kind_check(report.get("document_kind"))
    if kind:
        c.items.append(kind)
    # Whatever the bill prints that we did not read (missed_fields.py).
    from app.services.ocr.missed_fields import missed_check

    c.items.append(missed_check(fields, page_text or report.get("page_text") or ""))
    for check in extra or []:
        c.items.append(check)

    from app.services.ocr.coverage import requirements, summarize

    lines = line_verdicts(items, c.items)
    return summarize({
        "checks": c.items,
        "review_requirements": requirements(fields, report),
        "acknowledged": [],
        "lines": lines,
        "lines_verified": sum(x["status"] == "verified" for x in lines),
    })


def flag_failed_fields(fields: dict, verification: dict) -> None:
    """Lower the confidence of every field a failed check implicates, so the
    existing review highlighting and "needs check" filter show it."""
    for check in verification.get("checks") or []:
        if check["status"] != "fail":
            continue
        for path in check.get("fields") or []:
            leaf = _resolve(fields, path)
            if isinstance(leaf, dict) and leaf.get("value") not in (None, ""):
                current = leaf.get("confidence")
                leaf["confidence"] = min(current if current is not None else 1.0,
                                         _FLAGGED_CONFIDENCE)


def _resolve(fields: dict, path: str):
    m = re.fullmatch(r"line_items\[(\d+)\]\.(\w+)", path)
    if m:
        items = fields.get("line_items") or []
        i = int(m.group(1))
        return items[i].get(m.group(2)) if i < len(items) else None
    section, _, key = path.partition(".")
    return (fields.get(section) or {}).get(key)


def open_checks(verification: Optional[dict]) -> List[Dict[str, str]]:
    """Failed checks not yet acknowledged - what stands between review and approval."""
    if not verification:
        return []
    done = {a.get("id") for a in verification.get("acknowledged") or []}
    return [
        {"id": x["id"], "label": x["label"], "message": x.get("message", "")}
        for x in (verification.get("checks") or []) + (verification.get("review_requirements") or [])
        if x["status"] == "fail" and x["id"] not in done
    ]


# Checks made from the page itself, which an edit cannot re-run: carried over.
_CARRIED_CHECKS = ("cross_read", "ai_review")


def reverify(doc_type: str, old_payload: dict, fields: dict) -> dict:
    """The document's meta, re-checked after a reviewer's edit.

    Before this, an edit replaced the fields and left the checks as they were:
    a reviewer who corrected a misread total still saw its warning, and one who
    mistyped a figure saw no warning at all. The checks now follow the data.

    The scan's second reading is not repeated - the reviewer is now the second
    reader - but its verdict is not dropped either: a disputed value the
    reviewer changed counts as resolved; one left untouched stays disputed.
    Acknowledgements are cleared, because the data they vouched for changed.
    """
    from app.services.ocr.invoice_checks import reconcile_invoice

    meta = dict((old_payload or {}).get("meta") or {})
    if doc_type == "prescription":
        from app.services.ocr.prescription_review import verify_prescription
        meta["verification"] = verify_prescription(fields, meta)
        return meta
    if doc_type != "invoice":
        return meta
    report = reconcile_invoice(fields, meta.get("stated_item_count"), meta.get("total_in_words"),
                               page_text=meta.get("page_text"), slab_summary=meta.get("slab_summary"))
    report.pop("warnings", None)
    meta.update({k: v for k, v in report.items() if k != "total_in_words" or v is not None})

    old_fields = (old_payload or {}).get("fields") or {}
    carried = []
    for check in ((meta.get("verification") or {}).get("checks") or []):
        if check.get("id") not in _CARRIED_CHECKS:
            continue
        if check["status"] == "pass" and old_fields != fields:
            # These checks do not retain the complete list of values they
            # confirmed. After any edit, their old pass cannot vouch for the
            # replacement data (including row additions or reordering).
            check = {**check, "status": "skipped",
                     "message": "The fields were edited after the second reading. "
                                "Confirm the current values against the paper."}
        if check["status"] == "fail":
            changed = [p for p in check.get("fields") or []
                       if _v(_resolve(old_fields, p)) != _v(_resolve(fields, p))]
            if check.get("fields") and len(changed) == len(check["fields"]):
                check = {**check, "status": "skipped",
                         "message": "The disputed values were edited. The second reading has not "
                                    "checked the replacement values; confirm them against the paper."}
        carried.append(check)

    verification = verify_invoice(fields, meta, extra=carried)
    flag_failed_fields(fields, verification)
    meta["verification"] = verification
    from app.services.ocr.choices import settle_checks

    settle_checks(meta)
    meta["warnings"] = [f"{c['label']}: {c['message']}" for c in verification["checks"]
                        if c["status"] == "fail"]
    return meta
