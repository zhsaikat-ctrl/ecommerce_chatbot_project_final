# -*- coding: utf-8 -*-
"""
E-commerce Chatbot — Storefront Version
---------------------------------------
- GET /            : promiislam-style storefront (product grid, cart, order)
- GET /product/<slug> : product detail + order form
- GET /invoices/<file> : invoice PDF download
- /chat (GET/POST) : browser UI + rule-based bot (unchanged)
- POST /add_order  : create order + invoice PDF + email (unchanged)
"""

import os, json, re, smtplib, requests
from datetime import datetime, date
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from flask import Flask, request, jsonify, render_template, render_template_string, send_from_directory, abort, redirect
from dotenv import load_dotenv
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

# ---------- Env ----------
load_dotenv()

# ---------- App ----------
app = Flask(__name__)

# ---------- Config ----------
EMAIL_USER  = os.getenv("EMAIL_USER", "")
EMAIL_PASS  = os.getenv("EMAIL_PASS", "")
TAX_RATE    = float(os.getenv("TAX_RATE", "0.07"))
LOW_STOCK   = int(os.getenv("LOW_STOCK_THRESHOLD", "3"))
SHOP_NAME   = os.getenv("SHOP_NAME", "ই-কমার্স শপ")
WHATSAPP_NUMBER = os.getenv("WHATSAPP_NUMBER", "")  # e.g. 8801XXXXXXXXX
MESSENGER_URL   = os.getenv("MESSENGER_URL", "")    # e.g. https://m.me/<page>

# ---------- Data ----------
ORDERS_FILE   = "orders.json"
PRODUCTS_FILE = "products.json"
HISTORY_FILE  = "chat_history.json"
INVOICES_DIR  = "invoices"
os.makedirs(INVOICES_DIR, exist_ok=True)

def load_json(path, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def parse_price_any(p):
    s = re.sub(r"[^\d]", "", str(p))
    return int(s) if s else 0

def price_fmt(x): return f"৳{int(x):,}"

def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    return s or "product"

def enrich_product(p):
    """Add computed display fields (never mutates the stored JSON)."""
    q = dict(p)
    # price/stock may be null (unknown) — never invent them. price_int 0 = no price.
    q["price_int"] = parse_price_any(q.get("price")) if q.get("price") is not None else 0
    old = q.get("old_price")
    # No invented discounts: badge shows ONLY when a real old_price is in products.json
    q["old_price_int"] = parse_price_any(old) if old else 0
    q["save"] = max(0, q["old_price_int"] - q["price_int"]) if old else 0
    q["has_price"] = q["price_int"] > 0
    q["in_stock"] = q.get("stock") is not None and q.get("stock") > 0
    q["slug"] = q.get("slug") or slugify(q.get("name", ""))
    q["image"] = q.get("image") or "accessory.svg"
    return q

def send_email(subject, body):
    if not (EMAIL_USER and EMAIL_PASS):
        return False
    try:
        msg = MIMEMultipart()
        msg["From"] = EMAIL_USER
        msg["To"]   = EMAIL_USER
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
            s.login(EMAIL_USER, EMAIL_PASS)
            s.send_message(msg)
        return True
    except:
        return False

def gen_invoice(order):
    path = os.path.join(INVOICES_DIR, f"{order['order_id']}.pdf")
    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(230, 800, "INVOICE")
    c.setFont("Helvetica", 12)
    y = 770
    for line in [
        f"Order ID: {order['order_id']}",
        f"User: {order['user']}",
        f"Phone: {order.get('phone','')}",
        f"Address: {order.get('address','')}",
        f"Product: {order['product']} (Qty: {order['qty']})",
        f"Total: {price_fmt(order['total'])}",
        f"Status: {order['status']}",
        f"Date: {order['time']}",
    ]:
        c.drawString(60, y, line)
        y -= 18
    c.save()
    return f"invoices/{order['order_id']}.pdf"

# ---------- Product catalogue: Excel sheet is the single source of truth ----------
# products.xlsx holds the catalogue (নাম, Brand, ক্যাটাগরি, সাইজ, বিবরণ,
# ছবির ফাইল, দাম, স্টক). The server reads it at startup; products.json is
# kept in sync automatically and is only a fallback if the sheet (or
# openpyxl) is missing — so the site grid and the chatbot can never disagree.
PRODUCTS_XLSX = "products.xlsx"

try:
    import openpyxl
    HAS_OPENPYXL = True
except Exception:
    openpyxl = None
    HAS_OPENPYXL = False

XLSX_HEADERS = ["Slug", "নাম", "Brand", "ক্যাটাগরি", "সাইজ", "বিবরণ",
                "ছবির ফাইল", "দাম", "স্টক"]
HEADER_KEYS = {
    "slug": "slug", "নাম": "name", "name": "name",
    "brand": "brand", "ব্র্যান্ড": "brand",
    "ক্যাটাগরি": "category", "category": "category",
    "সাইজ": "size", "size": "size",
    "বিবরণ": "description", "description": "description",
    "ছবির ফাইল": "image", "image": "image", "ছবি": "image",
    "দাম": "price", "price": "price",
    "স্টক": "stock", "stock": "stock",
}

def _cell_text(v):
    if v is None:
        return ""
    return str(v).strip() if isinstance(v, str) else v

def _price_from_cell(v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, (int, float)):
        return f"৳{int(v):,}"
    s = str(v).strip()
    return s or None

def _stock_from_cell(v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return int(float(v))
    except Exception:
        return None

def load_catalog_from_xlsx(path=PRODUCTS_XLSX):
    """Excel sheet -> product list. None if the sheet/openpyxl is missing."""
    if not HAS_OPENPYXL or not os.path.exists(path):
        return None
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []
        header = [str(_cell_text(c)) for c in rows[0]]
        items = []
        for r in rows[1:]:
            if all(v is None or (isinstance(v, str) and not v.strip()) for v in r):
                continue
            rec = {"slug": "", "name": "", "brand": "", "category": "অন্যান্য",
                   "size": "", "description": "", "image": "accessory.svg",
                   "price": None, "stock": None}
            for h, v in zip(header, r):
                key = HEADER_KEYS.get(str(h).strip().lower())
                if not key:
                    continue
                if key == "price":
                    rec["price"] = _price_from_cell(v)
                elif key == "stock":
                    rec["stock"] = _stock_from_cell(v)
                else:
                    rec[key] = _cell_text(v)
            if not rec["name"]:
                continue
            if not rec["slug"]:
                rec["slug"] = slugify(rec["name"])
            items.append(rec)
        return items
    except Exception:
        return None

def save_catalog_to_xlsx(items, path=PRODUCTS_XLSX):
    if not HAS_OPENPYXL:
        return False
    from openpyxl.styles import Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Products"
    hdr_fill = PatternFill("solid", fgColor="F8BBD0")
    hdr_font = Font(bold=True)
    for j, h in enumerate(XLSX_HEADERS, start=1):
        c = ws.cell(row=1, column=j, value=h)
        c.fill = hdr_fill
        c.font = hdr_font
    widths = [42, 38, 20, 12, 10, 55, 42, 10, 10]
    for j, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(j)].width = w
    for i, p in enumerate(items, start=2):
        vals = [p.get("slug", ""), p.get("name", ""), p.get("brand", ""),
                p.get("category", ""), p.get("size", ""),
                p.get("description", ""), p.get("image", ""),
                parse_price_any(p.get("price")) if p.get("price") is not None else None,
                p.get("stock")]
        for j, v in enumerate(vals, start=1):
            ws.cell(row=i, column=j, value=v)
    wb.save(path)
    return True

def save_catalog(items):
    """THE single save path — writes BOTH products.json and products.xlsx."""
    save_json(PRODUCTS_FILE, items)
    save_catalog_to_xlsx(items)

def load_catalog():
    """Load the catalogue: Excel sheet first, products.json fallback."""
    items = load_catalog_from_xlsx()
    if items is not None:
        # Sync the JSON mirror only when the sheet looks sane — a broken
        # sheet must never wipe the catalogue.
        if items and all(p.get("name") and p.get("slug") for p in items):
            save_json(PRODUCTS_FILE, items)
        return items
    return load_json(PRODUCTS_FILE, [])

# ---------- Load data ----------
products = load_catalog()
orders   = load_json(ORDERS_FILE, [])
history  = load_json(HISTORY_FILE, [])

def shop_links():
    wa = f"https://wa.me/{WHATSAPP_NUMBER}" if WHATSAPP_NUMBER else "https://wa.me/"
    mg = MESSENGER_URL if MESSENGER_URL else "https://m.me/"
    return wa, mg

# ---------- Storefront ----------
@app.route("/")
def home():
    wa, mg = shop_links()
    items = [enrich_product(p) for p in products]
    cats = list(dict.fromkeys(p.get("category") for p in items if p.get("category")))
    return render_template("store.html", shop_name=SHOP_NAME,
                           products=items, categories=cats,
                           products_json=json.dumps(items, ensure_ascii=False),
                           whatsapp_url=wa, messenger_url=mg)

@app.route("/product/<slug>")
def product_detail(slug):
    wa, mg = shop_links()
    found = next((enrich_product(p) for p in products
                  if (p.get("slug") or slugify(p.get("name", ""))) == slug), None)
    if not found:
        abort(404)
    items = [enrich_product(p) for p in products]
    return render_template("product.html", shop_name=SHOP_NAME,
                           product=found, products=items,
                           products_json=json.dumps(items, ensure_ascii=False),
                           whatsapp_url=wa, messenger_url=mg)

@app.route("/invoices/<path:filename>")
def invoice_file(filename):
    return send_from_directory(INVOICES_DIR, filename, as_attachment=False)

# ---------- Chatbot: product guide ----------
# Flow (Bengali-first, English also works):
#   "কি কি প্রোডাক্ট আছে?" -> lists the categories, asks which one
#   category named (button or typed, Bengali/English) -> that category's
#   products as cards WITH pictures
#   product name / brand typed -> that product's card with its photo
#   ORDER <id> -> order status lookup (unchanged)
#   anything else -> friendly prompt with the category buttons
# Prices: NEVER shown as a number — products have no price yet, so every
# card says "মূল্য জানতে মেসেজ করুন". The JSON also carries a "products"
# array so the UI can render image cards.
CATEGORY_ORDER = ["টোনার", "সিরাম", "ক্লিনজার", "ক্রিম", "সানস্ক্রিন", "চুলের যত্ন", "শ্যাম্পু"]
CATEGORY_ALIASES = {
    "টোনার": ["toner", "toners", "টোনার"],
    "সিরাম": ["serum", "serums", "সিরাম"],
    "ক্লিনজার": ["cleanser", "cleansers", "ক্লিনজার", "ক্লেনজার",
                 "face wash", "facewash", "ফেসওয়াশ", "ফেস ওয়াশ", "ফোম", "foam"],
    "ক্রিম": ["cream", "creams", "ক্রিম"],
    "সানস্ক্রিন": ["sunscreen", "sun screen", "সানস্ক্রিন", "সান স্ক্রিন",
                  "sunblock", "spf"],
    "চুলের যত্ন": ["hair", "haircare", "hair care", "চুল", "চুলের যত্ন",
                  "hair oil", "হেয়ার"],
    "শ্যাম্পু": ["shampoo", "শ্যাম্পু"],
}
ALL_TRIGGERS = ["সব প্রোডাক্ট", "সব দেখি", "সব দেখান", "সবগুলো",
                "show all", "all products", "all product"]
LIST_TRIGGERS_BN = ["কি আছে", "কী আছে", "কি কি", "কী কী", "লিস্ট",
                    "প্রোডাক্ট আছে", "পণ্য আছে", "ক্যাটাগরি",
                    "কি পাওয়া", "কি পাবো", "কী পাবো", "কি কি আছে"]
GREETING_WORDS = {"hello", "hi", "হ্যালো", "হাই", "সালাম", "আদাব"}

def ordered_categories():
    present = list(dict.fromkeys(p.get("category") for p in products if p.get("category")))
    ordered = [c for c in CATEGORY_ORDER if c in present]
    return ordered + [c for c in present if c not in ordered]

def match_category_exact(text):
    t = text.strip().lower()
    for cat in ordered_categories():
        if t == cat.lower() or t in [a.lower() for a in CATEGORY_ALIASES.get(cat, [])]:
            return cat
    return None

def match_category_contains(text):
    t = text.lower()
    for cat in ordered_categories():
        for a in [cat] + CATEGORY_ALIASES.get(cat, []):
            if a.lower() in t:
                return cat
    return None

def product_api(p):
    q = enrich_product(p)
    return {"name": q["name"], "brand": q.get("brand", ""),
            "category": q.get("category", ""), "size": q.get("size", ""),
            "description": q.get("description", ""),
            "image_url": "/static/img/" + q["image"], "slug": q["slug"],
            "url": "/product/" + q["slug"]}

def product_cards_html(items, intro):
    cards = []
    for p in items:
        q = enrich_product(p)
        size_txt = (" • " + q["size"]) if q.get("size") else ""
        cards.append(
            '<div class="bot-card">'
            f'<a href="/product/{q["slug"]}"><img src="/static/img/{q["image"]}" alt=""></a>'
            f'<div class="bot-card-brand">{q.get("brand", "")}</div>'
            f'<div class="bot-card-name"><a href="/product/{q["slug"]}">{q["name"]}</a></div>'
            f'<div class="bot-card-meta">{q.get("category", "")}{size_txt}</div>'
            f'<div class="bot-card-desc">{q.get("description", "")}</div>'
            '<div class="bot-card-price">💬 মূল্য জানতে মেসেজ করুন</div>'
            '</div>')
    return intro + '<div class="bot-cards">' + "".join(cards) + "</div>"

def categories_buttons_html():
    btns = "".join(
        f'<button type="button" class="bot-cat" onclick="sendMsg(\'{c}\')">{c}</button>'
        for c in ordered_categories())
    return f'<div class="bot-cats">{btns}</div>'

def categories_reply():
    cats = " • ".join(ordered_categories())
    return ("🛍️ <b>আমাদের ক্যাটাগরি:</b><br>" + cats +
            "<br><br>কোন ক্যাটাগরির পণ্য দেখতে চান? নিচের বোতামে চাপ দিন অথবা লিখে জানান।"
            + categories_buttons_html())

@app.route("/chat", methods=["GET", "POST"])
def chat():
    if request.method == "GET":
        wa, mg = shop_links()
        return render_template("chat.html", shop_name=SHOP_NAME,
                               categories=ordered_categories(),
                               whatsapp_url=wa, messenger_url=mg)
    # POST method (bot reply)
    data = request.get_json() or {}
    msg  = (data.get("message") or "").strip()
    user = (data.get("user") or "guest").strip()
    if not msg:
        return jsonify({"reply": "🙂 কিছু লিখুন", "products": []})
    low = msg.lower()
    reply, shown = "", []
    if "ORDER" in msg.upper():
        m = re.search(r"ORDER\d+", msg.upper())
        oid = m.group(0) if m else next(
            (t for t in msg.upper().split() if t.startswith("ORDER")), "")
        found = next((o for o in orders if o["order_id"].upper() == oid), None)
        reply = found["status"] if found else "❌ অর্ডার পাওয়া যায়নি।"
    elif any(t in low for t in ALL_TRIGGERS) or low in ("সব", "all"):
        shown = list(products)
        reply = product_cards_html(
            shown, f"<b>আমাদের সব প্রোডাক্ট ({len(shown)}টি):</b><br>"
                   "যেকোনো পণ্যের দাম জানতে মেসেজ করুন।")
    elif (any(t in low for t in LIST_TRIGGERS_BN)
          or re.search(r"\blist\b", low) or "category" in low
          or "আসসালামু আলাইকুম" in msg
          or any(w.strip("!।.,?") in GREETING_WORDS for w in low.split())):
        reply = categories_reply()
    else:
        found = next((p for p in products
                      if p["name"].strip().lower() == low
                      or p["name"].lower() in low), None)
        if found:
            shown = [found]
            reply = product_cards_html(shown, "<b>এই পণ্যটি পেয়েছি:</b>")
        else:
            cat = match_category_exact(low) or match_category_contains(low)
            if cat:
                shown = [p for p in products if p.get("category") == cat]
                reply = product_cards_html(
                    shown, f"<b>{cat} — {len(shown)}টি পণ্য:</b>"
                           "<br>পছন্দের পণ্যটিতে চাপ দিলে বিস্তারিত দেখতে পাবেন। দাম জানতে মেসেজ করুন।")
            else:
                brand_hits = [p for p in products
                              if p.get("brand") and p["brand"].lower() in low]
                if brand_hits:
                    shown = brand_hits
                    reply = product_cards_html(
                        shown, f"<b>{brand_hits[0]['brand']} — {len(shown)}টি পণ্য:</b>")
                else:
                    words = [w for w in re.split(r"[^\w\u0980-\u09FF]+", low) if len(w) >= 3]
                    hits = [p for p in products
                            if any(w in p["name"].lower() for w in words)]
                    if hits:
                        shown = hits
                        reply = product_cards_html(
                            shown, "<b>আপনার খোঁজের সাথে মিলেছে:</b>")
                    else:
                        reply = ("🤖 বুঝতে পারিনি — তবে সাহায্য করতে পারি! 😊<br>"
                                 "নিচের ক্যাটাগরি থেকে বেছে নিন, অথবা পণ্যের নাম লিখুন।"
                                 + categories_reply())
    history.append({"time": datetime.now().isoformat(), "user": user,
                    "msg": msg, "bot": reply[:800]})
    save_json(HISTORY_FILE, history[-400:])
    return jsonify({"reply": reply,
                    "products": [product_api(p) for p in shown]})

@app.route("/add_order", methods=["POST"])
def add_order():
    d = request.get_json() or {}
    name = (d.get("product_name") or "").strip()
    user = (d.get("user") or "guest").strip()
    phone = (d.get("phone") or "").strip()
    address = (d.get("address") or "").strip()
    prod = next((p for p in products if p["name"]==name), None)
    if not prod: return jsonify({"status":"fail","message":"Product not found"}), 404
    # No price or no stock info yet: this product is message-to-order only.
    if prod.get("price") is None or parse_price_any(prod.get("price")) <= 0:
        return jsonify({"status":"fail","message":"এই পণ্যের মূল্য এখনো বসানো হয়নি — মেসেজ করে অর্ডার করুন।"}), 400
    if prod.get("stock") is None or prod["stock"] <= 0: return jsonify({"status":"fail","message":"স্টক নেই"}), 400
    prod["stock"] -= 1
    save_catalog(products)
    unit = parse_price_any(prod["price"])
    total = round(unit*(1+TAX_RATE))
    oid=f"ORDER{1000+len(orders)+1}"
    now=datetime.now().isoformat()
    rec={"order_id":oid,"user":user,"phone":phone,"address":address,"product":name,"qty":1,"unit_price":unit,"total":total,"status":"✅ Confirmed","time":now}
    orders.append(rec); save_json(ORDERS_FILE,orders)
    pdf_rel=gen_invoice(rec)
    send_email(f"New Order {oid}",f"{user} ordered {name}.\nPhone: {phone}\nAddress: {address}")
    return jsonify({"status":"success","order_id":oid,"invoice":pdf_rel})

# ---------- Admin (simple, no login — Md asked for easy product adding) ----------
ADMIN_IMAGES = ["ordinary-glycolic-toner.jpg","boj-glow-serum.jpg","cosrx-salicylic-cleanser.jpg","essance-pearl-whitening-cream.jpg","melanox-glutathione-tone-up-cream.jpg","arencia-vitamin-c-booster-shot.jpg","boj-dynasty-cream.jpg","sun-bears-active-protect-milk.jpg","rice-water-bright-cleanser.jpg","aestura-atobarrier-365-cream.jpg","anua-heartleaf-77-toner.jpg","holika-holika-biotin-hair-oil.jpg","medicube-kojic-turmeric-cream.jpg","mise-en-scene-perfect-serum-shampoo.jpg","beplain-mung-bean-cleansing-foam.jpg","giveaway-cash-500.jpg","our-stock.jpg","cream-pink.svg","cream-blue.svg","cream-purple.svg","cream-orange.svg","cream-gold.svg","cream-green.svg","laptop.svg","mobile.svg","accessory.svg"]

@app.route("/admin")
def admin_page():
    wa, mg = shop_links()
    items = [enrich_product(p) for p in products]
    cats = list(dict.fromkeys(p.get("category") for p in items if p.get("category")))
    recent = list(reversed(orders[-20:]))
    return render_template("admin.html", shop_name=SHOP_NAME,
                           products=items,
                           products_json=json.dumps(items, ensure_ascii=False),
                           whatsapp_url=wa, messenger_url=mg,
                           categories=cats, images=ADMIN_IMAGES,
                           recent_orders=recent,
                           added=request.args.get("added"),
                           deleted=request.args.get("deleted"),
                           error=request.args.get("error"))

@app.route("/admin/add", methods=["POST"])
def admin_add():
    name = (request.form.get("name") or "").strip()
    brand = (request.form.get("brand") or "").strip()
    size = (request.form.get("size") or "").strip()
    price_s = (request.form.get("price") or "").strip()
    old_s = (request.form.get("old_price") or "").strip()
    stock_s = (request.form.get("stock") or "").strip()
    category = (request.form.get("category") or "").strip()
    description = (request.form.get("description") or "").strip()
    image = (request.form.get("image") or "cream-pink.svg").strip()
    # Price/stock are OPTIONAL — blank means "ask by message" (never invent).
    price = None
    if price_s:
        try:
            v = int(float(price_s))
            if v > 0:
                price = f"৳{v:,}"
        except Exception:
            pass
    stock = None
    if stock_s:
        try:
            v = int(float(stock_s))
            if v >= 0:
                stock = v
        except Exception:
            pass
    if not name:
        return redirect("/admin?error=badinput")
    # Same name = duplicate product (Bengali names all slugify to the
    # fallback "product", so the name check is the real duplicate guard).
    if any((p.get("name") or "").strip().lower() == name.lower() for p in products):
        return redirect("/admin?error=duplicate")
    slug = slugify(name)
    # Keep slugs unique even when several Bengali names share the fallback.
    base, n = slug, 2
    while any((p.get("slug") or slugify(p.get("name",""))) == slug for p in products):
        slug = f"{base}-{n}"
        n += 1
    rec = {"name": name, "slug": slug, "brand": brand, "size": size,
           "price": price, "stock": stock,
           "category": category or "অন্যান্য", "description": description, "image": image}
    if old_s and price:
        try:
            old = int(float(old_s))
            if old > parse_price_any(price):
                rec["old_price"] = f"৳{old:,}"
        except Exception:
            pass
    products.append(rec)
    save_catalog(products)
    return redirect(f"/admin?added={slug}")

@app.route("/admin/delete/<slug>", methods=["POST"])
def admin_delete(slug):
    global products
    before = len(products)
    products = [p for p in products if (p.get("slug") or slugify(p.get("name",""))) != slug]
    save_catalog(products)
    if len(products) < before:
        return redirect("/admin?deleted=1")
    return redirect("/admin?error=notfound")

# ---------- Runner ----------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"🚀 Server running on http://0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port, debug=False)
