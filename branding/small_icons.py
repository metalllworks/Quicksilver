"""Small-size Quicksilver icons (16-64 px). The full swash logo turns to mush below ~96 px, so these use a bold italic QS in the same chrome."""
import sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter
FONT, OUT = sys.argv[1], sys.argv[2]
f = ImageFont.truetype(FONT, 820); m = Image.new("L", (2048, 2048), 0); d = ImageDraw.Draw(m)
d.text((120, 300), "Q", font=f, fill=255); d.text((d.textbbox((120, 300), "Q", font=f)[2] - 110, 300), "S", font=f, fill=255)
m = m.crop(m.getbbox()); w, h = m.size; side = max(w, h); n = side + 2 * int(side * .05)
sq = Image.new("L", (n, n), 0); sq.paste(m, ((n - w) // 2, (n - h) // 2))
grad = Image.new("RGB", (1, n))
for y in range(n):
    t = y / n; v = 255 - int(240 * abs(t - .38)) if t < .38 else 255 - int(115 * (t - .38) / .62)   # bright band in the upper third
    grad.putpixel((0, y), (v, v, min(255, v + 6)))
body = grad.resize((n, n)).convert("RGBA"); body.putalpha(sq)
for size in (16, 22, 24, 32, 48, 64):
    rim = sq.filter(ImageFilter.MaxFilter(int(n / size * 1.1) | 1))   # dark edge, about 1 px at every size, so it reads on light and dark panels
    o = Image.new("RGBA", (n, n), (0, 0, 0, 0)); o.paste(Image.new("RGBA", (n, n), (22, 24, 30, 255)), (0, 0), rim); o.alpha_composite(body)
    o.resize((size, size), Image.LANCZOS).save(f"{OUT}/quicksilver-{size}.png")
