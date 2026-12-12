# -*- coding: utf-8 -*-
"""ربات رسید: فرم و پنل با Rich Message، رسید انیمیشنی (MP4/GIF) در اینلاین، ویجت (test server)، شناسهٔ یک‌بارمصرف."""
import os, re, json, time, html, zlib, sqlite3, secrets, logging, threading
from datetime import datetime
from zoneinfo import ZoneInfo
import requests
import jdatetime
import anim

TOKEN = os.environ["BOT_TOKEN"]
TEST = os.environ.get("TEST_SERVER") == "1"          # ویجت اینلاین فعلاً فقط روی test server کار می‌کند
SEND_WIDGET = os.environ.get("SEND_WIDGET") == "1"   # ارسال ویجت در پیوی (روی نسخهٔ اصلی هم کار می‌کند)
BASE = f"https://api.telegram.org/bot{TOKEN}/" + ("test/" if TEST else "")
DB_PATH = os.environ.get("DB_PATH", "receipts.db")
SHOP = os.environ.get("SHOP_NAME", "فروشگاه من")[:30]
ALLOWED = {int(x) for x in os.environ.get("ALLOWED_USERS", "").replace(" ", "").split(",") if x}
ALPH = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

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
    "CREATE TABLE IF NOT EXISTS settings(uid BIGINT PRIMARY KEY, shop TEXT, disc INTEGER DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, owner BIGINT, data TEXT, used INTEGER DEFAULT 0,"
    " created BIGINT, used_at BIGINT, fid TEXT, ftype TEXT)",
]


def connect():
    if PG:
        import psycopg
        return psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=15, client_encoding="utf8")
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    return c


db = connect()


def init_db():
    for s in DDL:
        run(s)
    if not PG:
        for col in ("fid TEXT", "ftype TEXT"):
            try:
                run("ALTER TABLE receipts ADD COLUMN " + col)
            except sqlite3.OperationalError:
                pass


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
    r = q1("SELECT shop,disc FROM settings WHERE uid=?", uid)
    return (r[0] or SHOP, r[1] or 0) if r else (SHOP, 0)


def set_setting(uid, field, value):
    ex("INSERT INTO settings(uid) VALUES(?) ON CONFLICT(uid) DO NOTHING", uid)
    ex(f"UPDATE settings SET {field}=? WHERE uid=?", value, uid)


# ---------- ابزارهای فارسی ----------
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
EN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def fa(x):
    return str(x).translate(FA)


def money(n):
    return fa(f"{n:,}".replace(",", "٬"))


def parse_int(t):
    t = t.translate(EN).replace(",", "").replace("٬", "").replace(" ", "")
    return int(t) if t.isdigit() else None


def today_jalali():
    d = datetime.now(ZoneInfo("Asia/Tehran")).date()
    return jdatetime.date.fromgregorian(date=d).strftime("%Y/%m/%d")


def calc(d):
    sub = d["price"] * d["qty"]
    off = sub * d["discount"] // 100
    return {"sub": sub, "off": off, "total": sub - off}


# ---------- ویجت ----------
TEMPLATE = r"""<style>
body{margin:0;padding:8px;direction:rtl;font:14px system-ui,sans-serif}
.p{background:#26241f;color:#eee;border-radius:14px;padding:10px;position:relative;z-index:2}
.r{display:flex;justify-content:space-between;align-items:center}
.lg{width:22px;height:22px;border-radius:5px;background:#555;text-align:center;line-height:22px;font-size:13px}
button{background:#3a372f;color:#eee;border:0;border-radius:12px;padding:3px 10px;font-size:12px}
.c{background:#14130f;border-radius:10px;padding:10px;margin-top:8px}
.c small{color:#9a968c;display:block}
.s{margin-top:8px;font-size:12px;display:flex;align-items:center;gap:7px}
.sp{width:12px;height:12px;border:2px solid #666;border-top-color:#eee;border-radius:50%;animation:k .8s linear infinite}
@keyframes k{to{transform:rotate(360deg)}}
.ok{color:#4caf50}
.sl{height:5px;background:#000;border-radius:3px;margin-top:8px}
#pp{width:84%;margin:0 auto;height:0;overflow:hidden;position:relative;transition:height 1.8s ease-out}
#in{position:absolute;bottom:0;left:0;right:0;background:#fafafa;color:#222;font:12px monospace;padding:12px 12px 14px;text-align:center}
#in .x{display:flex;justify-content:space-between;padding:2px 0;gap:8px}
#in .x span:first-child{color:#777}
#in hr{border:0;border-top:1px dashed #bbb;margin:7px 0}
#in .t{font:bold 15px system-ui;padding:4px 0}
#in .t span:first-child{color:#222}
#bc{display:flex;justify-content:center;height:34px;margin-top:8px;direction:ltr}
#bc i{display:block;height:100%;border-left:1px solid #222}
</style>
<div class=p>
<div class=r><span class=lg>✦</span><button onclick="TelegramWidget.openTelegramLink('https://t.me/@@BOT@@')">🏠 ربات</button></div>
<div class=c><div class=r><div><b>@@PRODUCT@@</b><small>@@SHOP@@</small></div><div><small>مبلغ نهایی</small><b>@@TOTAL@@</b></div></div>
<div class=s id=st></div></div>
<div class=sl></div>
</div>
<div id=pp><div id=in>
<div style="font-size:16px;font-weight:bold">@@SHOP@@</div>
<hr>@@ROWS@@<hr>
<div class="x t"><span>مبلغ نهایی</span><span>@@TOTAL@@ ت</span></div>
<hr>@@META@@
<div id=bc></div><div style="color:#777;font-size:10px;margin-top:3px;letter-spacing:2px">@@ID@@</div>
</div></div>
<script>
var W=TelegramWidget,$=function(s){return document.getElementById(s)},id='@@ID@@',b='';
for(var i=0;i<46;i++){var c=(id.charCodeAt(i%id.length)*(i+7))%5;b+='<i style="border-left-width:'+(c%3+1)+'px;margin-left:'+(c>2?2:1)+'px"></i>'}
$('bc').innerHTML=b;
var H=$('in').offsetHeight,seen=0;
try{seen=localStorage.getItem('s')}catch(e){}
function done(){$('st').innerHTML='<span class=ok>✔</span> سفارش کامل شد'}
if(seen){$('pp').style.transition='none';$('pp').style.height=H+'px';done()}
else{
$('st').innerHTML='<i class=sp></i> در حال پردازش سفارش';
setTimeout(function(){$('st').innerHTML='<i class=sp></i> در حال چاپ رسید';$('pp').style.height=H+'px'},1200);
setTimeout(function(){done();try{localStorage.setItem('s','1')}catch(e){}},3300)}
W.ready();
</script>"""


def build_widget(r, bot_username):
    e = html.escape
    c = calc(r)
    rows = "".join(f"<div class=x><span>{a}</span><span>{b}</span></div>" for a, b in [
        ("کالا", e(r["product"])), ("تعداد", fa(r["qty"])),
        ("قیمت واحد", money(r["price"])), ("جمع", money(c["sub"])),
        ("تخفیف " + fa(r["discount"]) + "٪", "−" + money(c["off"]))])
    meta = "".join(f"<div class=x><span>{a}</span><span>{b}</span></div>" for a, b in [
        ("مشتری", e(r["customer"])), ("تاریخ", fa(r["date"])),
        ("موجودی انبار", fa(r["stock"])), ("شناسه", r["id"])])
    out = (TEMPLATE.replace("@@BOT@@", bot_username).replace("@@PRODUCT@@", e(r["product"]))
           .replace("@@SHOP@@", e(r.get("shop", SHOP))).replace("@@TOTAL@@", money(c["total"]) + " ت")
           .replace("@@ROWS@@", rows).replace("@@META@@", meta).replace("@@ID@@", r["id"]))
    z = len(zlib.compress(out.encode(), 9))
    if z > 4000 or len(out.encode()) > 32000:
        log.warning("widget too big: %s compressed", z)
    return out


def caption(r):
    return f"🧾 رسید {r['id']} | {r['customer']} | {money(calc(r)['total'])} تومان"


def receipt_text(r):
    c = calc(r)
    e = html.escape
    shop = e(r.get("shop", SHOP))
    return (f"🧾 <b>رسید {shop}</b>\n━━━━━━━━━━\n📦 {e(r['product'])} × {fa(r['qty'])}\n"
            f"💰 قیمت واحد: {money(r['price'])}\n🏷 تخفیف: {fa(r['discount'])}٪ (−{money(c['off'])})\n"
            f"💵 <b>مبلغ نهایی: {money(c['total'])} تومان</b>\n━━━━━━━━━━\n"
            f"👤 {e(r['customer'])}\n📅 {fa(r['date'])}\n🏬 موجودی انبار: {fa(r['stock'])}\n🔖 شناسه: <code>{r['id']}</code>")


# ---------- Rich Message: بلوک‌ها و پنل ----------
def B(t):
    return {"type": "bold", "text": t}


def CODE(t):
    return {"type": "code", "text": t}


def H(t, size=2):
    return {"type": "heading", "text": t, "size": size}


def P(*t):
    return {"type": "paragraph", "text": list(t) if len(t) > 1 else t[0]}


def FOOT(t):
    return {"type": "footer", "text": t}


DIV = {"type": "divider"}


def TABLE(rows, head=None):
    cells = []
    if head:
        cells.append([{"text": h, "is_header": True, "align": "right", "valign": "middle"} for h in head])
    for r in rows:
        cells.append([{"text": str(x), "align": "right", "valign": "middle"} for x in r])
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
            lines.append("▸ " + e(rt_text(b["summary"])))
            for x in b["blocks"]:
                lines.append(e(rt_text(x.get("text", ""))))
        elif t == "buttons":
            kb_rows.append([{"text": x["text"], "callback_data": x["callback_data"]} for x in b["buttons"]])
    return "\n".join(lines), {"inline_keyboard": kb_rows}


def show(uid, blocks, mid=None):
    """نمایش پنل: ارسال یا ویرایش پیام Rich؛ در صورت خطا نسخهٔ معمولی. شناسهٔ پیام را برمی‌گرداند."""
    rm = {"blocks": blocks, "is_rtl": True, "skip_entity_detection": True}
    try:
        if mid:
            api("editMessageText", chat_id=uid, message_id=mid, rich_message=rm)
            return mid
        return api("sendRichMessage", chat_id=uid, rich_message=rm)["message_id"]
    except ApiError as e:
        if "not modified" in str(e):
            return mid
        log.warning("rich failed, classic fallback: %s", e)
    text, kbd = classic(blocks)
    if mid:
        try:
            api("editMessageText", chat_id=uid, message_id=mid, text=text, parse_mode="HTML", reply_markup=kbd)
            return mid
        except ApiError as e:
            if "not modified" in str(e):
                return mid
    return api("sendMessage", chat_id=uid, text=text, parse_mode="HTML", reply_markup=kbd)["message_id"]


def del_msg(uid, mid):
    try:
        api("deleteMessage", chat_id=uid, message_id=mid)
    except Exception:
        pass


# ---------- پنل‌ها ----------
def main_panel(uid):
    rows = qa("SELECT used,data FROM receipts WHERE owner=?", uid)
    n = len(rows)
    used = sum(u for u, _ in rows)
    total = sum(calc(json.loads(d))["total"] for _, d in rows)
    shop, _ = get_settings(uid)
    return [H("🧾 پنل مدیریت رسید"), P("فروشگاه: ", B(shop)),
            TABLE([["کل رسیدها", fa(n)], ["آمادهٔ ارسال", fa(n - used)], ["ارسال‌شده", fa(used)],
                   ["جمع مبلغ رسیدها", money(total) + " تومان"]]),
            DIV,
            ROW(BTN("🧾 ساخت رسید جدید", "new", "primary")),
            ROW(BTN("📋 رسیدهای من", "list:all:0"), BTN("⚙️ تنظیمات", "set")),
            ROW(BTN("❓ راهنما", "help"))]


LABELS = {"customer": "مشتری", "product": "محصول", "price": "قیمت واحد", "qty": "تعداد",
          "discount": "تخفیف", "date": "تاریخ", "stock": "موجودی انبار"}
QUESTIONS = {
    "customer": "👤 نام مشتری را بفرستید",
    "product": "📦 نام محصول یا خدمات؟",
    "price": "💰 قیمت واحد را به تومان و با عدد بفرستید",
    "qty": "🔢 تعداد خریداری‌شده؟",
    "discount": "🏷 درصد تخفیف؟ (۰ تا ۱۰۰) یکی از دکمه‌ها یا عدد دلخواه",
    "date": "📅 تاریخ رسید؟ مثل ۱۴۰۵/۰۹/۲۱ یا دکمهٔ «امروز»",
    "stock": "🏬 موجودی انبار (تعداد باقی‌مانده)؟",
}
KEYS = list(QUESTIONS)


def fmt(step, v):
    if step == "price":
        return money(v) + " تومان"
    if step == "discount":
        return fa(v) + "٪"
    if step in ("qty", "stock", "date"):
        return fa(v)
    return str(v)


def step_panel(uid, step, data):
    i = KEYS.index(step)
    bar = "▰" * (i + 1) + "▱" * (len(KEYS) - i - 1)
    blocks = [H(f"🧾 رسید جدید — مرحلهٔ {fa(i + 1)} از {fa(len(KEYS))}", 3), P(bar)]
    done = [[LABELS[k], fmt(k, data[k])] for k in KEYS if k in data]
    if done:
        blocks.append(TABLE(done))
    blocks.append(P(B(QUESTIONS[step])))
    if step == "discount":
        _, dflt = get_settings(uid)
        vals = []
        for v in [dflt, 0, 5, 10, 15, 20, 30]:
            if v not in vals:
                vals.append(v)
        vals = vals[:6]
        for k in range(0, len(vals), 3):
            blocks.append(ROW(*[BTN(fa(v) + "٪", f"q:discount:{v}") for v in vals[k:k + 3]]))
    if step == "date":
        blocks.append(ROW(BTN("📅 امروز", "q:date:today", "primary")))
    blocks.append(ROW(BTN("❌ لغو", "cancel", "danger")))
    return blocks


def confirm_panel(data):
    c = calc(data)
    return [H("🧾 پیش‌نمایش رسید", 3),
            TABLE([[LABELS[k], fmt(k, data[k])] for k in KEYS] + [["مبلغ نهایی", money(c["total"]) + " تومان"]]),
            ROW(BTN("✅ ثبت و ساخت رسید", "ok", "success")),
            ROW(BTN("🔄 از اول", "new"), BTN("❌ لغو", "cancel", "danger"))]


def result_panel(r, has_anim):
    rid = r["id"]
    first = [BTN("📤 ارسال رسید", f"send:{rid}", "primary")]
    if has_anim:
        first.append(BTN("🎬 انیمیشن", f"anim:{rid}"))
    return [H("✅ رسید ساخته شد"), P("شناسه (با یک لمس کپی می‌شود): ", CODE(rid)),
            TABLE([["مشتری", r["customer"]], ["مبلغ نهایی", money(calc(r)["total"]) + " تومان"]]),
            P("برای ارسال در هر پیوی یا گروه بنویسید: ", CODE(f"@{ME['username']} {rid}")),
            FOOT("⚠️ هر شناسه فقط یک‌بار قابل استفاده است."),
            ROW(*first), ROW(BTN("🧾 رسید جدید", "new"), BTN("🏠 منو", "menu"))]


FILTERS = {"all": "همه", "ready": "آماده", "used": "ارسال‌شده"}
PAGE = 5


def list_panel(uid, flt, page):
    cond = {"all": "", "ready": " AND used=0", "used": " AND used=1"}.get(flt, "")
    total = q1("SELECT COUNT(*) FROM receipts WHERE owner=?" + cond, uid)[0]
    pages = max(1, (total + PAGE - 1) // PAGE)
    page = min(max(page, 0), pages - 1)
    rows = qa("SELECT id,used,data FROM receipts WHERE owner=?" + cond + " ORDER BY created DESC LIMIT ? OFFSET ?",
              uid, PAGE, page * PAGE)
    blocks = [H("📋 رسیدهای من", 2),
              ROW(*[BTN(("• " if k == flt else "") + v, f"list:{k}:0") for k, v in FILTERS.items()])]
    if not rows:
        blocks.append(P("رسیدی پیدا نشد."))
    else:
        blocks.append(TABLE([[i, json.loads(d)["customer"], money(calc(json.loads(d))["total"]), "✅" if u else "🟢"]
                             for i, u, d in rows], head=["شناسه", "مشتری", "مبلغ", "وضعیت"]))
        btns = [BTN("🔍 " + i, f"view:{i}") for i, _, _ in rows]
        for k in range(0, len(btns), 2):
            blocks.append(ROW(*btns[k:k + 2]))
    nav = []
    if page > 0:
        nav.append(BTN("◀️ قبلی", f"list:{flt}:{page - 1}"))
    nav.append(BTN(f"{fa(page + 1)}/{fa(pages)}", "noop"))
    if page < pages - 1:
        nav.append(BTN("بعدی ▶️", f"list:{flt}:{page + 1}"))
    blocks.append(ROW(*nav))
    blocks.append(ROW(BTN("🏠 منو", "menu")))
    return blocks


def view_panel(uid, rid):
    row = q1("SELECT used,data,created,fid FROM receipts WHERE id=? AND owner=?", rid, uid)
    if not row:
        return [H("❌ رسید پیدا نشد"), ROW(BTN("📋 لیست", "list:all:0"))]
    used, d, created, fid = row
    r = json.loads(d)
    c = calc(r)
    when = jdatetime.datetime.fromtimestamp(created).strftime("%Y/%m/%d %H:%M")
    acts = []
    if not used:
        acts.append(BTN("📤 ارسال", f"send:{rid}", "primary"))
    if fid:
        acts.append(BTN("🎬 انیمیشن", f"anim:{rid}"))
    blocks = [H(f"🧾 رسید {rid}", 2),
              TABLE([["وضعیت", "✅ ارسال‌شده" if used else "🟢 آمادهٔ ارسال"]] +
                    [[LABELS[k], fmt(k, r[k])] for k in KEYS] +
                    [["مبلغ نهایی", money(c["total"]) + " تومان"], ["زمان ساخت", fa(when)]])]
    if acts:
        blocks.append(ROW(*acts))
    blocks.append(ROW(BTN("🗑 حذف", f"del:{rid}", "danger"), BTN("🔙 لیست", "list:all:0")))
    return blocks


def settings_panel(uid):
    shop, disc = get_settings(uid)
    return [H("⚙️ تنظیمات"), TABLE([["نام فروشگاه روی رسید", shop], ["تخفیف پیش‌فرض", fa(disc) + "٪"]]),
            ROW(BTN("✏️ نام فروشگاه", "set:shop"), BTN("✏️ تخفیف پیش‌فرض", "set:disc")),
            ROW(BTN("🏠 منو", "menu"))]


def help_panel():
    return [H("❓ راهنما"),
            DETAILS("چطور رسید بسازم؟", P("«ساخت رسید جدید» را بزنید و به سؤال‌ها جواب بدهید. در پایان یک شناسهٔ ۸ حرفی می‌گیرید.")),
            DETAILS("چطور رسید را بفرستم؟",
                    P(f"در هر پیوی یا گروه بنویسید @{ME['username']} و بعد شناسه. گزینهٔ «ارسال رسید» ظاهر می‌شود؛ با لمس آن، رسید انیمیشنی ارسال می‌شود.")),
            DETAILS("یک‌بارمصرف یعنی چه؟", P("بعد از ارسال، شناسه مصرف می‌شود و دوباره قابل ارسال نیست.")),
            ROW(BTN("🏠 منو", "menu"))]


# ---------- فرم ----------
def validate(step, t):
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
            return today_jalali()
        m = re.fullmatch(r"(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})", t.translate(EN))
        if not m:
            return None
        y, mo, d = map(int, m.groups())
        try:
            jdatetime.date(y, mo, d)
        except ValueError:
            return None
        return f"{y:04d}/{mo:02d}/{d:02d}"
    if step == "stock":
        n = parse_int(t)
        return n if n is not None and n <= 10**9 else None
    return None


def start_form(uid, mid=None):
    data = {}
    mid = show(uid, step_panel(uid, KEYS[0], data), mid)
    data["_mid"] = mid
    sess_set(uid, KEYS[0], data)


def advance(uid, step, data, value):
    data[step] = value
    i = KEYS.index(step)
    if i + 1 < len(KEYS):
        nxt = KEYS[i + 1]
        data["_mid"] = show(uid, step_panel(uid, nxt, data), data.get("_mid"))
        sess_set(uid, nxt, data)
    else:
        data["_mid"] = show(uid, confirm_panel(data), data.get("_mid"))
        sess_set(uid, "confirm", data)


# ---------- ساخت رسید و انیمیشن ----------
ME = {}


def new_id():
    while True:
        i = "".join(secrets.choice(ALPH) for _ in range(8))
        if not q1("SELECT 1 FROM receipts WHERE id=?", i):
            return i


def allowed(uid):
    return not ALLOWED or uid in ALLOWED


def send_animation(uid, path, caption_html):
    with open(path, "rb") as f:
        blob = f.read()
    res = S.post(BASE + "sendAnimation", data={
        "chat_id": uid, "caption": caption_html, "parse_mode": "HTML",
        "width": anim.W, "height": anim.H, "duration": int(anim.T3)},
        files={"animation": (os.path.basename(path), blob)}, timeout=180).json()
    if not res.get("ok"):
        raise ApiError("sendAnimation: " + str(res.get("description")))
    m = res["result"]
    a = m.get("animation") or m.get("video") or m.get("document")
    return a["file_id"], m["message_id"]


RENDER_SEM = threading.Semaphore(1)     # هر بار فقط یک رندر (صرفه‌جویی در RAM سرور رایگان)


def render_job(uid, r, mid):
    fid = None
    t0 = time.time()
    try:
        with RENDER_SEM:
            path, kind, _ = anim.render(r, calc(r), fa, money)
        try:
            fid, _ = send_animation(uid, path, receipt_text(r))
            ex("UPDATE receipts SET fid=?, ftype=? WHERE id=?", fid, kind, r["id"])
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    except Exception:
        log.exception("render/send animation failed")
    log.info("animation for %s done in %.1fs (ok=%s)", r["id"], time.time() - t0, bool(fid))
    if SEND_WIDGET:
        try:
            api("sendWidget", chat_id=uid, html=build_widget(r, ME["username"]), caption=caption(r))
        except Exception as e:
            log.warning("sendWidget failed: %s", e)
    try:
        show(uid, result_panel(r, bool(fid)), mid)
    except Exception:
        log.exception("final panel failed")


def finish(uid, data):
    shop, _ = get_settings(uid)
    r = {k: data[k] for k in KEYS}
    r["shop"] = shop
    r["id"] = new_id()
    ex("INSERT INTO receipts(id,owner,data,created) VALUES(?,?,?,?)", r["id"], uid,
       json.dumps(r, ensure_ascii=False), int(time.time()))
    mid = data.get("_mid")
    sess_del(uid)
    mid = show(uid, [H("⏳ در حال ساخت رسید انیمیشنی…"), P("چند ثانیه صبر کنید.")], mid)
    threading.Thread(target=render_job, args=(uid, r, mid), daemon=True).start()


# ---------- پیام‌ها و دکمه‌ها ----------
MENU_TEXT = "🏠 پنل اصلی"


def open_panel(uid):
    api("sendMessage", chat_id=uid, text="👋", reply_markup={"keyboard": [[{"text": MENU_TEXT}]],
                                                              "resize_keyboard": True, "is_persistent": True})
    show(uid, main_panel(uid))


def on_message(m):
    uid = m["from"]["id"]
    if m["chat"]["type"] != "private":
        return
    if not allowed(uid):
        return api("sendMessage", chat_id=uid, text="⛔️ دسترسی ندارید.")
    t = (m.get("text") or "").strip()
    if t.startswith("/start") and "new" in t.split():
        return start_form(uid)
    if t.startswith("/start") or t == MENU_TEXT or t == "/menu":
        sess_del(uid)
        return open_panel(uid) if t.startswith("/start") else show(uid, main_panel(uid))
    if t == "/new":
        return start_form(uid)
    if t == "/cancel":
        sess_del(uid)
        return show(uid, main_panel(uid))
    if t == "/my":
        return show(uid, list_panel(uid, "all", 0))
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
            return api("sendMessage", chat_id=uid, text="❗️ مقدار نامعتبر است، دوباره بفرستید.")
        del_msg(uid, m["message_id"])
        sess_del(uid)
        return show(uid, settings_panel(uid), data.get("_mid"))
    if not step or step == "confirm":
        return api("sendMessage", chat_id=uid, text="برای شروع «" + MENU_TEXT + "» را بزنید.")
    v = validate(step, t)
    if v is None:
        return api("sendMessage", chat_id=uid, text="❗️ مقدار نامعتبر است، دوباره بفرستید.")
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
    if d == "menu":
        sess_del(uid)
        return show(uid, main_panel(uid), mid)
    if d == "cancel":
        sess_del(uid)
        return show(uid, main_panel(uid), mid)
    if d == "new":
        return start_form(uid, mid)
    if d == "help":
        return show(uid, help_panel(), mid)
    if d == "set":
        sess_del(uid)
        return show(uid, settings_panel(uid), mid)
    if d in ("set:shop", "set:disc"):
        step = "set_" + d[4:]
        sess_set(uid, step, {"_mid": mid})
        q = "نام جدید فروشگاه را بفرستید (حداکثر ۳۰ حرف)" if d == "set:shop" else "درصد تخفیف پیش‌فرض را بفرستید (۰ تا ۱۰۰)"
        return show(uid, [H("✏️ ویرایش"), P(q), ROW(BTN("❌ لغو", "set", "danger"))], mid)
    if d.startswith("list:"):
        _, flt, page = d.split(":")
        return show(uid, list_panel(uid, flt, int(page)), mid)
    if d.startswith("view:"):
        return show(uid, view_panel(uid, d[5:]), mid)
    if d.startswith("send:"):
        rid = d[5:]
        row = q1("SELECT used FROM receipts WHERE id=? AND owner=?", rid, uid)
        if not row:
            return
        if row[0]:
            return api("sendMessage", chat_id=uid, text="⚠️ این شناسه قبلاً استفاده شده.")
        return api("sendMessage", chat_id=uid, parse_mode="HTML",
                   text=f"برای ارسال روی دکمه بزنید و چت را انتخاب کنید، یا بنویسید:\n<code>@{ME['username']} {rid}</code>",
                   reply_markup={"inline_keyboard": [[{"text": "📤 انتخاب چت و ارسال", "switch_inline_query": rid}]]})
    if d.startswith("anim:"):
        row = q1("SELECT fid,data FROM receipts WHERE id=? AND owner=?", d[5:], uid)
        if row and row[0]:
            return api("sendAnimation", chat_id=uid, animation=row[0], caption=receipt_text(json.loads(row[1])),
                       parse_mode="HTML")
        return
    if d.startswith("del:"):
        rid = d[4:]
        return show(uid, [H("🗑 حذف رسید"), P(f"رسید {rid} حذف شود؟ این کار برگشت‌پذیر نیست."),
                          ROW(BTN("بله، حذف شود", f"delc:{rid}", "danger"), BTN("خیر", f"view:{rid}"))], mid)
    if d.startswith("delc:"):
        ex("DELETE FROM receipts WHERE id=? AND owner=?", d[5:], uid)
        return show(uid, list_panel(uid, "all", 0), mid)
    step, data = sess_get(uid)
    if d == "ok" and step == "confirm":
        return finish(uid, data)
    if d.startswith("q:") and step in KEYS:
        _, k, val = d.split(":", 2)
        if k == step:
            v = validate(step, val)
            if v is not None:
                advance(uid, step, data, v)


# ---------- اینلاین ----------
def rich_html(r):
    e = html.escape
    c = calc(r)
    rows = [("کالا", r["product"]), ("تعداد", fa(r["qty"])), ("قیمت واحد", money(r["price"])),
            ("تخفیف", fa(r["discount"]) + "٪ (−" + money(c["off"]) + ")"), ("مشتری", r["customer"]),
            ("تاریخ", fa(r["date"])), ("موجودی انبار", fa(r["stock"]))]
    body = "".join(f"<tr><th>{a}</th><td>{e(str(b))}</td></tr>" for a, b in rows)
    return (f"<h2>🧾 رسید {e(r.get('shop', SHOP))}</h2><table bordered striped>{body}</table>"
            f"<p><b>مبلغ نهایی: {money(c['total'])} تومان</b></p><hr/><footer>شناسه: {r['id']}</footer>")


def inline_attempts(r, fid):
    rid, cap = r["id"], receipt_text(r)
    desc = f"مبلغ نهایی: {money(calc(r)['total'])} تومان"
    mp4 = {"type": "mpeg4_gif", "id": rid + "g", "mpeg4_file_id": fid, "title": "🎬 رسید انیمیشنی",
           "caption": cap, "parse_mode": "HTML"} if fid else None
    gif = {"type": "gif", "id": rid + "g", "gif_file_id": fid, "title": "🎬 رسید انیمیشنی",
           "caption": cap, "parse_mode": "HTML"} if fid else None
    rich = {"type": "article", "id": rid + "r", "title": "📄 رسید (پیام غنی)", "description": desc,
            "input_message_content": {"rich_message": {"html": rich_html(r), "is_rtl": True}}}
    wid = {"type": "article", "id": rid + "w", "title": "🧩 رسید (ویجت)", "description": desc,
           "input_message_content": {"html": build_widget(r, ME["username"]), "caption": caption(r)}}
    text = {"type": "article", "id": rid + "t", "title": "🧾 رسید (متن)", "description": desc,
            "input_message_content": {"message_text": cap, "parse_mode": "HTML"}}
    tries = [[x for x in (mp4, rich, wid if TEST else None) if x],
             [x for x in (mp4, text) if x],
             [x for x in (gif, text) if x],
             [text]]
    out = []
    for t in tries:
        if t not in out:
            out.append(t)
    return out


def on_inline(q):
    iid, uid = q["id"], q["from"]["id"]
    code = re.sub(r"[^A-Za-z0-9]", "", q.get("query", "")).upper()

    def hint(msg):
        api("answerInlineQuery", inline_query_id=iid, results=[], cache_time=0, is_personal=True,
            button={"text": msg, "start_parameter": "new"})

    if not code:
        return hint("شناسه رسید را بعد از نام ربات بنویسید")
    row = q1("SELECT owner,data,used,fid FROM receipts WHERE id=?", code)
    if not row or row[0] != uid:
        return hint("❌ شناسه نامعتبر است")
    if row[2]:
        return hint("⚠️ این شناسه قبلاً استفاده شده")
    r = json.loads(row[1])
    last = None
    for results in inline_attempts(r, row[3]):
        try:
            return api("answerInlineQuery", inline_query_id=iid, results=results, cache_time=0, is_personal=True)
        except ApiError as e:
            last = e
            log.warning("inline attempt failed (%s): %s", [x["id"][-1] for x in results], e)
    raise last


def on_chosen(ch):
    rid = ch["result_id"][:8]
    n = ex("UPDATE receipts SET used=1, used_at=? WHERE id=? AND owner=? AND used=0",
           int(time.time()), rid, ch["from"]["id"])
    log.info("receipt %s used=%s", rid, n)


def health_server():
    """Render وب‌سرویس رایگان باید روی PORT گوش بدهد؛ این سرور کوچک فقط «ok» جواب می‌دهد."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Hd(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(b"ok")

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
        api("setMyCommands", commands=[{"command": "start", "description": "پنل اصلی"}])
    except ApiError:
        pass
    log.info("started @%s test_server=%s", me["username"], TEST)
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
