# -*- coding: utf-8 -*-
"""Generate products.xlsx from products.json (shop-team helper).

Usage:  python3 build_products_xlsx.py

The Excel sheet is the shop's product catalogue — the server reads it at
startup. Columns: Slug | নাম | Brand | ক্যাটাগরি | সাইজ | বিবরণ |
ছবির ফাইল | দাম | স্টক.  দাম/স্টক খালি রাখা যায় (তখন দোকানে
"মূল্য জানতে মেসেজ করুন" দেখায়) — কখনো দাম বানিয়ে বসাবেন না।
"""
import json, os
import openpyxl
from openpyxl.styles import Font, PatternFill

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_HEADERS = ["Slug", "নাম", "Brand", "ক্যাটাগরি", "সাইজ", "বিবরণ",
                "ছবির ফাইল", "দাম", "স্টক"]
WIDTHS = [42, 38, 20, 12, 10, 55, 42, 10, 10]


def price_number(p):
    """'৳650' -> 650 (number in the sheet), None -> blank."""
    import re
    v = p.get("price")
    if v is None:
        return None
    s = re.sub(r"[^\d]", "", str(v))
    return int(s) if s else None


def main():
    with open(os.path.join(HERE, "products.json"), encoding="utf-8") as f:
        items = json.load(f)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Products"
    hdr_fill = PatternFill("solid", fgColor="F8BBD0")
    hdr_font = Font(bold=True)
    for j, h in enumerate(XLSX_HEADERS, start=1):
        c = ws.cell(row=1, column=j, value=h)
        c.fill = hdr_fill
        c.font = hdr_font
    for i, p in enumerate(items, start=2):
        vals = [p.get("slug", ""), p.get("name", ""), p.get("brand", ""),
                p.get("category", ""), p.get("size", ""),
                p.get("description", ""), p.get("image", ""),
                price_number(p), p.get("stock")]
        for j, v in enumerate(vals, start=1):
            ws.cell(row=i, column=j, value=v)
    for j, w in enumerate(WIDTHS, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(j)].width = w
    out = os.path.join(HERE, "products.xlsx")
    wb.save(out)
    print(f"Wrote {out} — {len(items)} products")


if __name__ == "__main__":
    main()
