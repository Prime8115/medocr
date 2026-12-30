"""Fields as a partner's programs know them: by number and by name.

`fieldId` 9 is `ExpDate`, whose code is EXP_DATE. The first seventeen are fixed
by the integration document partners build against (docs/PARTNER_API.md) and
never change; the rest of MediScan's fields follow, and custom fields start at
1001. Inside MediScan a field is always its Field Master code ("expiry").
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from app.services import invoice_fields

GST_AMOUNT = "gst_amount"

# Field Master code -> (number, API name, API code)
AGREED: Dict[str, Tuple[int, str, str]] = {
    "supplier": (1, "CompanyName", "COMPANY_NAME"),
    "supplier_gstin": (2, "GSTNNO", "GSTIN"),
    "final_amount": (3, "InvoiceAmount", "INVOICE_AMT"),
    "supplier_address": (4, "Address", "ADDRESS"),
    "total_discount_amount": (5, "DiscountAmount", "HDR_DISC_AMT"),
    "product_code": (6, "ItemCode", "ITEM_CODE"),
    "description": (7, "ItemName", "ITEM_NAME"),
    "batch_no": (8, "Batch", "BATCH"),
    "expiry": (9, "ExpDate", "EXP_DATE"),
    "quantity": (10, "Qty", "QTY"),
    "free_quantity": (11, "FreeQty", "FREE_QTY"),
    "amount": (12, "ItemAmount", "ITEM_AMT"),
    "gst_percent": (13, "GstPer", "GST_PER"),
    GST_AMOUNT: (14, "GstAmount", "GST_AMT"),
    "discount_amount": (15, "DiscountAmount", "ITEM_DISC_AMT"),
    "dl_no_1": (16, "DrugLicenceNo", "DL_NO"),
    "mrp": (17, "MRP", "MRP"),
}
FIRST_CUSTOM_NUMBER = 1001

_TYPES = {"string": "Text", "number": "Number", "decimal": "Number", "date": "Date", "boolean": "Boolean"}


def _numbers() -> Dict[str, int]:
    """Every built-in field's number. New built-in fields go at the end of
    their list in invoice_fields, so a number, once given, is never reused:
    header fields count from 101 and detail fields from 301."""
    out = {code: number for code, (number, _, _) in AGREED.items()}
    header = 101
    for code in invoice_fields.HEADER_PATHS:
        if code not in out:
            out[code] = header
        header += 1
    detail = 301
    for code in invoice_fields.DETAIL_CODES:
        if code not in out:
            out[code] = detail
        detail += 1
    return out


NUMBERS = _numbers()


def pascal(code: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[_\s]+", str(code or "")) if part)


def api_name(code: str, own: Optional[str] = None) -> str:
    return own or (AGREED[code][1] if code in AGREED else pascal(code))


def api_code(code: str) -> str:
    return AGREED[code][2] if code in AGREED else code.upper()


def api_type(code: str, data_type: str) -> str:
    if code.endswith("_gstin"):
        return "GSTIN"
    if code.endswith("_percent"):
        return "Percent"
    return _TYPES.get(data_type, "Text")


# --- a partner's own format rule -------------------------------------------------------

MAX_RULE = 200
MAX_VALUE = 100
_MAX_STEPS = 1_000_000


def check_rule(rule: Optional[str]) -> Optional[str]:
    """The regular expression, when it is one we can run on every value read.
    A pattern can be written to take hours on one short value ("(a+)+$"), so
    what makes that possible - a repeat inside a repeat, several open-ended
    repeats, look-around, back-references - is refused."""
    text = str(rule or "").strip()
    if not text:
        return None
    if len(text) > MAX_RULE:
        raise ValueError(f"A format rule is at most {MAX_RULE} characters.")
    try:
        re.compile(text)
        tree = re._parser.parse(text)
    except (re.error, RecursionError, OverflowError) as exc:
        raise ValueError(f"The format rule is not a regular expression: {exc}")
    steps = _steps(tree, inside_repeat=False)
    if steps > _MAX_STEPS:
        raise ValueError("This format rule has too many open-ended repeats. Give their lengths, e.g. {4,8}.")
    return text


def _steps(tree, inside_repeat: bool) -> int:
    from re import _constants as sre

    steps = 1
    for op, arg in tree:
        if op in (sre.MAX_REPEAT, sre.MIN_REPEAT, getattr(sre, "POSSESSIVE_REPEAT", None)):
            low, high, body = arg
            varies = low != high
            if inside_repeat and varies:
                raise ValueError("A format rule cannot have a repeat inside a repeat.")
            inner = _steps(body, inside_repeat=inside_repeat or int(high) > 1)
            steps *= max(1, (min(int(high), MAX_VALUE) - low + 1) if varies else 1) * inner
        elif op is sre.SUBPATTERN:
            steps *= _steps(arg[-1], inside_repeat)
        elif op is sre.BRANCH:
            if inside_repeat:
                raise ValueError("A format rule cannot repeat a choice between alternatives.")
            steps *= sum(_steps(branch, inside_repeat) for branch in arg[1])
        elif op in (sre.ASSERT, sre.ASSERT_NOT, sre.GROUPREF, sre.GROUPREF_EXISTS):
            raise ValueError("A format rule cannot look around or refer back to a group.")
        elif op is getattr(sre, "ATOMIC_GROUP", None):
            steps *= _steps(arg, inside_repeat)
    return steps


def follows_rule(rule: Optional[str], value: str) -> bool:
    if not rule or not value:
        return True
    if len(value) > MAX_VALUE:
        return False
    try:
        return re.fullmatch(rule, value) is not None
    except re.error:
        return True


def quoted_labels(text: Optional[str]) -> List[str]:
    """The labels a hint puts in quotes: 'Printed under the address, label
    "D.L. No."' names one."""
    found = re.findall(r"[\"“”„]([^\"“”„]{1,60})[\"“”]", str(text or ""))
    return [" ".join(f.split()) for f in found if re.search(r"[A-Za-z0-9]", f)]
