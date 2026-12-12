# -*- coding: utf-8 -*-
"""انیمیشن رسید (پرینتر): لایه‌های ثابت فقط یک‌بار کشیده می‌شوند و فریم‌ها مستقیم به ffmpeg می‌روند (سریع، کیفیت بالا)."""
import io, os, shutil, subprocess, tempfile
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
import arabic_reshaper
try:
    from bidi import get_display
except ImportError:
    from bidi.algorithm import get_display

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 640, 920
SS = 2
FPS = 24
T1, T2, T3 = 0.9, 3.0, 5.0      # شروع چاپ، پایان چاپ، پایان کل

INK = (34, 34, 34)
GRAY = (122, 120, 112)
LIGHT = (160, 156, 146)
GREEN = (76, 175, 80)
AMBER = (240, 170, 50)
CARD = (19, 18, 15)
PAPER_C = (251, 250, 246)

STR = {
    "fa": {"proc": "در حال پردازش سفارش", "print": "در حال چاپ فاکتور", "done": "سفارش کامل شد",
           "total": "مبلغ نهایی", "cur": "تومان", "inv": "فاکتور", "thanks": "از خرید شما سپاسگزاریم",
           "product": "محصول", "qty": "تعداد", "price": "قیمت واحد", "sub": "جمع", "disc": "تخفیف",
           "customer": "مشتری", "date": "تاریخ", "stock": "موجودی انبار"},
    "en": {"proc": "Processing your order", "print": "Printing your invoice", "done": "Order complete",
           "total": "Total", "cur": "Toman", "inv": "INVOICE", "thanks": "Thank you for your purchase",
           "product": "Product", "qty": "Quantity", "price": "Unit price", "sub": "Subtotal", "disc": "Discount",
           "customer": "Customer", "date": "Date", "stock": "Stock"},
}

_reshaper = arabic_reshaper.ArabicReshaper(configuration={"support_ligatures": True})
_fonts = {}


def font(size, bold=False):
    k = (size, bold)
    if k not in _fonts:
        name = "Vazirmatn-Bold.ttf" if bold else "Vazirmatn-Regular.ttf"
        for p in (os.path.join(HERE, "fonts", name), "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if os.path.exists(p):
                _fonts[k] = ImageFont.truetype(p, size * SS, layout_engine=ImageFont.Layout.BASIC)
                break
        else:
            _fonts[k] = ImageFont.load_default()
    return _fonts[k]


def rt(s):
    return get_display(_reshaper.reshape(str(s)))


def tx(d, x, y, s, f, fill, anchor="la"):
    d.text((x * SS, y * SS), rt(s), font=f, fill=fill, anchor=anchor)


def prim(d, x0, x1, y, s, f, fill, rtl):          # سمت اصلی: راست برای فارسی، چپ برای انگلیسی
    tx(d, x1 if rtl else x0, y, s, f, fill, "ra" if rtl else "la")


def sec(d, x0, x1, y, s, f, fill, rtl):           # سمت مقابل
    tx(d, x0 if rtl else x1, y, s, f, fill, "la" if rtl else "ra")


def rr(d, box, r, fill=None, outline=None, width=1):
    d.rounded_rectangle([v * SS for v in box], radius=r * SS, fill=fill, outline=outline, width=width * SS)


def grad(size, c1, c2):
    g = Image.linear_gradient("L").resize(size)
    return ImageOps.colorize(g, black=c1, white=c2)


def down(im):
    return im.resize((im.size[0] // SS, im.size[1] // SS), Image.LANCZOS)


def ease(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def star(d, cx, cy, k, fill):
    p = [(cx, cy - k), (cx + k * .28, cy - k * .28), (cx + k, cy), (cx + k * .28, cy + k * .28),
         (cx, cy + k), (cx - k * .28, cy + k * .28), (cx - k, cy), (cx - k * .28, cy - k * .28)]
    d.polygon(p, fill=fill)


def dashed(d, y, x0, x1, color=(200, 197, 188)):
    x = x0
    while x < x1:
        d.line([(x * SS, y * SS), (min(x + 5, x1) * SS, y * SS)], fill=color, width=SS)
        x += 9


# ---------------- کاغذ ----------------
PW = 420


def build_paper(r, c, fa, money, lang):
    s = STR[lang]
    rtl = lang == "fa"
    cur = " " + s["cur"]
    m0, m1 = 28, PW - 28
    rows1 = [(s["product"], r["product"]), (s["qty"], str(r["qty"])), (s["price"], money(r["price"])),
             (s["sub"], money(c["sub"])), (f"{s['disc']} {r['discount']}%", "-" + money(c["off"]))]
    rows2 = [(s["customer"], r["customer"]), (s["date"], str(r["date"])), (s["stock"], str(r["stock"]))]
    ph = 24 + 34 + 24 + 22 + 16 + 14 + len(rows1) * 27 + 12 + 62 + 12 + len(rows2) * 27 + 16 + 64 + 28 + 36
    img = Image.new("RGBA", (PW * SS, ph * SS), PAPER_C + (255,))
    d = ImageDraw.Draw(img)
    y = 24
    d.ellipse([(PW / 2 - 17) * SS, y * SS, (PW / 2 + 17) * SS, (y + 34) * SS], fill=(30, 30, 28))
    star(d, PW / 2 * SS, (y + 17) * SS, 9 * SS, (245, 244, 238))
    y += 46
    tx(d, PW / 2, y, r.get("shop", ""), font(18, True), INK, "ma")
    y += 32
    tx(d, PW / 2, y, s["inv"], font(11), GRAY, "ma")
    y += 24
    dashed(d, y, m0, m1)
    y += 14
    for a, b in rows1:
        prim(d, m0, m1, y, a, font(13), GRAY, rtl)
        sec(d, m0, m1, y, b, font(13, a == s["product"]), INK, rtl)
        y += 27
    y += 6
    dashed(d, y, m0, m1)
    y += 14
    rr(d, (m0 - 8, y, m1 + 8, y + 50), 10, fill=(240, 238, 230))
    prim(d, m0 + 4, m1 - 4, y + 15, s["total"], font(14, True), INK, rtl)
    sec(d, m0 + 4, m1 - 4, y + 10, money(c["total"]) + cur, font(18, True), INK, rtl)
    y += 62
    dashed(d, y, m0, m1)
    y += 14
    for a, b in rows2:
        prim(d, m0, m1, y, a, font(12), GRAY, rtl)
        sec(d, m0, m1, y, b, font(12), INK, rtl)
        y += 27
    y += 16
    x = (PW - 236) / 2
    for i in range(48):
        k = (ord(r["id"][i % len(r["id"])]) * (i + 7)) % 5
        w = k % 3 + 1
        d.rectangle([x * SS, y * SS, (x + w) * SS, (y + 52) * SS], fill=INK)
        x += w + (2 if k > 2 else 1) + 1.2
    y += 64
    tx(d, PW / 2, y, s["thanks"], font(11), LIGHT, "ma")
    # لبهٔ دندانه‌دار (شفاف)
    mask = Image.new("L", img.size, 255)
    md = ImageDraw.Draw(mask)
    n = 28
    tri = [(0, (ph - 10) * SS)]
    for i in range(n + 1):
        tri.append((i * PW / n * SS, (ph - 10) * SS if i % 2 == 0 else ph * SS))
    tri.append((PW * SS, (ph - 10) * SS))
    md.rectangle([0, (ph - 10) * SS, PW * SS, ph * SS], fill=0)
    md.polygon(tri, fill=255)
    img.putalpha(mask)
    return img


def build_shadow(paper):
    pad = 16
    w, h = paper.size
    canvas = Image.new("L", (w + 2 * pad * SS, h + pad * SS), 0)
    canvas.paste(paper.getchannel("A"), (pad * SS, 4 * SS))
    canvas = canvas.filter(ImageFilter.GaussianBlur(7 * SS)).point(lambda v: int(v * 0.55))
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sh.putalpha(canvas)
    return sh, pad


# ---------------- لایه‌های ثابت ----------------
X0, X1, Y0 = 40, W - 40, 48
SLOT = (X0 + 26, Y0 + 244, X1 - 26, Y0 + 251)
ICON = 28
CY = Y0 + 182


def build_layers(r, c, fa, money, lang):
    s = STR[lang]
    rtl = lang == "fa"
    cur = " " + s["cur"]
    bg = grad((W * SS, H * SS), (11, 11, 10), (27, 26, 22))
    # سایهٔ زیر پرینتر
    sh = Image.new("L", bg.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle([(X0 + 10) * SS, (Y0 + 24) * SS, (X1 - 10) * SS, (Y0 + 296) * SS],
                                         radius=30 * SS, fill=170)
    sh = sh.filter(ImageFilter.GaussianBlur(18 * SS))
    bg.paste((0, 0, 0), (0, 0), sh)
    d = ImageDraw.Draw(bg)
    # بدنه با گرادیان
    bw, bh = (X1 - X0) * SS, 280 * SS
    body = grad((bw, bh), (58, 56, 49), (33, 31, 27))
    m = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=30 * SS, fill=255)
    bg.paste(body, (X0 * SS, Y0 * SS), m)
    rr(d, (X0, Y0, X1, Y0 + 280), 30, outline=(82, 79, 70), width=1)
    # ردیف بالا: لوگو و نام
    lx0 = X0 + 24
    lx = (X1 - 24 - 30) if rtl else lx0
    rr(d, (lx, Y0 + 20, lx + 30, Y0 + 50), 9, fill=(236, 234, 226))
    star(d, (lx + 15) * SS, (Y0 + 35) * SS, 8 * SS, (30, 30, 28))
    brand = r.get("shop", "")
    if rtl:
        tx(d, lx - 10, Y0 + 26, brand, font(13, True), (225, 223, 214), "ra")
    else:
        tx(d, lx + 40, Y0 + 26, brand, font(13, True), (225, 223, 214), "la")
    # صفحه‌نمایش
    rr(d, (X0 + 18, Y0 + 68, X1 - 18, Y0 + 214), 20, fill=CARD, outline=(44, 42, 36), width=1)
    prim(d, X0 + 40, X1 - 40, Y0 + 86, r["product"], font(19, True), (242, 241, 235), rtl)
    prim(d, X0 + 40, X1 - 40, Y0 + 118, r.get("shop", ""), font(12), LIGHT, rtl)
    sec(d, X0 + 40, X1 - 40, Y0 + 86, s["total"], font(11), LIGHT, rtl)
    sec(d, X0 + 40, X1 - 40, Y0 + 104, money(c["total"]) + cur, font(21, True), (247, 246, 240), rtl)
    d.line([((X0 + 40) * SS, (Y0 + 150) * SS), ((X1 - 40) * SS, (Y0 + 150) * SS)], fill=(43, 41, 35), width=SS)
    # شکاف
    rr(d, (X0 + 26, Y0 + 238, X1 - 26, Y0 + 254), 8, fill=(0, 0, 0))
    d.line([((X0 + 34) * SS, (Y0 + 257) * SS), ((X1 - 34) * SS, (Y0 + 257) * SS)], fill=(88, 85, 76), width=SS)
    # محل چراغ وضعیت (سمت مقابل ردیف بالا)
    ledx = (X0 + 40) if rtl else (X1 - 40)
    led_box = (ledx - 10, Y0 + 26, ledx + 10, Y0 + 46)
    led_src = bg.crop(tuple(v * SS for v in led_box))
    leds = {}
    for key, col in (("proc", AMBER), ("print", AMBER), ("done", GREEN)):
        p = led_src.copy()
        pd = ImageDraw.Draw(p)
        pd.ellipse([5 * SS, 5 * SS, 15 * SS, 15 * SS], fill=col)
        leds[key] = down(p)
    base = down(bg)
    # متن وضعیت
    if rtl:
        icx = X1 - 40 - ICON // 2
        lbl = (X0 + 40, CY - 15, icx - ICON // 2 - 10, CY + 15)
    else:
        icx = X0 + 40 + ICON // 2
        lbl = (icx + ICON // 2 + 10, CY - 15, X1 - 40, CY + 15)
    lw, lh = lbl[2] - lbl[0], lbl[3] - lbl[1]
    labels = {}
    for key in ("proc", "print", "done"):
        p = Image.new("RGB", (lw * SS, lh * SS), CARD)
        pd = ImageDraw.Draw(p)
        if rtl:
            tx(pd, lw, 6, s[key], font(14), (226, 225, 218), "ra")
        else:
            tx(pd, 0, 6, s[key], font(14), (226, 225, 218), "la")
        labels[key] = down(p)
    mid = ICON * SS // 2
    ck = Image.new("RGB", (ICON * SS, ICON * SS), CARD)
    cd = ImageDraw.Draw(ck)
    cd.ellipse([mid - 11 * SS, mid - 11 * SS, mid + 11 * SS, mid + 11 * SS], fill=GREEN)
    cd.line([(mid - 5 * SS, mid), (mid - 1 * SS, mid + 4 * SS), (mid + 6 * SS, mid - 5 * SS)],
            fill=(255, 255, 255), width=int(2.4 * SS))
    spins = []
    for step in range(18):
        a = step * 20
        sp = Image.new("RGB", (ICON * SS, ICON * SS), CARD)
        sd = ImageDraw.Draw(sp)
        box = [mid - 10 * SS, mid - 10 * SS, mid + 10 * SS, mid + 10 * SS]
        sd.ellipse(box, outline=(70, 69, 62), width=2 * SS)
        sd.arc(box, a, a + 110, fill=(240, 239, 232), width=2 * SS)
        spins.append(down(sp))
    return dict(base=base, labels=labels, lbl_pos=(lbl[0], lbl[1]), check=down(ck), spins=spins,
                icon_pos=(icx - ICON // 2, CY - ICON // 2), leds=leds, led_pos=(led_box[0], led_box[1]))


def compose(t, L, paper, shadow, pad):
    img = L["base"].copy()
    key = "proc" if t < T1 else ("print" if t < T2 else "done")
    img.paste(L["labels"][key], L["lbl_pos"])
    img.paste(L["check"] if key == "done" else L["spins"][int(t * 20) % len(L["spins"])], L["icon_pos"])
    img.paste(L["leds"][key], L["led_pos"])
    p = ease((t - T1) / (T2 - T1))
    if p > 0:
        ph = paper.size[1]
        vis = max(1, int(ph * p))
        px, sy = (W - PW) // 2, Y0 + 250
        sc = shadow.crop((0, ph - vis, shadow.size[0], ph + pad))
        img.paste(sc, (px - pad, sy), sc)
        pc = paper.crop((0, ph - vis, PW, ph))
        img.paste(pc, (px, sy), pc)
        img.paste(L["base"].crop(SLOT), SLOT[:2])
    return img


def render(r, c, fa, money, out_dir=None, lang="fa"):
    """برمی‌گرداند (مسیر فایل، نوع 'mp4' یا 'gif', مدت ثانیه, بایت‌های تصویر بندانگشتی JPEG)."""
    lang = lang if lang in STR else "fa"
    paper = down(build_paper(r, c, fa, money, lang))
    shadow, pad = build_shadow(paper)
    L = build_layers(r, c, fa, money, lang)
    n = int(T3 * FPS)
    out_dir = out_dir or tempfile.gettempdir()
    last = compose(T3 - 0.01, L, paper, shadow, pad)
    th = last.resize((200, int(200 * H / W)), Image.LANCZOS)
    buf = io.BytesIO()
    th.save(buf, "JPEG", quality=85)
    if shutil.which("ffmpeg"):
        path = os.path.join(out_dir, f"receipt_{r['id']}.mp4")
        proc = subprocess.Popen(
            ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
             "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", "-an", path], stdin=subprocess.PIPE)
        try:
            for i in range(n):
                proc.stdin.write(compose(i / FPS, L, paper, shadow, pad).tobytes())
            proc.stdin.close()
            if proc.wait(timeout=120) != 0:
                raise RuntimeError("ffmpeg failed")
        except Exception:
            proc.kill()
            raise
        return path, "mp4", T3, buf.getvalue()
    frames = [compose(i / FPS, L, paper, shadow, pad) for i in range(n)]
    path = os.path.join(out_dir, f"receipt_{r['id']}.gif")
    pal = [f.quantize(colors=128, method=Image.FASTOCTREE, dither=Image.NONE) for f in frames]
    pal[0].save(path, save_all=True, append_images=pal[1:], duration=int(1000 / FPS), loop=0, optimize=False, disposal=1)
    return path, "gif", T3, buf.getvalue()
