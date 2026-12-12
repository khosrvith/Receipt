# -*- coding: utf-8 -*-
"""ساخت انیمیشن رسید (پرینتر) با کیفیت بالا: فریم‌ها با Pillow (۲ برابر، سپس کوچک‌سازی) و خروجی MP4/GIF."""
import os, math, shutil, subprocess, tempfile
from PIL import Image, ImageDraw, ImageFont
import arabic_reshaper
try:
    from bidi import get_display
except ImportError:
    from bidi.algorithm import get_display

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 600, 860          # اندازهٔ نهایی (زوج برای H.264)
SS = 2                   # ابر‌نمونه‌برداری
FPS = 20
T1, T2, T3 = 1.0, 3.4, 5.4   # شروع چاپ، پایان چاپ، پایان کل

BG = (17, 17, 15)
BODY = (38, 36, 31)
CARD = (20, 19, 15)
PAPER = (250, 250, 247)
INK = (34, 34, 34)
GRAY = (119, 119, 119)
LIGHT = (154, 150, 140)
GREEN = (76, 175, 80)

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


def text_r(d, x, y, s, f, fill):          # راست‌چین: x لبهٔ راست
    d.text((x * SS, y * SS), rt(s), font=f, fill=fill, anchor="ra")


def text_l(d, x, y, s, f, fill):          # چپ‌چین
    d.text((x * SS, y * SS), rt(s), font=f, fill=fill, anchor="la")


def text_c(d, x, y, s, f, fill):
    d.text((x * SS, y * SS), rt(s), font=f, fill=fill, anchor="ma")


def rr(d, box, r, fill):
    d.rounded_rectangle([v * SS for v in box], radius=r * SS, fill=fill)


def ease(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def build_paper(r, c, fa, money):
    """کاغذ رسید کامل (تصویر مستقل). r داده‌ها، c محاسبات، fa/money توابع قالب‌بندی."""
    PW = 400
    rows1 = [("کالا", r["product"]), ("تعداد", fa(r["qty"])), ("قیمت واحد", money(r["price"])),
             ("جمع", money(c["sub"])), (f"تخفیف {fa(r['discount'])}٪", "−" + money(c["off"]))]
    rows2 = [("مشتری", r["customer"]), ("تاریخ", fa(r["date"])), ("موجودی انبار", fa(r["stock"])), ("شناسه", r["id"])]
    ph = 40 + 30 + 14 + len(rows1) * 26 + 14 + 44 + 14 + len(rows2) * 26 + 14 + 80 + 22
    img = Image.new("RGB", (PW * SS, ph * SS), PAPER)
    d = ImageDraw.Draw(img)
    y = 22
    text_c(d, PW / 2, y, r.get("shop", ""), font(18, True), INK)
    y += 40
    d.line([(24 * SS, y * SS), ((PW - 24) * SS, y * SS)], fill=(190, 190, 190), width=SS)
    y += 14
    for a, b in rows1:
        text_r(d, PW - 26, y, a, font(13), GRAY)
        text_l(d, 26, y, b, font(13), INK)
        y += 26
    y += 6
    d.line([(24 * SS, y * SS), ((PW - 24) * SS, y * SS)], fill=(190, 190, 190), width=SS)
    y += 12
    text_r(d, PW - 26, y + 4, "مبلغ نهایی", font(15, True), INK)
    text_l(d, 26, y, money(c["total"]) + " ت", font(19, True), INK)
    y += 44
    d.line([(24 * SS, y * SS), ((PW - 24) * SS, y * SS)], fill=(190, 190, 190), width=SS)
    y += 14
    for a, b in rows2:
        text_r(d, PW - 26, y, a, font(12), GRAY)
        text_l(d, 26, y, b, font(12), INK)
        y += 26
    y += 14
    # بارکد از روی شناسه
    x = (PW - 230) / 2
    for i in range(46):
        k = (ord(r["id"][i % len(r["id"])]) * (i + 7)) % 5
        w = k % 3 + 1
        d.rectangle([x * SS, y * SS, (x + w) * SS, (y + 50) * SS], fill=INK)
        x += w + (2 if k > 2 else 1) + 1.2
    text_c(d, PW / 2, y + 56, " ".join(r["id"]), font(10), GRAY)
    # لبهٔ دندانه‌دار پایین
    zz = []
    n = 26
    for i in range(n + 1):
        zz.append((i * PW / n * SS, (ph - 7) * SS if i % 2 == 0 else ph * SS))
    d.rectangle([0, (ph - 8) * SS, PW * SS, ph * SS], fill=PAPER)
    d.polygon([(0, (ph - 8) * SS)] + zz + [(PW * SS, (ph - 8) * SS)], fill=BG)
    return img


def draw_frame(t, r, c, paper, fa, money):
    img = Image.new("RGB", (W * SS, H * SS), BG)
    d = ImageDraw.Draw(img)
    X0, X1, Y0 = 40, W - 40, 40
    rr(d, (X0, Y0, X1, Y0 + 270), 26, BODY)
    # سطر بالا
    rr(d, (X1 - 40, Y0 + 20, X1 - 14, Y0 + 46), 7, (85, 85, 80))
    sx, sy2 = (X1 - 27) * SS, (Y0 + 33) * SS
    k = 8 * SS
    star = [(sx, sy2 - k), (sx + k * .28, sy2 - k * .28), (sx + k, sy2), (sx + k * .28, sy2 + k * .28),
            (sx, sy2 + k), (sx - k * .28, sy2 + k * .28), (sx - k, sy2), (sx - k * .28, sy2 - k * .28)]
    d.polygon(star, fill=(235, 235, 230))
    rr(d, (X0 + 16, Y0 + 20, X0 + 108, Y0 + 48), 14, (60, 57, 49))
    text_c(d, X0 + 62, Y0 + 20, "رسید", font(13), (225, 225, 220))
    # کارت
    rr(d, (X0 + 16, Y0 + 62, X1 - 16, Y0 + 200), 18, CARD)
    text_r(d, X1 - 36, Y0 + 80, r["product"], font(17, True), (240, 240, 235))
    text_r(d, X1 - 36, Y0 + 110, r.get("shop", ""), font(12), LIGHT)
    text_l(d, X0 + 36, Y0 + 78, "مبلغ نهایی", font(11), LIGHT)
    text_l(d, X0 + 36, Y0 + 98, money(c["total"]) + " ت", font(21, True), (245, 245, 240))
    # وضعیت
    sy = Y0 + 160
    if t < T1:
        label, mode = "در حال پردازش سفارش", "spin"
    elif t < T2:
        label, mode = "در حال چاپ رسید", "spin"
    else:
        label, mode = "سفارش کامل شد", "ok"
    cx, cy, rad = X1 - 44, sy + 12, 9
    if mode == "spin":
        a = (t * 420) % 360
        d.ellipse([(cx - rad) * SS, (cy - rad) * SS, (cx + rad) * SS, (cy + rad) * SS], outline=(80, 80, 74), width=2 * SS)
        d.arc([(cx - rad) * SS, (cy - rad) * SS, (cx + rad) * SS, (cy + rad) * SS], a, a + 100, fill=(235, 235, 230), width=2 * SS)
    else:
        d.ellipse([(cx - rad) * SS, (cy - rad) * SS, (cx + rad) * SS, (cy + rad) * SS], fill=GREEN)
        d.line([((cx - 4) * SS, cy * SS), ((cx - 1) * SS, (cy + 3) * SS), ((cx + 5) * SS, (cy - 4) * SS)], fill=(255, 255, 255), width=2 * SS)
    text_r(d, cx - 18, sy, label, font(13), (220, 220, 215))
    # شکاف
    rr(d, (X0 + 22, Y0 + 226, X1 - 22, Y0 + 236), 5, (0, 0, 0))
    # کاغذ
    p = ease((t - T1) / (T2 - T1))
    if p > 0:
        ph = paper.size[1]
        vis = max(1, int(ph * p))
        slot_y = Y0 + 232
        px = (W - 400) // 2
        piece = paper.crop((0, ph - vis, paper.size[0], ph))
        # سایهٔ ملایم
        sh = Image.new("RGBA", piece.size, (0, 0, 0, 0))
        img.paste(piece, (px * SS, slot_y * SS))
        # شکاف جلوی کاغذ
        rr(d, (X0 + 22, Y0 + 226, X1 - 22, Y0 + 233), 4, (0, 0, 0))
    out = img.resize((W, H), Image.LANCZOS)
    return out


def render(r, c, fa, money, out_dir=None):
    """برمی‌گرداند (مسیر فایل، نوع 'mp4' یا 'gif', مدت ثانیه)."""
    paper = build_paper(r, c, fa, money)
    tmp = tempfile.mkdtemp(prefix="rcpt_")
    try:
        n = int(T3 * FPS)
        frames = []
        for i in range(n):
            frames.append(draw_frame(i / FPS, r, c, paper, fa, money))
        out_dir = out_dir or tempfile.gettempdir()
        if shutil.which("ffmpeg"):
            for i, f in enumerate(frames):
                f.save(os.path.join(tmp, f"{i:04d}.png"))
            path = os.path.join(out_dir, f"receipt_{r['id']}.mp4")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", str(FPS), "-i", os.path.join(tmp, "%04d.png"),
                            "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", "-an", path], check=True, timeout=120)
            return path, "mp4", T3
        path = os.path.join(out_dir, f"receipt_{r['id']}.gif")
        pal = [f.quantize(colors=256, method=Image.MEDIANCUT, dither=Image.NONE) for f in frames]
        pal[0].save(path, save_all=True, append_images=pal[1:], duration=int(1000 / FPS), loop=0, optimize=False, disposal=1)
        return path, "gif", T3
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
