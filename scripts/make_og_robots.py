"""صورة المشاركة لصفحة الروبوتات (static/seo/og-robots.jpg، 1200×630) — بنفس ألوان متجر الروبوتات.
تتعمل تاني بـ: python scripts/make_og_robots.py"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1200, 630
ROOT = Path(__file__).resolve().parents[1]
FONT = str(ROOT / "static/fonts/Cairo.ttf")
INK, INK2, SIGNAL, WHITE = (30, 42, 87), (46, 59, 107), (255, 184, 0), (255, 255, 255)


def font(size, bold=True):
    f = ImageFont.truetype(FONT, size, layout_engine=ImageFont.Layout.RAQM)
    try:
        f.set_variation_by_axes([800 if bold else 400])
    except Exception:
        pass
    return f


def rtl(d, x_right, y, text, f, fill):
    w = d.textlength(text, font=f, direction="rtl", language="ar")
    d.text((x_right - w, y), text, font=f, fill=fill, direction="rtl", language="ar")
    return w


img = Image.new("RGB", (W, H), INK)
glow = Image.new("RGB", (W, H), INK)
g = ImageDraw.Draw(glow)
g.ellipse((-200, 250, 600, 900), fill=INK2)
g.ellipse((800, -300, 1500, 350), fill=(60, 78, 140))
img = Image.blend(img, glow.filter(ImageFilter.GaussianBlur(120)), 0.9)
d = ImageDraw.Draw(img)

# الروبوت (رسمة بسيطة): راس، عينين، هوائي، دراعين، جنزير
cx = 270
d.line((cx, 120, cx, 165), fill=SIGNAL, width=8)
d.ellipse((cx - 16, 100, cx + 16, 132), fill=SIGNAL)
d.rounded_rectangle((cx - 120, 165, cx + 120, 335), 40, fill=(238, 241, 245))
d.rounded_rectangle((cx - 92, 200, cx + 92, 300), 28, fill=INK)
for ex in (cx - 45, cx + 45):
    d.ellipse((ex - 20, 230, ex + 20, 270), fill=(80, 220, 255))
d.rounded_rectangle((cx - 90, 350, cx + 90, 470), 26, fill=(214, 219, 228))
d.rounded_rectangle((cx - 150, 360, cx - 105, 450), 20, fill=(214, 219, 228))
d.rounded_rectangle((cx + 105, 360, cx + 150, 450), 20, fill=(214, 219, 228))
d.ellipse((cx - 20, 395, cx + 20, 435), fill=SIGNAL)
d.rounded_rectangle((cx - 140, 485, cx + 140, 540), 27, fill=(91, 100, 120))
for wx in range(cx - 110, cx + 120, 55):
    d.ellipse((wx - 15, 497, wx + 15, 527), fill=(46, 52, 70))

R = 1120
d.rounded_rectangle((R - 64, 96, R, 160), 16, fill=WHITE)
d.text((R - 32, 128), "M", font=font(40), fill=INK, anchor="mm")
d.text((R - 82, 128), "Mouss Tec", font=font(28), fill=WHITE, anchor="rm")
rtl(d, R, 185, "روبوتات Mouss Tec", font(64), WHITE)
rtl(d, R, 285, "روبوت ذكي بيرد على زباينك", font(44), SIGNAL)
rtl(d, R, 360, "بيتكلم مصري · بيعرف المخزن والأسعار · بيشغّل القرآن", font(28, False), (220, 226, 240))
x = R
for chip in ("بيتكلم", "كاميرا", "مخزون", "حضور"):
    f = font(28)
    w = d.textlength(chip, font=f, direction="rtl", language="ar") + 56
    d.rounded_rectangle((x - w, 440, x, 504), 32, outline=(150, 165, 205), width=2, fill=INK2)
    rtl(d, x - 28, 448, chip, f, WHITE)
    x -= w + 18
d.text((80, 575), "mousstec.com/robots", font=font(26), fill=(200, 208, 228), anchor="lm")
img.save(ROOT / "static/seo/og-robots.jpg", quality=88)
