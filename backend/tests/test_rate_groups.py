"""GST rates printed per group, not per line (Soham ERP): each line takes its
group's rate only when the lines add up to the group's subtotal, and the
checks hold the groups, the charges and a reviewer's edits to them."""
from app.services.ocr.invoice_checks import match_rate_groups, rates_from_rate_groups, read_rate_groups
from app.services.ocr.verify import verify_invoice

# The rows as the Soham ERP bill prints them (names and figures synthetic).
PAGE = """Sr. Company Product Description Packing HSN / SAC MRP Batch No. Exp.Dt. Qty Q.Dis. P.T.R. Disc % Net Rate Amount
Taxable Amount : 585990.90 IGST % : 0.00 0.00
1 MAKER PK PRODUCT 0 1X10 TAB 3004 95.00 PK01 Mar-26 9850 25.00 1 24.75 243787.50
2 MAKER PK PRODUCT 18 1X18 STRIP 21069099 135.00 PK18 Mar-26 12345 1234F 28.00 1 27.72 342203.40
Taxable Amount : 386.10 IGST % : 12.00 46.33
3 MAKER PK PRODUCT 12 1X12 STRIP 30041090 145.00 PK12 Mar-28 15 26.00 1 25.74 386.10
Taxable Amount : 12375.00 IGST % : 28.00 3465.00
4 MAKER PK PRODUCT 28 1X28 STRIP 8903 165.00 PK028 Mar-26 250 50.00 1 49.50 12375.00
Total of Taxable Charges : 520.00 IGST % : 28.00 145.60
Total Taxable Value : 599272.00 22460 1234.00 Basic 598752.00
IGST VALUE 3656.93
"""


def _leaf(v):
    return {"value": v, "confidence": 1.0}


def _items():
    rows = [("9850", "25.00", "24.75", "243787.50"), ("12345", "28.00", "27.72", "342203.40"),
            ("15", "26.00", "25.74", "386.10"), ("250", "50.00", "49.50", "12375.00")]
    return [{"description": _leaf(f"PRODUCT {n}"), "quantity": _leaf(q), "ptr": _leaf(p), "rate": _leaf(r),
             "discount_percent": _leaf("1"), "amount": _leaf(a)}
            for n, (q, p, r, a) in zip((0, 18, 12, 28), rows)]


def _fields(items=None):
    return {"line_items": items if items is not None else _items(),
            "invoice": {"total_taxable_amount": _leaf("599272.00"), "total_gst_amount": _leaf("3656.93"),
                        "total_igst_amount": _leaf("3656.93"), "total_amount": _leaf("602928.93")}}


def _check(verification, check_id):
    return next(c for c in verification["checks"] if c["id"] == check_id)


def test_the_groups_and_charges_are_read_in_page_order():
    found = read_rate_groups(PAGE)
    assert found["groups"] == [{"taxable": 585990.90, "rate": 0.0, "tax": 0.0},
                               {"taxable": 386.10, "rate": 12.0, "tax": 46.33},
                               {"taxable": 12375.00, "rate": 28.0, "tax": 3465.00}]
    assert found["charges"] == [{"taxable": 520.00, "rate": 28.0, "tax": 145.60}]


def test_a_rate_split_into_cgst_and_sgst_is_their_sum():
    found = read_rate_groups("Taxable Amount : 1,000.00 CGST % : 6.00 60.00 SGST % : 6.00 60.00")
    assert found["groups"] == [{"taxable": 1000.0, "rate": 12.0, "tax": 120.0}]


def test_a_bill_without_group_rows_has_none():
    assert read_rate_groups("Taxable Amount 585990.90\nTotal 602928.93") is None
    assert read_rate_groups("") is None and read_rate_groups(None) is None


def test_each_line_takes_its_groups_rate():
    fields = _fields()
    found = rates_from_rate_groups(fields, PAGE)
    assert found["matched"] and found["filled"] == 4
    assert [i["gst_percent"]["value"] for i in fields["line_items"]] == ["0.00", "0.00", "12.00", "28.00"]


def test_lines_that_do_not_add_up_to_the_groups_get_no_rates():
    items = _items()
    items[1]["amount"] = _leaf("342203.00")  # misread by 0.40
    fields = _fields(items)
    assert rates_from_rate_groups(fields, PAGE)["matched"] is False
    assert all("gst_percent" not in i for i in fields["line_items"])


def test_a_line_keeps_the_rate_it_prints():
    items = _items()
    items[2]["gst_percent"] = _leaf("12")
    fields = _fields(items)
    assert rates_from_rate_groups(fields, PAGE)["filled"] == 3
    assert fields["line_items"][2]["gst_percent"]["value"] == "12"


def test_a_group_whose_tax_is_not_its_rate_gives_no_rate():
    page = PAGE.replace("IGST % : 12.00 46.33", "IGST % : 12.00 50.00")
    fields = _fields()
    rates_from_rate_groups(fields, page)
    assert "gst_percent" not in fields["line_items"][2]
    assert fields["line_items"][3]["gst_percent"]["value"] == "28.00"


def test_a_repeated_copys_groups_are_ignored():
    groups = read_rate_groups(PAGE + PAGE)["groups"]
    assert len(groups) == 6
    assert match_rate_groups(_items(), groups) == [[0, 1], [2], [3]]


def test_the_checks_pass_with_the_charges_counted():
    fields = _fields()
    report = {"rate_groups": rates_from_rate_groups(fields, PAGE)}
    v = verify_invoice(fields, report)
    assert _check(v, "rate_groups")["status"] == "pass"
    rates = _check(v, "rates_give_tax")
    assert rates["status"] == "pass" and rates["message"] == "The lines' GST rates match the bill's tax."
    assert _check(v, "gst_rates")["status"] == "pass"


def test_a_reviewer_giving_a_line_another_rate_is_flagged():
    fields = _fields()
    report = {"rate_groups": rates_from_rate_groups(fields, PAGE)}
    fields["line_items"][3]["gst_percent"] = _leaf("18")
    check = _check(verify_invoice(fields, report), "rate_groups")
    assert check["status"] == "fail" and "line 4 shows 18%" in check["message"]
    assert "line_items[3].gst_percent" in check["fields"]


def test_a_group_whose_tax_disagrees_fails_its_check():
    page = PAGE.replace("IGST % : 12.00 46.33", "IGST % : 12.00 50.00")
    fields = _fields()
    report = {"rate_groups": rates_from_rate_groups(fields, page)}
    check = _check(verify_invoice(fields, report), "rate_groups")
    assert check["status"] == "fail" and "group 2" in check["message"]


def test_without_groups_the_check_is_skipped():
    assert _check(verify_invoice(_fields(), {}), "rate_groups")["status"] == "skipped"
