# -*- coding: utf-8 -*-
"""ربات فاکتور: فرم و پنل Rich Message، ویجت در پیوی، فاکتور متحرک (MP4) و تایپی در اینلاین، دو بار مصرف."""
import os, re, json, time, html, zlib, sqlite3, secrets, logging, threading
from datetime import datetime
from zoneinfo import ZoneInfo
import requests
import jdatetime
import anim

TOKEN = os.environ["BOT_TOKEN"]
TEST = os.environ.get("TEST_SERVER") == "1"
BASE = f"https://api.telegram.org/bot{TOKEN}/" + ("test/" if TEST else "")
DB_PATH = os.environ.get("DB_PATH", "receipts.db")
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
ALLOWED = {int(x) for x in os.environ.get("ALLOWED_USERS", "").replace(" ", "").split(",") if x}
ALPH = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_USES = 2                                   # هر فاکتور فقط دو بار قابل ارسال است

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("receipt-bot")
S = requests.Session()
DBL = threading.RLock()


class ApiError(Exception):
    pass


def api(method, **p):
    r = S.post(BASE + method, json=p, timeout=65)
    try:
        j = r.json()
    except Exception:
        raise ApiError(f"{method}: HTTP {r.status_code}")
    if not j.get("ok"):
        raise ApiError(f"{method}: {j.get('description')}")
    return j["result"]


# ---------- دیتابیس (SQLite محلی یا Postgres با DATABASE_URL) ----------
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
PG = bool(DATABASE_URL)
DDL = [
    "CREATE TABLE IF NOT EXISTS sessions(uid BIGINT PRIMARY KEY, step TEXT, data TEXT)",
    "CREATE TABLE IF NOT EXISTS settings(uid BIGINT PRIMARY KEY, shop TEXT, disc INTEGER DEFAULT 0, lang TEXT)",
    "CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, owner BIGINT, data TEXT, used INTEGER DEFAULT 0,"
    " created BIGINT, used_at BIGINT, fid TEXT, ftype TEXT)",
    "CREATE TABLE IF NOT EXISTS assets(tok TEXT PRIMARY KEY, rid TEXT, kind TEXT, data BYTEA)",
]


def connect():
    if PG:
        import psycopg
        return psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=15, client_encoding="utf8")
    return sqlite3.connect(DB_PATH, check_same_thread=False)


db = connect()


def run(sql, *a, fetch=None):
    """اجرای SQL با اتصال مجدد خودکار (Postgres رایگان بعد از بی‌کاری اتصال را می‌بندد)."""
    global db
    if PG:
        sql = sql.replace("?", "%s")
    for attempt in (1, 2):
        try:
            with DBL:
                cur = db.execute(sql, a)
                if not PG:
                    db.commit()
                if fetch == "one":
                    return cur.fetchone()
                if fetch == "all":
                    return cur.fetchall()
                return cur.rowcount
        except Exception as e:
            if PG and attempt == 1 and e.__class__.__module__.startswith("psycopg"):
                log.warning("db reconnect: %s", e)
                try:
                    db.close()
                except Exception:
                    pass
                db = connect()
                continue
            raise


def q1(sql, *a):
    return run(sql, *a, fetch="one")


def qa(sql, *a):
    return run(sql, *a, fetch="all")


def ex(sql, *a):
    return run(sql, *a)


def init_db():
    for s in DDL:
        run(s)
    for t, col in (("receipts", "fid TEXT"), ("receipts", "ftype TEXT"), ("settings", "lang TEXT")):
        try:
            run(f"ALTER TABLE {t} ADD COLUMN " + ("IF NOT EXISTS " if PG else "") + col)
        except Exception:
            pass


init_db()


def sess_get(uid):
    r = q1("SELECT step,data FROM sessions WHERE uid=?", uid)
    return (r[0], json.loads(r[1])) if r else (None, {})


def sess_set(uid, step, data):
    ex("INSERT INTO sessions(uid,step,data) VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE SET step=excluded.step, data=excluded.data",
       uid, step, json.dumps(data, ensure_ascii=False))


def sess_del(uid):
    ex("DELETE FROM sessions WHERE uid=?", uid)


def get_settings(uid):
    """(نام فروشگاه یا None, تخفیف پیش‌فرض, زبان)"""
    r = q1("SELECT shop,disc,lang FROM settings WHERE uid=?", uid)
    return (r[0], r[1] or 0, r[2] or "fa") if r else (None, 0, "fa")


def get_lang(uid):
    return get_settings(uid)[2]


def set_setting(uid, field, value):
    assert field in ("shop", "disc", "lang")
    ex("INSERT INTO settings(uid) VALUES(?) ON CONFLICT(uid) DO NOTHING", uid)
    ex(f"UPDATE settings SET {field}=? WHERE uid=?", value, uid)


# ---------- ابزارها (فقط اعداد لاتین) ----------
EN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def fa(x):          # نام حفظ شده برای سازگاری؛ دیگر عدد فارسی نمی‌سازد
    return str(x)


def money(n):
    return f"{n:,}"


def parse_int(t):
    t = t.translate(EN).replace(",", "").replace("٬", "").replace(" ", "")
    return int(t) if t.isdigit() else None


def today_str(lang):
    d = datetime.now(ZoneInfo("Asia/Tehran")).date()
    if lang == "fa":
        return jdatetime.date.fromgregorian(date=d).strftime("%Y/%m/%d")
    return d.strftime("%Y-%m-%d")


def calc(d):
    sub = d["price"] * d["qty"]
    off = sub * d["discount"] // 100
    return {"sub": sub, "off": off, "total": sub - off}


# ---------- ویجت (نمایش در پیوی ربات) ----------
WS = {
    "fa": {"dir": "rtl", "proc": "در حال پردازش سفارش", "print": "در حال چاپ فاکتور", "done": "سفارش کامل شد",
           "total": "مبلغ نهایی", "cur": "تومان", "inv": "فاکتور", "thanks": "از خرید شما سپاسگزاریم", "bot": "ربات",
           "product": "محصول", "qty": "تعداد", "price": "قیمت واحد", "sub": "جمع", "disc": "تخفیف",
           "customer": "مشتری", "date": "تاریخ", "stock": "موجودی انبار"},
    "en": {"dir": "ltr", "proc": "Processing your order", "print": "Printing your invoice", "done": "Order complete",
           "total": "Total", "cur": "Toman", "inv": "INVOICE", "thanks": "Thank you for your purchase", "bot": "Bot",
           "product": "Product", "qty": "Quantity", "price": "Unit price", "sub": "Subtotal", "disc": "Discount",
           "customer": "Customer", "date": "Date", "stock": "Stock"},
}

TEMPLATE = r"""<style>
body{margin:0;padding:8px;font:14px system-ui,sans-serif}
.p{background:linear-gradient(#3a3831,#24221e);color:#eee;border-radius:18px;padding:12px;position:relative;z-index:2;box-shadow:0 6px 18px #0007}
.r{display:flex;justify-content:space-between;align-items:center}
.lg{display:flex;align-items:center;gap:7px;font-size:12px;font-weight:bold}
.lg i{width:22px;height:22px;border-radius:6px;background:#ecebe3;color:#1e1e1c;text-align:center;line-height:22px;font-style:normal}
button{background:#454238;color:#eee;border:0;border-radius:12px;padding:4px 11px;font-size:12px}
.c{background:#13120f;border:1px solid #2c2a24;border-radius:13px;padding:11px;margin-top:10px}
.c small{color:#9d998d;display:block;font-size:11px}
.c b{font-size:15px}
.s{margin-top:9px;padding-top:9px;border-top:1px solid #2b2923;font-size:12px;display:flex;align-items:center;gap:8px}
.sp{width:13px;height:13px;border:2px solid #555;border-top-color:#f0efe8;border-radius:50%;animation:k .8s linear infinite}
@keyframes k{to{transform:rotate(360deg)}}
.ok{color:#4caf50;font-weight:bold}
.sl{height:6px;background:#000;border-radius:3px;margin-top:9px}
#pp{width:84%;margin:0 auto;height:0;overflow:hidden;position:relative;transition:height 1.9s ease-out}
#in{position:absolute;bottom:0;left:0;right:0;background:#fbfaf6;color:#222;font:12px system-ui;padding:14px 14px 16px;text-align:center;filter:drop-shadow(0 4px 6px #0005)}
#in .x{display:flex;justify-content:space-between;padding:3px 0;gap:8px}
#in .x span:first-child{color:#7a7870}
#in hr{border:0;border-top:1px dashed #c8c5bb;margin:8px 0}
#in .t{background:#efede6;border-radius:8px;padding:8px;font-size:15px;font-weight:bold;margin:2px -4px}
#in .t span:first-child{color:#222;font-size:13px}
#bc{display:flex;justify-content:center;height:34px;margin-top:10px;direction:ltr}
#bc i{display:block;height:100%;border-left:1px solid #222}
</style>
<div class=p>
<div class=r><span class=lg><i>✦</i>@@SHOP@@</span><button onclick="TelegramWidget.openTelegramLink('https://t.me/@@BOT@@')">@@BOTL@@</button></div>
<div class=c><div class=r><div><b>@@PRODUCT@@</b><small>@@SHOP@@</small></div><div><small>@@TOTALL@@</small><b>@@TOTAL@@</b></div></div>
<div class=s id=st></div></div>
<div class=sl></div>
</div>
<div id=pp><div id=in>
<div style="font-size:16px;font-weight:bold">@@SHOP@@</div>
<div style="color:#8a877e;font-size:10px;margin:3px 0 0;letter-spacing:1px">@@INV@@</div>
<hr>@@ROWS@@<hr>
<div class="x t"><span>@@TOTALL@@</span><span>@@TOTAL@@</span></div>
<hr>@@META@@
<div id=bc></div><div style="color:#9a978d;font-size:10px;margin-top:8px">@@THANKS@@</div>
</div></div>
<script>
var W=TelegramWidget,$=function(s){return document.getElementById(s)},id='@@ID@@',b='';
for(var i=0;i<46;i++){var c=(id.charCodeAt(i%id.length)*(i+7))%5;b+='<i style="border-left-width:'+(c%3+1)+'px;margin-left:'+(c>2?2:1)+'px"></i>'}
$('bc').innerHTML=b;
var H=$('in').offsetHeight,seen=0;
try{seen=localStorage.getItem('s')}catch(e){}
function done(){$('st').innerHTML='<span class=ok>✔</span> @@DONE@@'}
if(seen){$('pp').style.transition='none';$('pp').style.height=H+'px';done()}
else{
$('st').innerHTML='<i class=sp></i> @@PROC@@';
setTimeout(function(){$('st').innerHTML='<i class=sp></i> @@PRINT@@';$('pp').style.height=H+'px'},1000);
setTimeout(function(){done();try{localStorage.setItem('s','1')}catch(e){}},3200)}
W.ready();
</script>"""


def build_widget(r, bot_username, lang="fa"):
    lang = lang if lang in WS else "fa"
    w = WS[lang]
    e = html.escape
    c = calc(r)
    cur = " " + w["cur"]
    row = lambda a, b: f"<div class=x><span>{a}</span><span>{b}</span></div>"
    rows = "".join(row(a, b) for a, b in [
        (w["product"], e(r["product"])), (w["qty"], r["qty"]), (w["price"], money(r["price"])),
        (w["sub"], money(c["sub"])), (f"{w['disc']} {r['discount']}%", "-" + money(c["off"]))])
    meta = "".join(row(a, b) for a, b in [
        (w["customer"], e(r["customer"])), (w["date"], e(str(r["date"]))), (w["stock"], r["stock"])])
    shop = e(r.get("shop") or "")
    out = TEMPLATE
    for k, v in {"@@BOT@@": bot_username, "@@BOTL@@": "🏠 " + w["bot"], "@@PRODUCT@@": e(r["product"]), "@@SHOP@@": shop,
                 "@@TOTALL@@": w["total"], "@@TOTAL@@": money(c["total"]) + cur, "@@INV@@": w["inv"],
                 "@@ROWS@@": rows, "@@META@@": meta, "@@THANKS@@": w["thanks"], "@@ID@@": r["id"],
                 "@@DONE@@": w["done"], "@@PROC@@": w["proc"], "@@PRINT@@": w["print"]}.items():
        out = out.replace(k, v)
    out = f'<div dir="{w["dir"]}">' + out + "</div>"
    z = len(zlib.compress(out.encode(), 9))
    if z > 4000 or len(out.encode()) > 32000:
        log.warning("widget too big: %s compressed", z)
    return out


def plain_text(r, lang="fa"):
    """فقط برای حالت اضطراری (اگر اینلاین رسانه رد شود)."""
    w = WS.get(lang, WS["fa"])
    c = calc(r)
    e = html.escape
    return (f"🧾 <b>{e(r.get('shop') or '')}</b>\n{e(r['product'])} × {r['qty']}\n"
            f"💰 <b>{w['total']}: {money(c['total'])} {w['cur']}</b>\n👤 {e(r['customer'])}  📅 {e(str(r['date']))}")


# ---------- متن‌ها (فارسی / انگلیسی) ----------
TX = {
    "fa": {
        "title": "🧾 رسید", "shop_default": "فروشگاه آنلاین", "cur": "تومان",
        "m_all": "🗃 همه فاکتورها", "m_ship": "📮 آماده ارسال", "m_sent": "🗄 ارسال‌شده", "m_total": "🏛 مجموع رسیدها",
        "b_create": "🖨️ ساخت فاکتور", "b_settings": "⚙ تنظیمات", "b_list": "🗃 فهرست فاکتورها",
        "b_lang": "🌏 زبان", "b_faq": "💡سوالات متداول",
        "step_title": "🧾 فاکتور جدید | {i}.7",
        "q_customer": "🪪 نام مشتری", "q_product": "💎 نام محصول یا خدمات؟", "q_price": "💵 قیمت به تومان فقط عدد",
        "q_qty": "🔢 تعداد سفارش؟", "q_discount": "🎁 درصد تخفیف",
        "q_date": "🗓 تاریخ فاکتور را وارد کن یا روی امروز بزن.", "q_stock": "🏢 موجودی انبار | تعداد باقی‌مانده؟",
        "l_customer": "🪪 مشتری", "l_product": "💎 محصول", "l_price": "💵 قیمت", "l_qty": "🔢 تعداد",
        "l_discount": "🎁 تخفیف", "l_date": "🗓 تاریخ", "l_stock": "🏢 موجودی انبار", "l_total": "💰 مبلغ نهایی",
        "cancel": "✖️لغو", "today": "📆 امروز", "edit": "♻️ویرایش", "save": "💾 ثبت و ساخت فاکتور", "back": "↩️ بازگشت",
        "default_disc": "⭐ تخفیف پیش‌فرض: {d}%",
        "preview": "📇 پیش‌نمایش فاکتور", "edit_title": "♻️ ویرایش فاکتور", "edit_q": "کدام بخش را می‌خواهید تغییر دهید؟",
        "edit_step": "♻️ ویرایش | {label}",
        "creating": "⏱️ در حال ساخت فاکتور", "wait": "لطفا چند لحظه صبر کنید...",
        "ready": "🖨 فاکتور آماده شد",
        "ready_tip": "🧾 روی ارسال فاکتور بزنید، گفتگوی موردنظر را انتخاب کنید و سپس فاکتور متحرک یا تایپی را لمس کنید.",
        "send": "📤 ارسال فاکتور", "view": "🖥 نمایش فاکتور",
        "list_title": "📊 فاکتور‌های شما", "f_sent": "📇 ارسال شده", "f_ready": "🖨 آماده", "f_all": "🗒 همه",
        "c_customer": "مشتری", "c_total": "مبلغ", "c_status": "وضعیت",
        "st_sent": "✅ ارسال‌شده", "st_ready": "❌ آماده ارسال", "l_status": "📌 وضعیت", "l_created": "🕒 زمان ساخت",
        "inv_title": "🧾 فاکتور", "delete": "🗑 حذف", "del_q": "این فاکتور حذف شود؟ این کار برگشت‌پذیر نیست.",
        "yes_del": "بله، حذف شود", "no": "خیر", "empty": "فاکتوری پیدا نشد.",
        "settings": "⚙ تنظیمات", "s_disc": "🎫 تنظیم تخفیف پیشفرض", "s_shop": "🎟 تنظیم نام فروشگاه",
        "l_shop": "🎟 نام فروشگاه", "l_dd": "🎫 تخفیف پیش‌فرض",
        "ask_shop": "نام جدید فروشگاه را بفرستید (حداکثر 30 حرف)", "ask_disc": "درصد تخفیف پیش‌فرض را بفرستید (0 تا 100)",
        "lang_title": "🌏 زبان",
        "faq_title": "💡سوالات متداول",
        "faq": [
            ("🖨 چطور رسید بسازم؟",
             ["دکمه ساخت فاکتور را بزنید، به 7 سؤال پاسخ دهید و سپس روی دکمه ارسال فاکتور کلیک کنید."]),
            ("💭 شناسه فاکتور چیست؟",
             ["پس از ساخت فاکتور و انتخاب ارسال فاکتور، به فهرست گفتگوهای اکانت خود هدایت می‌شوید.",
              "یک گفت‌وگوی خصوصی، گروه یا کانال را انتخاب کنید. نام کاربری ربات و شناسه فاکتور شما به‌صورت خودکار وارد می‌شوند.",
              "پس از یک ثانیه، دو گزینه نمایش داده می‌شود:",
              "1. فاکتور متحرک: ارسال فاکتور در قالب GIF انیمیشنی.",
              "2. فاکتور متنی: ارسال فاکتور در قالب جدولی منظم و حرفه‌ای، مشابه اکسل.",
              "توجه: هر شناسه فاکتور فقط دو بار قابل استفاده برای ارسال است."]),
            ("*⃣ آیا شناسه‌های فاکتور منقضی می‌شوند؟",
             ["بله، هر شناسه فاکتور فقط دو بار قابل استفاده و ارسال است و پس از آن منقضی می‌شود.",
              "توجه داشته باشید که همچنان می‌توانید فاکتورهای جدید بسازید."]),
        ],
        "i_anim": "🖥️ ارسال فاکتور متحرک", "i_text": "🧾 ارسال فاکتور تایپی", "i_desc": "💰 مبلغ نهایی: {t} تومان",
        "h_empty": "📋 فاکتور را از ربات انتخاب و ارسال کنید", "h_bad": "❌ فاکتور نامعتبر است",
        "h_exp": "⚠️ این فاکتور منقضی شده است",
        "bad": "❗️ مقدار نامعتبر است، دوباره بفرستید.",
        "t_hdr": ["محصول", "تعداد", "قیمت واحد", "تخفیف", "مبلغ نهایی"], "t_meta": ["مشتری", "تاریخ", "موجودی انبار"],
    },
    "en": {
        "title": "🧾 Receipt", "shop_default": "Online Shop", "cur": "Toman",
        "m_all": "🗃 All Invoices", "m_ship": "📮 To Ship", "m_sent": "🗄 Shipped", "m_total": "🏛 Total Receipts",
        "b_create": "🖨️ Create Invoice", "b_settings": "⚙ Settings", "b_list": "🗃 Invoice List",
        "b_lang": "🌏 Language", "b_faq": "💡FAQ",
        "step_title": "🧾 Invoice New | {i}.7",
        "q_customer": "🪪 Customer Name", "q_product": "💎 Product or Service Name?",
        "q_price": "💵 Price in Tomans numbers only", "q_qty": "🔢 Order Quantity?", "q_discount": "🎁 Discount Percentage",
        "q_date": "🗓 Enter the invoice date or tap Today.", "q_stock": "🏢 Stock | Remaining Quantity?",
        "l_customer": "🪪 Customer", "l_product": "💎 Product", "l_price": "💵 Price", "l_qty": "🔢 Quantity",
        "l_discount": "🎁 Discount", "l_date": "🗓 Date", "l_stock": "🏢 Stock", "l_total": "💰 Total",
        "cancel": "✖️Cancel", "today": "📆 Today", "edit": "♻️Edit", "save": "💾 Save & Create Invoice", "back": "↩️ Back",
        "default_disc": "⭐ Default discount: {d}%",
        "preview": "📇 Invoice Preview", "edit_title": "♻️ Edit Invoice", "edit_q": "Which part do you want to change?",
        "edit_step": "♻️ Edit | {label}",
        "creating": "⏱️ Creating Invoice", "wait": "Please wait a moment...",
        "ready": "🖨 Invoice Ready",
        "ready_tip": "🧾 Tap Send Invoice, choose a chat, then tap the animated or the text invoice.",
        "send": "📤 Send Invoice", "view": "🖥 View Invoice",
        "list_title": "📊 Your Invoices", "f_sent": "📇 Shipped", "f_ready": "🖨 Ready", "f_all": "🗒All",
        "c_customer": "Customer", "c_total": "Total", "c_status": "Status",
        "st_sent": "✅ Shipped", "st_ready": "❌ To Ship", "l_status": "📌 Status", "l_created": "🕒 Created",
        "inv_title": "🧾 Invoice", "delete": "🗑 Delete", "del_q": "Delete this invoice? This cannot be undone.",
        "yes_del": "Yes, delete", "no": "No", "empty": "No invoices found.",
        "settings": "⚙ Settings", "s_disc": "🎫 Set Default Discount", "s_shop": "🎟 Set Shop Name",
        "l_shop": "🎟 Shop Name", "l_dd": "🎫 Default Discount",
        "ask_shop": "Send the new shop name (max 30 characters)", "ask_disc": "Send the default discount percentage (0 to 100)",
        "lang_title": "🌏 Language",
        "faq_title": "💡FAQ",
        "faq": [
            ("🖨 How to Create a Receipt?",
             ["Tap Create Invoice, answer 7 questions, then tap Send Invoice."]),
            ("💭What Is an Invoice ID?",
             ["After creating an invoice and tapping Send Invoice, you'll be redirected to your account's chat list.",
              "Select a private chat, group, or channel. The bot's username and your invoice ID will be entered automatically.",
              "After one second, two options will appear:",
              "1. Animated Invoice – Sends your invoice as an animated GIF.",
              "2. Text Invoice – Sends your invoice as a clean, professional, Excel-style table.",
              "Important: Each invoice ID can be used to send an invoice only twice."]),
            ("*⃣ Do Invoice IDs Expire?",
             ["Yes. Each invoice ID can only be used twice and expires after the second use.",
              "You can still create new invoices whenever needed."]),
        ],
        "i_anim": "🖥️ Send Animated Invoice", "i_text": "🧾 Send Text Invoice", "i_desc": "💰 Total: {t} Toman",
        "h_empty": "📋 Choose and send an invoice from the bot", "h_bad": "❌ Invalid invoice",
        "h_exp": "⚠️ This invoice has expired",
        "bad": "❗️ Invalid value, please try again.",
        "t_hdr": ["Product", "Quantity", "Unit price", "Discount", "Total"], "t_meta": ["Customer", "Date", "Stock"],
    },
}
HOME = "📠 Home"
KEYS = ["customer", "product", "price", "qty", "discount", "date", "stock"]
ME = {}


def tr(lang, key, **kw):
    s = TX.get(lang, TX["fa"])[key]
    return s.format(**kw) if kw else s


# ---------- Rich Message: بلوک‌ها ----------
def B(t):
    return {"type": "bold", "text": t}


def H(t, size=2):
    return {"type": "heading", "text": t, "size": size}


def P(*t):
    return {"type": "paragraph", "text": list(t) if len(t) > 1 else t[0]}


def TABLE(rows, head=None, rtl=True):
    al = "right" if rtl else "left"
    cells = []
    if head:
        cells.append([{"text": h, "is_header": True, "align": al, "valign": "middle"} for h in head])
    for r in rows:
        cells.append([{"text": str(x), "align": al, "valign": "middle"} for x in r])
    return {"type": "table", "cells": cells, "is_bordered": True, "is_striped": True}


def BTN(text, cb, style=None):
    d = {"text": text, "callback_data": cb}
    if style:
        d["style"] = style
    return d


def ROW(*btns):
    return {"type": "buttons", "buttons": list(btns), "align": "center"}


def DETAILS(summary, *blocks):
    return {"type": "details", "summary": summary, "blocks": list(blocks)}


def rt_text(t):
    if isinstance(t, str):
        return t
    if isinstance(t, list):
        return "".join(rt_text(x) for x in t)
    return rt_text(t.get("text", ""))


def classic(blocks):
    """نسخهٔ پشتیبان (متن + دکمه‌های معمولی) اگر Rich Message پذیرفته نشد."""
    e = html.escape
    lines, kb_rows = [], []
    for b in blocks:
        t = b["type"]
        if t == "heading":
            lines.append("<b>" + e(rt_text(b["text"])) + "</b>")
        elif t in ("paragraph", "footer"):
            lines.append(e(rt_text(b["text"])))
        elif t == "divider":
            lines.append("──────────")
        elif t == "table":
            for row in b["cells"]:
                lines.append("  ".join(e(rt_text(c.get("text", ""))) for c in row))
        elif t == "details":
            lines.append("<b>" + e(rt_text(b["summary"])) + "</b>")
            for x in b["blocks"]:
                lines.append(e(rt_text(x.get("text", ""))))
        elif t == "buttons":
            kb_rows.append([{"text": x["text"], "callback_data": x["callback_data"]} for x in b["buttons"]])
    return "\n".join(lines), kb_rows


def show(uid, blocks, mid=None, markup=None, rtl=True):
    """ارسال یا ویرایش پیام Rich؛ در صورت خطا نسخهٔ معمولی. markup: کیبورد اینلاین (یا کیبورد پایین چت فقط هنگام ارسال)."""
    rm = {"blocks": blocks, "is_rtl": rtl, "skip_entity_detection": True}
    is_reply_kb = bool(markup and "keyboard" in markup)
    try:
        if mid:
            p = {"chat_id": uid, "message_id": mid, "rich_message": rm}
            if markup and not is_reply_kb:
                p["reply_markup"] = markup
            api("editMessageText", **p)
            return mid
        p = {"chat_id": uid, "rich_message": rm}
        if markup:
            p["reply_markup"] = markup
        return api("sendRichMessage", **p)["message_id"]
    except ApiError as e:
        if "not modified" in str(e):
            return mid
        log.warning("rich failed, classic fallback: %s", e)
    text, rows = classic(blocks)
    if markup and not is_reply_kb:
        rows = rows + markup.get("inline_keyboard", [])
    kbd = {"inline_keyboard": rows}
    if mid:
        try:
            api("editMessageText", chat_id=uid, message_id=mid, text=text, parse_mode="HTML", reply_markup=kbd)
            return mid
        except ApiError as e:
            if "not modified" in str(e):
                return mid
    if is_reply_kb:
        kbd = markup
    return api("sendMessage", chat_id=uid, text=text, parse_mode="HTML", reply_markup=kbd)["message_id"]


def del_msg(uid, mid):
    try:
        api("deleteMessage", chat_id=uid, message_id=mid)
    except Exception:
        pass


def is_rtl(L):
    return L == "fa"


# ---------- پنل‌ها ----------
def main_panel(uid):
    L = get_lang(uid)
    rows = qa("SELECT used,data FROM receipts WHERE owner=?", uid)
    n = len(rows)
    sent = sum(1 for u, _ in rows if u >= 1)
    total = sum(calc(json.loads(d))["total"] for _, d in rows)
    shop = get_settings(uid)[0] or tr(L, "shop_default")
    return [H(tr(L, "title")), H("🖨 " + shop, 4),
            TABLE([[tr(L, "m_all"), n], [tr(L, "m_ship"), n - sent], [tr(L, "m_sent"), sent],
                   [tr(L, "m_total"), f"{money(total)} {tr(L, 'cur')}"]], rtl=is_rtl(L)),
            ROW(BTN(tr(L, "b_create"), "new", "primary")),
            ROW(BTN(tr(L, "b_settings"), "set")),
            ROW(BTN(tr(L, "b_list"), "list:all:0")),
            ROW(BTN(tr(L, "b_lang"), "lang"), BTN(tr(L, "b_faq"), "faq"))]


def fmt(L, step, v):
    if step == "price":
        return f"{money(v)} {tr(L, 'cur')}"
    if step == "discount":
        return f"{v}%"
    return str(v)


def step_panel(uid, step, data, edit=False):
    L = get_lang(uid)
    i = KEYS.index(step) + 1
    title = tr(L, "edit_step", label=tr(L, "l_" + step)) if edit else tr(L, "step_title", i=i)
    blocks = [H(title, 3)]
    filled = [[tr(L, "l_" + k), fmt(L, k, data[k])] for k in KEYS if k in data and (edit or KEYS.index(k) < i - 1)]
    if filled:
        blocks.append(TABLE(filled, rtl=is_rtl(L)))
    blocks.append(P(B(tr(L, "q_" + step))))
    if step == "discount":
        dflt = get_settings(uid)[1]
        if dflt:
            blocks.append(ROW(BTN(tr(L, "default_disc", d=dflt), f"q:discount:{dflt}", "primary")))
        for grp in ([10, 15, 20], [30, 40, 50], [60, 70, 80], [0, 5]):
            blocks.append(ROW(*[BTN(f"{v}%", f"q:discount:{v}") for v in grp]))
    if step == "date":
        blocks.append(ROW(BTN(tr(L, "today"), "q:date:today", "primary")))
    blocks.append(ROW(BTN(tr(L, "cancel"), "pv" if edit else "cancel", "danger")))
    return blocks


def confirm_panel(uid, data):
    L = get_lang(uid)
    c = calc(data)
    rows = [[tr(L, "l_" + k), fmt(L, k, data[k])] for k in KEYS] + [[tr(L, "l_total"), f"{money(c['total'])} {tr(L, 'cur')}"]]
    return [H(tr(L, "preview"), 3), TABLE(rows, rtl=is_rtl(L)),
            ROW(BTN(tr(L, "save"), "ok", "success")),
            ROW(BTN(tr(L, "edit"), "ed")),
            ROW(BTN(tr(L, "cancel"), "cancel", "danger"))]


def edit_panel(uid):
    L = get_lang(uid)
    blocks = [H(tr(L, "edit_title"), 3), P(tr(L, "edit_q"))]
    btns = [BTN(tr(L, "l_" + k), "e:" + k) for k in KEYS]
    for k in range(0, len(btns), 2):
        blocks.append(ROW(*btns[k:k + 2]))
    blocks.append(ROW(BTN(tr(L, "back"), "pv")))
    return blocks


def summary_rows(L, r):
    c = calc(r)
    return [[tr(L, "l_" + k), fmt(L, k, r[k])] for k in KEYS] + [[tr(L, "l_total"), f"{money(c['total'])} {tr(L, 'cur')}"]]


def ready_panel(uid, r):
    L = get_lang(uid)
    rid = r["id"]
    blocks = [H(tr(L, "ready")), TABLE(summary_rows(L, r), rtl=is_rtl(L)), P(tr(L, "ready_tip"))]
    markup = {"inline_keyboard": [
        [{"text": tr(L, "send"), "switch_inline_query": rid, "style": "primary"}],
        [{"text": tr(L, "view"), "callback_data": f"w:{rid}"}],
        [{"text": tr(L, "back"), "callback_data": "menu"}]]}
    return blocks, markup


FILTERS = {"sent": "f_sent", "ready": "f_ready", "all": "f_all"}
PAGE = 5


def list_panel(uid, flt, page):
    L = get_lang(uid)
    cond = {"all": "", "ready": " AND used=0", "sent": " AND used>=1"}.get(flt, "")
    total = q1("SELECT COUNT(*) FROM receipts WHERE owner=?" + cond, uid)[0]
    pages = max(1, (total + PAGE - 1) // PAGE)
    page = min(max(page, 0), pages - 1)
    rows = qa("SELECT id,used,data FROM receipts WHERE owner=?" + cond + " ORDER BY created DESC LIMIT ? OFFSET ?",
              uid, PAGE, page * PAGE)
    blocks = [H(tr(L, "list_title"), 2)]
    if not rows:
        blocks.append(P(tr(L, "empty")))
    else:
        data = [(i, u, json.loads(d)) for i, u, d in rows]
        blocks.append(TABLE([[r["customer"], f"{money(calc(r)['total'])} {tr(L, 'cur')}",
                              "✅" if u >= 1 else "❌"] for _, u, r in data],
                            head=[tr(L, "c_customer"), tr(L, "c_total"), tr(L, "c_status")], rtl=is_rtl(L)))
        btns = [BTN(f"🖥 {r['customer'][:14]} · {money(calc(r)['total'])}", "i:" + i) for i, _, r in data]
        for k in range(0, len(btns), 2):
            blocks.append(ROW(*btns[k:k + 2]))
    blocks.append(ROW(*[BTN(tr(L, v) + (" •" if k == flt else ""), f"list:{k}:0") for k, v in FILTERS.items()]))
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(BTN("◀️", f"list:{flt}:{page - 1}"))
        nav.append(BTN(f"{page + 1}/{pages}", "noop"))
        if page < pages - 1:
            nav.append(BTN("▶️", f"list:{flt}:{page + 1}"))
        blocks.append(ROW(*nav))
    blocks.append(ROW(BTN(tr(L, "back"), "menu")))
    return blocks


def detail_panel(uid, rid):
    L = get_lang(uid)
    row = q1("SELECT used,data,created FROM receipts WHERE id=? AND owner=?", rid, uid)
    if not row:
        return [H(tr(L, "empty")), ROW(BTN(tr(L, "back"), "list:all:0"))], None
    used, d, created = row
    r = json.loads(d)
    when = jdatetime.datetime.fromtimestamp(created).strftime("%Y/%m/%d %H:%M") if L == "fa" else \
        datetime.fromtimestamp(created, ZoneInfo("Asia/Tehran")).strftime("%Y-%m-%d %H:%M")
    rows = [[tr(L, "l_status"), tr(L, "st_sent") if used >= 1 else tr(L, "st_ready")]] + summary_rows(L, r) + \
           [[tr(L, "l_created"), when]]
    kb = []
    if used < MAX_USES:
        kb.append([{"text": tr(L, "send"), "switch_inline_query": rid, "style": "primary"}])
    kb += [[{"text": tr(L, "view"), "callback_data": f"w:{rid}"}],
           [{"text": tr(L, "delete"), "callback_data": f"del:{rid}", "style": "danger"}],
           [{"text": tr(L, "back"), "callback_data": "list:all:0"}]]
    return [H(tr(L, "inv_title")), TABLE(rows, rtl=is_rtl(L))], {"inline_keyboard": kb}


def settings_panel(uid):
    L = get_lang(uid)
    shop, disc, _ = get_settings(uid)
    return [H(tr(L, "settings")),
            TABLE([[tr(L, "l_shop"), shop or tr(L, "shop_default")], [tr(L, "l_dd"), f"{disc}%"]], rtl=is_rtl(L)),
            ROW(BTN(tr(L, "s_disc"), "set:disc")),
            ROW(BTN(tr(L, "s_shop"), "set:shop")),
            ROW(BTN(tr(L, "back"), "menu"))]


def lang_panel(uid):
    L = get_lang(uid)
    return [H(tr(L, "lang_title")),
            ROW(BTN(("✅ " if L == "fa" else "") + "🇮🇷 فارسی", "lang:fa"), BTN(("✅ " if L == "en" else "") + "🇬🇧 English", "lang:en")),
            ROW(BTN(tr(L, "back"), "menu"))]


def faq_panel(uid):
    L = get_lang(uid)
    blocks = [H(tr(L, "faq_title"))]
    for q, ans in tr(L, "faq"):
        blocks.append(DETAILS(q, *[P(a) for a in ans]))
    blocks.append(ROW(BTN(tr(L, "back"), "menu")))
    return blocks


# ---------- فرم ----------
def validate(step, t, L="fa"):
    t = t.strip()
    if step == "customer":
        return t if 1 <= len(t) <= 30 else None
    if step == "product":
        return t if 1 <= len(t) <= 40 else None
    if step == "price":
        n = parse_int(t)
        return n if n and n <= 10**12 else None
    if step == "qty":
        n = parse_int(t)
        return n if n and n <= 100000 else None
    if step == "discount":
        n = parse_int(t.replace("%", "").replace("٪", ""))
        return n if n is not None and 0 <= n <= 100 else None
    if step == "date":
        if t == "today":
            return today_str(L)
        m = re.fullmatch(r"(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})", t.translate(EN))
        if not m:
            return None
        y, mo, d = map(int, m.groups())
        try:
            if y < 1700:
                jdatetime.date(y, mo, d)
                return f"{y:04d}/{mo:02d}/{d:02d}"
            datetime(y, mo, d)
            return f"{y:04d}-{mo:02d}-{d:02d}"
        except ValueError:
            return None
    if step == "stock":
        n = parse_int(t)
        return n if n is not None and n <= 10**9 else None
    return None


def start_form(uid, mid=None):
    L = get_lang(uid)
    data = {}
    data["_mid"] = show(uid, step_panel(uid, KEYS[0], data), mid, rtl=is_rtl(L))
    sess_set(uid, KEYS[0], data)


def go_confirm(uid, data):
    L = get_lang(uid)
    data.pop("_edit", None)
    data["_mid"] = show(uid, confirm_panel(uid, data), data.get("_mid"), rtl=is_rtl(L))
    sess_set(uid, "confirm", data)


def advance(uid, step, data, value):
    L = get_lang(uid)
    data[step] = value
    if data.get("_edit"):
        return go_confirm(uid, data)
    i = KEYS.index(step)
    if i + 1 < len(KEYS):
        nxt = KEYS[i + 1]
        data["_mid"] = show(uid, step_panel(uid, nxt, data), data.get("_mid"), rtl=is_rtl(L))
        sess_set(uid, nxt, data)
    else:
        go_confirm(uid, data)


# ---------- ساخت فاکتور و انیمیشن ----------
def new_id():
    while True:
        i = "".join(secrets.choice(ALPH) for _ in range(8))
        if not q1("SELECT 1 FROM receipts WHERE id=?", i):
            return i


def allowed(uid):
    return not ALLOWED or uid in ALLOWED


def asset_urls(rid):
    out = {}
    if not PUBLIC_URL:
        return out
    for tok, kind in qa("SELECT tok,kind FROM assets WHERE rid=?", rid):
        out[kind] = tok
    return out


def media_url(kind, tok):
    return f"{PUBLIC_URL}/{'t' if kind == 'jpg' else 'a'}/{tok}.{kind}"


RENDER_SEM = threading.Semaphore(1)     # هر بار فقط یک رندر (صرفه‌جویی در RAM سرور رایگان)


def view_invoice(uid, r):
    L = r.get("lang", "fa")
    try:
        api("sendWidget", chat_id=uid, html=build_widget(r, ME["username"], L))
        return
    except ApiError as e:
        log.warning("sendWidget failed: %s", e)
    t = asset_urls(r["id"])
    kind = "mp4" if "mp4" in t else ("gif" if "gif" in t else None)
    try:
        if kind:
            api("sendAnimation", chat_id=uid, animation=media_url(kind, t[kind]))
            return
    except ApiError as e:
        log.warning("sendAnimation url failed: %s", e)
    api("sendMessage", chat_id=uid, parse_mode="HTML", text=plain_text(r, L))


def render_job(uid, r, mid):
    t0 = time.time()
    L = r.get("lang", "fa")
    try:
        with RENDER_SEM:
            path, kind, _, thumb = anim.render(r, calc(r), fa, money, lang=L)
        try:
            with open(path, "rb") as f:
                blob = f.read()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        ex("DELETE FROM assets WHERE rid=?", r["id"])
        ex("INSERT INTO assets(tok,rid,kind,data) VALUES(?,?,?,?)", secrets.token_urlsafe(12), r["id"], kind, blob)
        ex("INSERT INTO assets(tok,rid,kind,data) VALUES(?,?,?,?)", secrets.token_urlsafe(12), r["id"], "jpg", thumb)
    except Exception:
        log.exception("render failed")
    log.info("animation done in %.1fs", time.time() - t0)
    try:
        view_invoice(uid, r)
    except Exception:
        log.exception("view failed")
    try:
        del_msg(uid, mid)
        blocks, markup = ready_panel(uid, r)
        show(uid, blocks, None, markup, rtl=is_rtl(L))
    except Exception:
        log.exception("final panel failed")


def finish(uid, data):
    shop, _, L = get_settings(uid)
    r = {k: data[k] for k in KEYS}
    r["shop"] = shop or tr(L, "shop_default")
    r["lang"] = L
    r["id"] = new_id()
    ex("INSERT INTO receipts(id,owner,data,created) VALUES(?,?,?,?)", r["id"], uid,
       json.dumps(r, ensure_ascii=False), int(time.time()))
    mid = data.get("_mid")
    sess_del(uid)
    mid = show(uid, [H(tr(L, "creating")), P(tr(L, "wait"))], mid, rtl=is_rtl(L))
    threading.Thread(target=render_job, args=(uid, r, mid), daemon=True).start()


# ---------- پیام‌ها و دکمه‌ها ----------
def home_markup():
    return {"keyboard": [[{"text": HOME}]], "resize_keyboard": True, "is_persistent": True}


def on_message(m):
    uid = m["from"]["id"]
    if m["chat"]["type"] != "private":
        return
    if not allowed(uid):
        return api("sendMessage", chat_id=uid, text="⛔️")
    L = get_lang(uid)
    t = (m.get("text") or "").strip()
    if t.startswith("/start") and "new" in t.split():
        del_msg(uid, m["message_id"])
        return start_form(uid)
    if t.startswith("/start"):
        sess_del(uid)
        return show(uid, main_panel(uid), None, home_markup(), rtl=is_rtl(L))
    if t == HOME or t == "/menu":
        del_msg(uid, m["message_id"])
        sess_del(uid)
        return show(uid, main_panel(uid), None, rtl=is_rtl(L))
    step, data = sess_get(uid)
    if step in ("set_shop", "set_disc"):
        if step == "set_shop":
            ok = 1 <= len(t) <= 30
            if ok:
                set_setting(uid, "shop", t)
        else:
            n = parse_int(t.replace("%", "").replace("٪", ""))
            ok = n is not None and 0 <= n <= 100
            if ok:
                set_setting(uid, "disc", n)
        if not ok:
            return api("sendMessage", chat_id=uid, text=tr(L, "bad"))
        del_msg(uid, m["message_id"])
        sess_del(uid)
        return show(uid, settings_panel(uid), data.get("_mid"), rtl=is_rtl(L))
    if not step or step == "confirm":
        del_msg(uid, m["message_id"])
        return show(uid, main_panel(uid), None, rtl=is_rtl(L))
    v = validate(step, t, L)
    if v is None:
        return api("sendMessage", chat_id=uid, text=tr(L, "bad"))
    del_msg(uid, m["message_id"])
    advance(uid, step, data, v)


def on_callback(c):
    uid = c["from"]["id"]
    d = c.get("data", "")
    mid = (c.get("message") or {}).get("message_id")
    try:
        api("answerCallbackQuery", callback_query_id=c["id"])
    except ApiError:
        pass
    if not allowed(uid) or d == "noop":
        return
    L = get_lang(uid)
    rtl = is_rtl(L)
    if d == "menu" or d == "cancel":
        sess_del(uid)
        return show(uid, main_panel(uid), mid, rtl=rtl)
    if d == "new":
        return start_form(uid, mid)
    if d == "faq":
        return show(uid, faq_panel(uid), mid, rtl=rtl)
    if d == "set":
        sess_del(uid)
        return show(uid, settings_panel(uid), mid, rtl=rtl)
    if d in ("set:shop", "set:disc"):
        sess_set(uid, "set_" + d[4:], {"_mid": mid})
        return show(uid, [H(tr(L, "settings")), P(tr(L, "ask_shop" if d == "set:shop" else "ask_disc")),
                          ROW(BTN(tr(L, "cancel"), "set", "danger"))], mid, rtl=rtl)
    if d == "lang":
        return show(uid, lang_panel(uid), mid, rtl=rtl)
    if d.startswith("lang:") and d[5:] in ("fa", "en"):
        set_setting(uid, "lang", d[5:])
        return show(uid, main_panel(uid), mid, rtl=is_rtl(d[5:]))
    if d.startswith("list:"):
        _, flt, page = d.split(":")
        return show(uid, list_panel(uid, flt, int(page)), mid, rtl=rtl)
    if d.startswith("i:"):
        blocks, markup = detail_panel(uid, d[2:])
        return show(uid, blocks, mid, markup, rtl=rtl)
    if d.startswith("w:"):
        row = q1("SELECT data FROM receipts WHERE id=? AND owner=?", d[2:], uid)
        if row:
            view_invoice(uid, json.loads(row[0]))
        return
    if d.startswith("del:"):
        rid = d[4:]
        return show(uid, [H(tr(L, "delete")), P(tr(L, "del_q")),
                          ROW(BTN(tr(L, "yes_del"), f"delc:{rid}", "danger"), BTN(tr(L, "no"), f"i:{rid}"))], mid, rtl=rtl)
    if d.startswith("delc:"):
        ex("DELETE FROM assets WHERE rid IN (SELECT id FROM receipts WHERE id=? AND owner=?)", d[5:], uid)
        ex("DELETE FROM receipts WHERE id=? AND owner=?", d[5:], uid)
        return show(uid, list_panel(uid, "all", 0), mid, rtl=rtl)
    step, data = sess_get(uid)
    if d == "pv" and data:
        return go_confirm(uid, data)
    if d == "ed" and step == "confirm":
        data["_mid"] = show(uid, edit_panel(uid), data.get("_mid"), rtl=rtl)
        return sess_set(uid, "confirm", data)
    if d.startswith("e:") and d[2:] in KEYS and data:
        f = d[2:]
        data["_edit"] = True
        data["_mid"] = show(uid, step_panel(uid, f, data, edit=True), data.get("_mid"), rtl=rtl)
        return sess_set(uid, f, data)
    if d == "ok" and step == "confirm":
        return finish(uid, data)
    if d.startswith("q:") and step in KEYS:
        _, k, val = d.split(":", 2)
        if k == step:
            v = validate(step, val, L)
            if v is not None:
                advance(uid, step, data, v)


# ---------- اینلاین ----------
def typed_html(r, L):
    e = html.escape
    c = calc(r)
    h, mt = tr(L, "t_hdr"), tr(L, "t_meta")
    cur = tr(L, "cur")
    th = "".join(f"<th>{x}</th>" for x in h)
    td = "".join(f"<td>{e(str(x))}</td>" for x in
                 [r["product"], r["qty"], money(r["price"]), f"{r['discount']}%", f"{money(c['total'])} {cur}"])
    meta = "".join(f"<tr><th>{a}</th><td>{e(str(b))}</td></tr>" for a, b in
                   zip(mt, [r["customer"], r["date"], r["stock"]]))
    return (f"<h2>🧾 {e(r.get('shop') or '')}</h2><table bordered striped><tr>{th}</tr><tr>{td}</tr></table>"
            f"<table bordered><tr><th>{mt[0]}</th><td>{e(r['customer'])}</td></tr>"
            f"<tr><th>{mt[1]}</th><td>{e(str(r['date']))}</td></tr><tr><th>{mt[2]}</th><td>{r['stock']}</td></tr></table>"
            f"<p><b>{tr(L, 'l_total')}: {money(c['total'])} {cur}</b></p>")


def inline_attempts(r):
    L = r.get("lang", "fa")
    rid = r["id"]
    desc = tr(L, "i_desc", t=money(calc(r)["total"]))
    urls = asset_urls(rid)
    anim_res = None
    th = urls.get("jpg")
    if th and "mp4" in urls:
        anim_res = {"type": "mpeg4_gif", "id": rid + "g", "mpeg4_url": media_url("mp4", urls["mp4"]),
                    "thumbnail_url": media_url("jpg", th), "mpeg4_width": anim.W, "mpeg4_height": anim.H,
                    "mpeg4_duration": int(anim.T3), "title": tr(L, "i_anim")}
    elif th and "gif" in urls:
        anim_res = {"type": "gif", "id": rid + "g", "gif_url": media_url("gif", urls["gif"]),
                    "thumbnail_url": media_url("jpg", th), "gif_width": anim.W, "gif_height": anim.H,
                    "gif_duration": int(anim.T3), "title": tr(L, "i_anim")}
    typed = {"type": "article", "id": rid + "r", "title": tr(L, "i_text"), "description": desc,
             "input_message_content": {"rich_message": {"html": typed_html(r, L), "is_rtl": is_rtl(L)}}}
    text = {"type": "article", "id": rid + "t", "title": tr(L, "i_text"), "description": desc,
            "input_message_content": {"message_text": plain_text(r, L), "parse_mode": "HTML"}}
    tries = [[x for x in (anim_res, typed) if x], [x for x in (anim_res, text) if x], [typed], [text]]
    out = []
    for t in tries:
        if t not in out:
            out.append(t)
    return out


def on_inline(q):
    iid, uid = q["id"], q["from"]["id"]
    L = get_lang(uid)
    code = re.sub(r"[^A-Za-z0-9]", "", q.get("query", "")).upper()

    def hint(msg):
        api("answerInlineQuery", inline_query_id=iid, results=[], cache_time=0, is_personal=True,
            button={"text": msg, "start_parameter": "new"})

    if not code:
        return hint(tr(L, "h_empty"))
    row = q1("SELECT owner,data,used FROM receipts WHERE id=?", code)
    if not row or row[0] != uid:
        return hint(tr(L, "h_bad"))
    if row[2] >= MAX_USES:
        return hint(tr(L, "h_exp"))
    r = json.loads(row[1])
    last = None
    for results in inline_attempts(r):
        try:
            return api("answerInlineQuery", inline_query_id=iid, results=results, cache_time=0, is_personal=True)
        except ApiError as e:
            last = e
            log.warning("inline attempt failed (%s): %s", [x["id"][-1] for x in results], e)
    raise last


def on_chosen(ch):
    rid = ch["result_id"][:8]
    n = ex("UPDATE receipts SET used=used+1, used_at=? WHERE id=? AND owner=? AND used<?",
           int(time.time()), rid, ch["from"]["id"], MAX_USES)
    log.info("invoice used (updated=%s)", n)


# ---------- سرور وب (سلامت + فایل‌های انیمیشن) ----------
def health_server():
    """Render وب‌سرویس رایگان باید روی PORT گوش بدهد؛ همین سرور فایل‌های انیمیشن را هم برای تلگرام ارائه می‌دهد."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    ctypes = {"mp4": "video/mp4", "gif": "image/gif", "jpg": "image/jpeg"}

    class Hd(BaseHTTPRequestHandler):
        def do_GET(self):
            m = re.fullmatch(r"/[at]/([A-Za-z0-9_\-]+)\.(mp4|gif|jpg)", self.path)
            body, ctype, code = b"ok", "text/plain", 200
            if m:
                row = q1("SELECT data,kind FROM assets WHERE tok=?", m.group(1))
                if row and row[1] == m.group(2):
                    body, ctype = bytes(row[0]), ctypes[row[1]]
                else:
                    body, code = b"not found", 404
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

        do_HEAD = do_GET

        def log_message(self, *a):
            pass

    HTTPServer(("0.0.0.0", int(os.environ["PORT"])), Hd).serve_forever()


def keep_alive():
    """هر ۱۰ دقیقه به آدرس عمومی خودش درخواست می‌زند تا Render سرویس را نخواباند."""
    url = os.environ["RENDER_EXTERNAL_URL"]
    while True:
        time.sleep(600)
        try:
            requests.get(url, timeout=30)
        except Exception as e:
            log.warning("keepalive: %s", e)


def main():
    if os.environ.get("PORT"):
        threading.Thread(target=health_server, daemon=True).start()
    if os.environ.get("RENDER_EXTERNAL_URL"):
        threading.Thread(target=keep_alive, daemon=True).start()
    me = api("getMe")
    ME["username"] = me["username"]
    try:
        api("deleteWebhook")
        api("setMyCommands", commands=[{"command": "start", "description": "Home"}])
    except ApiError:
        pass
    log.info("started @%s test_server=%s public=%s", me["username"], TEST, bool(PUBLIC_URL))
    offset = 0
    allowed_updates = ["message", "callback_query", "inline_query", "chosen_inline_result"]
    while True:
        try:
            ups = api("getUpdates", offset=offset, timeout=50, allowed_updates=allowed_updates)
        except Exception as e:
            log.warning("poll error: %s", e)
            time.sleep(3)
            continue
        for u in ups:
            offset = u["update_id"] + 1
            try:
                if "message" in u:
                    on_message(u["message"])
                elif "callback_query" in u:
                    on_callback(u["callback_query"])
                elif "inline_query" in u:
                    on_inline(u["inline_query"])
                elif "chosen_inline_result" in u:
                    on_chosen(u["chosen_inline_result"])
            except Exception:
                log.exception("handler error")


if __name__ == "__main__":
    main()
