"""Made-up documents in the shapes a partner's clients send - an invoice, a GRN, a
sales order - with everything printed on them known. No party here is real."""
import io
import random
from decimal import ROUND_HALF_UP
from decimal import Decimal as D

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.ocr.invoice_header import gstin_is_valid


def _gstin(first14: str) -> str:
    return next(first14 + c for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if gstin_is_valid(first14 + c))


SELLER = {"name": "XYZ Pharma Distributors", "address": "12, GIDC Estate, Vatva, Ahmedabad 382445",
          "gstin": _gstin("24ABCDE1234F1Z")}
BUYER = {"name": "ABC Pharma Ltd.", "address": "7, Ring Road, Surat 395002", "gstin": _gstin("24AAACB4321K1Z")}
FAR_BUYER = {**BUYER, "address": "7, Link Road, Mumbai 400064", "gstin": _gstin("27AAACB4321K1Z")}
_NAMES = ["PARACETAMOL 650 TAB", "AZITHRO 500 TAB", "PANTOPRAZOLE 40 TAB", "AMOXYCLAV 625 TAB",
          "TELMISARTAN 40 TAB", "METFORMIN 500 TAB"]
CENT = D(".01")


def item(n: int, quantity: int, rate: str, gst: int, free: int = 0) -> dict:
    amount = (quantity * D(rate)).quantize(CENT, ROUND_HALF_UP)
    half = (amount * gst / 200).quantize(CENT, ROUND_HALF_UP)
    return {"name": _NAMES[n % len(_NAMES)], "hsn": "30049099", "batch": f"PCM{2401 + n}",
            "expiry": f"{n % 12 + 1:02d}/{27 + n % 2}", "mrp": (D(rate) * D("1.4")).quantize(CENT, ROUND_HALF_UP),
            "quantity": quantity, "free": free, "rate": D(rate), "amount": amount, "gst": gst,
            "half": half, "tax": 2 * half}


def items(count: int = 6, seed: int = 1) -> list:
    pick = random.Random(seed)
    return [item(n, pick.choice([10, 20, 30, 50, 100]), str(D(pick.randint(1200, 9000)) / 100),
                 pick.choice([5, 12, 18]), pick.choice([0, 2, 5])) for n in range(count)]


GST_COLUMNS = (["GST%", "CGST", "SGST"], lambda i: [i["gst"], i["half"], i["half"]])


def document(title="TAX INVOICE", number="Invoice No: INV-7781", lines=None, seller=SELLER, buyer=BUYER,
             tax=GST_COLUMNS, names=("Batch", "Exp", "Qty", "Free", "Taxable"), igst=False, extra=()) -> tuple:
    """(PDF, its lines, its total). `tax` is the tax columns' headings and cells;
    None prints a document with no tax, batch or expiry, as an order is."""
    lines = lines or items()

    def text(words, bold=False, size=8):
        return Paragraph(words, ParagraphStyle("t", fontName="Helvetica-Bold" if bold else "Helvetica",
                                               fontSize=size, leading=size + 3))

    head = [text(title, True, 12), text(seller["name"], True, 11)]
    head += [text(seller["address"])] if seller.get("address") else []
    head += [text(f"GSTIN: {seller['gstin']}")] if seller.get("gstin") else []
    head += [text(f"{number} &nbsp;&nbsp;&nbsp; Date: 20/12/2026", True), *(text(e) for e in extra),
             text("Bill To:", True), text(buyer["name"], True), text(buyer["address"]),
             text(f"GSTIN: {buyer['gstin']}"), Spacer(1, 6)]
    batch, expiry, quantity, free, amount = names
    if tax:
        rows = [["Sr", "Product Name", "HSN", batch, expiry, "MRP", quantity, free, "Rate", amount, *tax[0]]] + [
            [n, i["name"], i["hsn"], i["batch"], i["expiry"], i["mrp"], i["quantity"], i["free"] or "", i["rate"],
             i["amount"], *tax[1](i)] for n, i in enumerate(lines, 1)]
    else:
        rows = [["Sr", "Product Name", quantity, "Rate", "Amount"]] + [
            [n, i["name"], i["quantity"], i["rate"], i["amount"]] for n, i in enumerate(lines, 1)]
    table = Table([[str(c) for c in row] for row in rows], repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 7)]))
    before, half = sum(i["amount"] for i in lines), sum(i["half"] for i in lines)
    total = before + (2 * half if tax else 0)
    foot = [Spacer(1, 8)]
    if tax:
        foot += [text(f"Taxable Total: {before:,.2f}")] + (
            [text(f"IGST: {2 * half:,.2f}")] if igst else [text(f"CGST: {half:,.2f}"), text(f"SGST: {half:,.2f}")])
    foot.append(text(f"Grand Total: {total:,.2f}", True, 10))
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=24, rightMargin=24, topMargin=20,
                      bottomMargin=20).build([*head, table, *foot])
    return out.getvalue(), lines, total
