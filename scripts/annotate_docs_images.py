"""Redraw the annotated screenshots used by docs/HOWTO.md.

Sources are raw screenshots, kept out of git under ``output/doc_sources/``:

* ``chat_frame.png``   -- a frame of a recording, e.g. from the web UI's
  ``/api/videos/<video>/frame/<n>`` endpoint.
* ``empty_chat_frame.png`` -- a frame with a chat tab's right-click menu open.
* ``obs_settings.png`` -- OBS with the source's right-click menu open.

Outputs go to ``docs/images/``. Run with the repo root as the working
directory: ``uv run python scripts/annotate_docs_images.py``.
"""

import math

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from tibiai import paths

SRC = paths.OUTPUT_ROOT / "doc_sources"
OUT = paths.REPO_ROOT / "docs" / "images"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf"

CYAN, AMBER, GREEN, PINK, GREY = (
    (79, 195, 247),
    (255, 183, 77),
    (129, 199, 132),
    (240, 98, 146),
    (170, 176, 186),
)
FILL = (14, 16, 20, 232)
TEXT = (238, 238, 240, 255)


def wrap(text, font, width):
    out, cur = [], ""
    for word in text.split():
        line = f"{cur} {word}".strip()
        if font.getlength(line) <= width:
            cur = line
        else:
            out.append(cur)
            cur = word
    return out + [cur]


class Canvas:
    """Draws onto a transparent overlay, flattened by `save`."""

    def __init__(self, image, title_px, body_px, num_px=0):
        self.im = image
        self.ov = Image.new("RGBA", image.size, (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.ov)
        self.f_title = ImageFont.truetype(FONT % "-Bold", title_px)
        self.f_body = ImageFont.truetype(FONT % "", body_px)
        self.f_num = ImageFont.truetype(FONT % "-Bold", num_px or title_px)
        self.lead = body_px + 7
        self.pad = max(12, body_px)

    def blur(self, xy, radius=9):
        self.im.paste(self.im.crop(xy).filter(ImageFilter.GaussianBlur(radius)), xy)

    def box(self, xy, color, width=4, radius=6):
        self.d.rounded_rectangle(xy, radius=radius, outline=color + (255,), width=width)

    def arrow(self, points, color, width=5, head=22):
        self.d.line(points, fill=color + (255,), width=width, joint="curve")
        (x0, y0), (x1, y1) = points[-2], points[-1]
        ang = math.atan2(y1 - y0, x1 - x0)
        for turn in (2.6, -2.6):
            self.d.line(
                [(x1, y1), (x1 + head * math.cos(ang + turn), y1 + head * math.sin(ang + turn))],
                fill=color + (255,),
                width=width,
            )

    def panel(self, xy, color, paras, title=None, num=None, width=4):
        x0, y0, x1, y1 = xy
        self.d.rounded_rectangle(xy, radius=12, fill=FILL, outline=color + (255,), width=width)
        y = y0 + self.pad
        if title:
            tx = x0 + self.pad
            if num:
                r = self.f_num.size + 12
                self.d.ellipse((tx, y, tx + r, y + r), fill=color + (255,))
                self.d.text((tx + r / 2, y + r / 2), num, font=self.f_num,
                            fill=(10, 10, 12, 255), anchor="mm")
                tx += r + 14
            self.d.text((tx, y + self.f_num.size / 2 + 6), title, font=self.f_title,
                        fill=color + (255,), anchor="lm")
            y += self.f_num.size + 26
        for para in paras:
            if not para:
                y += self.lead // 2
                continue
            for line in wrap(para, self.f_body, (x1 - self.pad) - (x0 + self.pad)):
                self.d.text((x0 + self.pad, y), line, font=self.f_body, fill=TEXT)
                y += self.lead
        return y + self.pad  # height actually consumed, for sanity-checking

    def save(self, name):
        flat = Image.alpha_composite(self.im.convert("RGBA"), self.ov).convert("RGB")
        flat.quantize(colors=256, dither=Image.FLOYDSTEINBERG).save(OUT / name, optimize=True)
        print(f"wrote {OUT / name}")


def chat_layout():
    """The in-game chat split: Local Chat on the left, Loot on the right."""
    c = Canvas(Image.open(SRC / "chat_frame.png").convert("RGB"), 26, 23, 30)
    c.blur((2212, 1056, 2386, 1212))  # VIP list -- real player names

    c.box((357, 890, 800, 1418), CYAN)            # Local Chat pane
    c.box((806, 890, 2192, 1418), AMBER)          # Loot pane
    c.box((470, 862, 558, 892), GREEN, width=3, radius=3)    # Server Log tab
    c.box((2118, 862, 2200, 892), AMBER, width=3, radius=3)  # Loot tab

    c.panel((780, 236, 1268, 502), GREEN, num="3", title="Don't care about loot?", paras=[
        "Then make Server Log the read-only tab instead. Damage only, nothing to tune.",
    ])
    c.panel((1316, 236, 1812, 502), PINK, num="4", title="Loot value highlighting", paras=[
        "Turn it OFF. It prints item names in blue, and the glyph matcher reads blue "
        "letters badly.",
    ])
    c.panel((780, 556, 1268, 758), CYAN, num="1", title="Local Chat", paras=[
        "Make it wide enough that no spell line wraps.",
    ])
    c.panel((1316, 556, 1812, 822), AMBER, num="2", title="Loot (the read-only tab)", paras=[
        "Enable Show Server Messages here so this one pane carries both the damage log "
        "and the loot log.",
    ])

    body = Canvas(c.im, 21, 21)   # smaller type for the free-floating note
    body.ov, body.d = c.ov, c.d
    body.panel((1656, 1120, 2174, 1408), GREY, paras=[
        "In this case, the game is at 2560x1440. 40 lines are visible in chat "
        "— the more the better.",
        "If the player casts Hell's Core, hits 12 monsters and kills them all, that's up "
        "to 60 lines: damage + life drain + mana drain + experience + loot.",
        "Full frame skips will lead to undetected damage instances.",
    ])

    c.arrow([(830, 790), (640, 950)], CYAN)
    c.arrow([(1500, 822), (1440, 950)], AMBER)
    c.arrow([(1816, 640), (2152, 856)], AMBER)
    c.arrow([(790, 440), (566, 856)], GREEN)
    c.save("chat-layout.png")


def clear_window():
    """Clearing both chat panes, so calibration finds an empty background frame."""
    c = Canvas(Image.open(SRC / "empty_chat_frame.png").convert("RGB"), 26, 23, 30)
    c.blur((2212, 1056, 2386, 1212))  # VIP list -- real player names

    c.box((428, 951, 624, 979), CYAN, width=3, radius=3)   # the Clear Window entry
    c.box((360, 1000, 798, 1416), PINK, width=3)            # Local Chat, still full
    c.box((808, 1238, 1542, 1416), PINK, width=3)          # read-only pane, still full

    c.panel((790, 470, 1300, 700), CYAN, num="1", title="Clear Window", paras=[
        "Right-click a chat tab and pick this, on both panes. Just after you hit "
        "record \u2014 not before.",
    ])
    c.panel((1350, 470, 1812, 760), PINK, num="2", title="Nothing may be left", paras=[
        "Calibration keeps the emptiest frame in the first 30 s as each region's "
        "background plate. Text still on screen is baked into that plate and "
        "subtracted out of every later frame.",
    ])

    c.arrow([(830, 700), (700, 890), (648, 965)], CYAN)
    c.arrow([(1420, 760), (1220, 1230)], PINK)
    c.save("clear-window.png")


def obs_resize_output():
    """OBS: record at the captured window's native resolution."""
    c = Canvas(Image.open(SRC / "obs_settings.png").convert("RGB"), 17, 15)
    c.panel((1112, 72, 1408, 296), CYAN, width=3, title="Resize output (source size)", paras=[
        "Right-click the source in the preview and pick this. OBS then records at the "
        "captured window's native resolution.",
        "",
        "Any other output size resamples the 11 px chat font, and the glyph matcher "
        "stops reading the text.",
    ])
    c.arrow([(1260, 72), (1260, 50), (376, 50)], CYAN, width=3, head=13)
    c.save("obs-resize-output.png")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    chat_layout()
    clear_window()
    obs_resize_output()
