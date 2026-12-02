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
    q["price_int"] = parse_price_any(q.get("price", 0))
    old = q.get("old_price")
    # No invented discounts: badge shows ONLY when a real old_price is in products.json
    q["old_price_int"] = parse_price_any(old) if old else 0
    q["save"] = max(0, q["old_price_int"] - q["price_int"]) if old else 0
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

# ---------- Load data ----------
products = load_json(PRODUCTS_FILE, [])
orders   = load_json(ORDERS_FILE, [])
history  = load_json(HISTORY_FILE, [])

if not products:
    products = [
        {"category":"ফেয়ারনেস","description":"ত্বক উজ্জ্বল করে • 50ml","name":"ফেয়ারনেস ক্রিম","price":"৳650","stock":20,"slug":"fairness-cream","image":"cream-pink.svg"},
        {"category":"ময়েশ্চারাইজিং","description":"শুষ্ক ত্বকের জন্য • 50ml","name":"ময়েশ্চারাইজিং ক্রিম","price":"৳550","stock":15,"slug":"moisturizing-cream","image":"cream-blue.svg"},
        {"category":"নাইট কেয়ার","description":"রাতে ব্যবহারের জন্য • 50ml","name":"নাইট ক্রিম","price":"৳850","stock":12,"slug":"night-cream","image":"cream-purple.svg"},
        {"category":"সান কেয়ার","description":"SPF 50 • 60ml","name":"সানস্ক্রিন ক্রিম SPF 50","price":"৳750","stock":18,"slug":"sunscreen-cream-spf50","image":"cream-orange.svg"},
        {"category":"অ্যান্টি-এজিং","description":"বলিরেখা কমায় • 50ml","name":"অ্যান্টি-এজিং ক্রিম","price":"৳1150","stock":10,"slug":"anti-aging-cream","image":"cream-gold.svg"},
        {"category":"হারবাল","description":"প্রাকৃতিক উপাদান • 50ml","name":"হারবাল হোয়াইটেনিং ক্রিম","price":"৳950","stock":14,"slug":"herbal-whitening-cream","image":"cream-green.svg"}
    ]
    save_json(PRODUCTS_FILE, products)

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

# ✅ FIXED: এখন /chat এ গেলে ব্রাউজারে UI খুলবে
@app.route("/chat", methods=["GET", "POST"])
def chat():
    if request.method == "GET":
        # Simple HTML UI
        return """
        <html><head><title>Chatbot</title></head>
        <body style='font-family:sans-serif;background:linear-gradient(135deg,#fce4ec 0%,#f8bbd0 100%);min-height:100vh;margin:0;padding:20px'>
        <a href='/' style='display:inline-block;background:#d81b60;color:#fff;text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:700;margin-bottom:12px'>&larr; দোকানে ফিরুন</a>
        <h2>🤖 E-commerce Chatbot</h2>
        <form id='f' onsubmit='sendMsg();return false;'>
        <input id='msg' placeholder='Write a message...' style='padding:8px;width:300px'>
        <button>Send</button></form>
        <div id='chat' style='margin-top:20px'></div>
        <script>
        async function sendMsg(){
          let m=document.getElementById('msg').value;
          document.getElementById('msg').value='';
          let d=await fetch('/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:m,user:'guest'})});
          let j=await d.json();
          let c=document.getElementById('chat');
          c.innerHTML+="<p><b>You:</b> "+m+"<br><b>Bot:</b> "+j.reply+"</p>";
        }
        </script>
        </body></html>
        """
    # POST method (AI reply)
    data = request.get_json() or {}
    msg  = (data.get("message") or "").strip()
    user = (data.get("user") or "guest").strip()
    if not msg:
        return jsonify({"reply":"🙂 কিছু লিখুন"})
    up = msg.upper()
    reply = ""
    if "ORDER" in up:
        oid = next((t for t in up.split() if t.startswith("ORDER")), "")
        found = next((o for o in orders if o["order_id"].upper()==oid), None)
        reply = found["status"] if found else "❌ অর্ডার পাওয়া যায়নি।"
    elif "লিস্ট" in msg or "list" in msg.lower():
        items="".join([f"<li>{p['category']} — <b>{p['name']}</b> ({p['price']})</li>" for p in products])
        reply=f"<b>প্রোডাক্ট লিস্ট:</b><ul>{items}</ul>"
    else:
        found = next((p for p in products if p["name"].lower() in msg.lower()), None)
        if found:
            reply = f"{found['name']} - {found['price']} (স্টক: {found['stock']})"
        else:
            reply = "🤖 আমি সাহায্য করতে প্রস্তুত! প্রোডাক্টের নাম বলুন।"
    history.append({"time": datetime.now().isoformat(), "user": user, "msg": msg, "bot": reply})
    save_json(HISTORY_FILE, history[-400:])
    return jsonify({"reply": reply})

@app.route("/add_order", methods=["POST"])
def add_order():
    d = request.get_json() or {}
    name = (d.get("product_name") or "").strip()
    user = (d.get("user") or "guest").strip()
    phone = (d.get("phone") or "").strip()
    address = (d.get("address") or "").strip()
    prod = next((p for p in products if p["name"]==name), None)
    if not prod: return jsonify({"status":"fail","message":"Product not found"}), 404
    if prod["stock"] <= 0: return jsonify({"status":"fail","message":"স্টক নেই"}), 400
    prod["stock"] -= 1
    save_json(PRODUCTS_FILE, products)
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
ADMIN_IMAGES = ["cream-pink.svg","cream-blue.svg","cream-purple.svg","cream-orange.svg","cream-gold.svg","cream-green.svg","laptop.svg","mobile.svg","accessory.svg"]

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
    price_s = (request.form.get("price") or "").strip()
    old_s = (request.form.get("old_price") or "").strip()
    stock_s = (request.form.get("stock") or "").strip()
    category = (request.form.get("category") or "").strip()
    description = (request.form.get("description") or "").strip()
    image = (request.form.get("image") or "cream-pink.svg").strip()
    try:
        price = int(float(price_s))
    except Exception:
        price = 0
    try:
        stock = int(float(stock_s))
    except Exception:
        stock = -1
    if not name or price <= 0 or stock < 0:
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
    rec = {"name": name, "slug": slug, "price": f"৳{price:,}", "stock": stock,
           "category": category or "অন্যান্য", "description": description, "image": image}
    if old_s:
        try:
            old = int(float(old_s))
            if old > price:
                rec["old_price"] = f"৳{old:,}"
        except Exception:
            pass
    products.append(rec)
    save_json(PRODUCTS_FILE, products)
    return redirect(f"/admin?added={slug}")

@app.route("/admin/delete/<slug>", methods=["POST"])
def admin_delete(slug):
    global products
    before = len(products)
    products = [p for p in products if (p.get("slug") or slugify(p.get("name",""))) != slug]
    save_json(PRODUCTS_FILE, products)
    if len(products) < before:
        return redirect("/admin?deleted=1")
    return redirect("/admin?error=notfound")

# ---------- Runner ----------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"🚀 Server running on http://0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port, debug=False)
