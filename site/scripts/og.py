#!/usr/bin/env python3
"""Draw the social share images (Open Graph, 1200x630) in the site's paper style.

    cd site && uv run --no-project --with pillow --with fonttools --with brotli python3 scripts/og.py

Writes public/og/home.jpg, public/og/<doc>.jpg, one per page of ../docs/, and
public/og/bots/<bot>.jpg, one per bot's page, with the bot's portrait.
Uses the home page's own paper layers and the site's font (Archivo, from node_modules).
Run it again after adding a doc or renaming one.
"""
import io
import pathlib
import re

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SITE = pathlib.Path(__file__).resolve().parent.parent
IMG = SITE / "public" / "img"
OUT = SITE / "public" / "og"
DOCS = SITE.parent / "docs"
W, H = 1200, 630
DAWN, MUTED, WINDOW = (242, 238, 230), (174, 182, 198), (255, 201, 92)
WOFF = SITE / "node_modules/@fontsource-variable/archivo/files/archivo-latin-wdth-normal.woff2"


def font(wdth, wght, size):
    f = TTFont(WOFF)
    f.flavor = None
    inst = instancer.instantiateVariableFont(f, {"wdth": wdth, "wght": wght})
    buf = io.BytesIO()
    inst.save(buf)
    buf.seek(0)
    return ImageFont.truetype(buf, size)


def cover(path, w, h, y_focus=0.5):
    im = Image.open(path).convert("RGBA")
    s = max(w / im.width, h / im.height)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x = (im.width - w) // 2
    y = round((im.height - h) * y_focus)
    return im.crop((x, y, x + w, y + h))


def plate(with_factory):
    bg = cover(IMG / "hero-0.webp", W, H)
    bg.alpha_composite(cover(IMG / "hero-1.webp", W, H, 0.25))
    if with_factory:
        fac = Image.open(IMG / "hero-2.webp").convert("RGBA")
        bb = fac.split()[3].getbbox()
        fac = fac.crop(bb)
        fw = 680
        fac = fac.resize((fw, round(fac.height * fw / fac.width)), Image.LANCZOS)
        bg.alpha_composite(fac, (W - fw + 70, H - fac.height + 10))
    # darken the left, where the text sits
    shade = Image.new("L", (W, H))
    d = ImageDraw.Draw(shade)
    for x in range(W):
        d.line([(x, 0), (x, H)], fill=max(0, int(170 * (1 - x / (W * 0.75)))))
    dark = Image.new("RGBA", (W, H), (20, 25, 37, 255))
    dark.putalpha(shade)
    bg.alpha_composite(dark)
    return bg


def wrap(draw, text, f, width):
    lines, line = [], ""
    for word in text.split():
        test = f"{line} {word}".strip()
        if draw.textlength(test, font=f) <= width or not line:
            line = test
        else:
            lines.append(line)
            line = word
    return lines + [line]


def brand(im, label):
    logo = Image.open(IMG.parent / "logo.webp").convert("RGBA").resize((64, 64), Image.LANCZOS)
    im.alpha_composite(logo, (64, 56))
    ImageDraw.Draw(im).text((144, 72), label, font=font(125, 750, 30), fill=DAWN)


def card(title, sub, out, with_factory, label="agentic-squad", size=76, width=700, avatar=None):
    im = plate(with_factory)
    if avatar:  # the bot's portrait, on the right, in a warm frame
        side = 430
        face = Image.open(avatar).convert("RGBA").resize((side, side), Image.LANCZOS)
        x, y = W - side - 64, (H - side) // 2
        ImageDraw.Draw(im).rounded_rectangle((x - 6, y - 6, x + side + 6, y + side + 6), 14, fill=WINDOW)
        mask = Image.new("L", (side, side))
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, side, side), 10, fill=255)
        im.paste(face, (x, y), mask)
    brand(im, label)
    d = ImageDraw.Draw(im)
    f = font(125, 800, size)
    lines = wrap(d, title, f, width)
    y = H - 110 - len(lines) * size * 1.02 - (60 if sub else 0)
    for line in lines:
        d.text((64, y), line, font=f, fill=DAWN)
        y += size * 1.02
    if sub:
        d.text((64, y + 22), sub, font=font(100, 500, 28), fill=MUTED)
    im.convert("RGB").save(out, quality=86, optimize=True, progressive=True)
    print(out.relative_to(SITE))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    card("A software factory that knows when to stop.",
         "Open source. Orca, Claude Code, Tailscale, GitHub.", OUT / "home.jpg", True)
    for md in sorted(DOCS.glob("*.md")):
        title = re.search(r"^#\s+(.+)$", md.read_text(), re.M).group(1).strip()
        card(title, "Docs", OUT / f"{md.stem}.jpg", False, size=96, width=1000)
    (OUT / "bots").mkdir(exist_ok=True)
    for md in sorted((DOCS / "bots").glob("*.md")):
        avatar = SITE.parent / "squad" / "bots" / md.stem / "avatar.png"
        size = 96   # long names (spec-review) shrink to stay clear of the portrait
        while size > 56 and ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(md.stem, font=font(125, 800, size)) > 580:
            size -= 4
        card(md.stem, "A bot of the squad", OUT / "bots" / f"{md.stem}.jpg", False, size=size, width=600, avatar=avatar)


if __name__ == "__main__":
    main()
