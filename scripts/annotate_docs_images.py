"""Redraw the annotated screenshots used by docs/HOWTO.md and docs/SHOWCASE.md.

Sources are raw screenshots, kept out of git under ``output/doc_sources/``:

* ``chat_frame.png``       -- a frame of a recording, e.g. from the web UI's
  ``/api/videos/<video>/frame/<n>`` endpoint.
* ``empty_chat_frame.png`` -- a frame with a chat tab's right-click menu open.
* ``obs_settings.png``     -- OBS with the source's right-click menu open.
* ``hunt_frame.jpg``       -- a frame of a fight, from the same endpoint, and
  ``hunt_local_chat.png`` and ``hunt_server_log.png``, the crops the pipeline
  made of it (``output/<video>/_crops_<region>/<frame>.png``).

Outputs go to ``docs/images/``. Run with the repo root as the working
directory: ``uv run python scripts/annotate_docs_images.py``.

Everything is drawn into an overlay rendered at ``SCALE``x and resampled down,
because ImageDraw has no antialiasing of its own -- at 1x the diagonals and
rounded corners come out as staircases.
"""

import math

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from tibiai import paths

SRC = paths.OUTPUT_ROOT / "doc_sources"
OUT = paths.REPO_ROOT / "docs" / "images"

UBUNTU = "/usr/share/fonts/truetype/ubuntu/Ubuntu-%s.ttf"
SCALE = 3

CYAN, AMBER, GREEN, PINK, GREY = (
    (86, 196, 247),
    (255, 183, 77),
    (126, 206, 130),
    (244, 108, 155),
    (176, 182, 192),
)
PANEL = (16, 18, 22, 243)
BODY = (228, 230, 234, 255)
SHADOW = (0, 0, 0, 165)


class Canvas:
    """An annotation overlay, drawn oversized and resampled down on save."""

    def __init__(self, image, body_px, title_px=None, scale=SCALE):
        self.im = image
        self.s = scale
        big = (image.width * scale, image.height * scale)
        self.shadow = Image.new("RGBA", big, (0, 0, 0, 0))
        self.layer = Image.new("RGBA", big, (0, 0, 0, 0))
        self.ds = ImageDraw.Draw(self.shadow)
        self.d = ImageDraw.Draw(self.layer)
        self._title_ratio = (title_px / body_px) if title_px else 1.22
        self._set_size(body_px)

    def _set_size(self, body_px):
        """Type scale for the next panel. Everything derives from the body size."""
        s = self.s
        self.body_px = body_px
        self.f_body = ImageFont.truetype(UBUNTU % "R", body_px * s)
        self.f_title = ImageFont.truetype(UBUNTU % "B", round(body_px * self._title_ratio) * s)
        self.f_num = ImageFont.truetype(UBUNTU % "B", round(body_px * 1.15) * s)
        self.lead = round(body_px * 1.42)
        self.pad = round(body_px * 1.15)

    # -- geometry helpers ---------------------------------------------------

    def _s(self, xy):
        return tuple(v * self.s for v in xy)

    def _wrap(self, text, width):
        out, cur = [], ""
        for word in text.split():
            line = f"{cur} {word}".strip()
            if self.f_body.getlength(line) <= width * self.s:
                cur = line
            else:
                out.append(cur)
                cur = word
        return out + [cur]

    def _flow(self, paras, inner):
        """Wrapped lines for `paras` at `inner` px wide, and their height."""
        lines, height = [], 0
        for para in paras:
            if not para:
                height += self.lead // 2
                lines.append(None)
                continue
            for line in self._wrap(para, inner):
                lines.append(line)
                height += self.lead
        return lines, height

    # -- primitives ---------------------------------------------------------

    def blur(self, xy, radius=9):
        self.im.paste(self.im.crop(xy).filter(ImageFilter.GaussianBlur(radius)), xy)

    def box(self, xy, color, width=3, radius=8):
        self.d.rounded_rectangle(self._s(xy), radius=radius * self.s,
                                 outline=color + (255,), width=width * self.s)

    def arrow(self, points, color, width=5, head=26):
        """A haloed polyline with a filled arrowhead on the last point."""
        s = self.s
        pts = [(x * s, y * s) for x, y in points]
        tip = pts[-1]
        ang = math.atan2(tip[1] - pts[-2][1], tip[0] - pts[-2][0])
        base = (tip[0] - head * s * math.cos(ang), tip[1] - head * s * math.sin(ang))
        half = head * s * 0.44
        perp = (-math.sin(ang), math.cos(ang))
        wedge = [tip,
                 (base[0] + half * perp[0], base[1] + half * perp[1]),
                 (base[0] - half * perp[0], base[1] - half * perp[1])]
        shaft = pts[:-1] + [base]

        # Dark halo first, so the arrow stays legible over busy game art.
        halo = max(2, round(width * 0.6))
        for fill, grow in (((8, 10, 14, 215), halo), (color + (255,), 0)):
            self.d.line(shaft, fill=fill, width=(width + grow) * s, joint="curve")
            for x, y in shaft:  # round the caps and joints
                r = (width + grow) * s / 2
                self.d.ellipse((x - r, y - r, x + r, y + r), fill=fill)
            grown = wedge if not grow else [
                (tip[0] + grow * s * math.cos(ang), tip[1] + grow * s * math.sin(ang)),
                (wedge[1][0] + grow * s * perp[0] * 1.4, wedge[1][1] + grow * s * perp[1] * 1.4),
                (wedge[2][0] - grow * s * perp[0] * 1.4, wedge[2][1] - grow * s * perp[1] * 1.4)]
            self.d.polygon(grown, fill=fill)

    def panel(self, xy, color, paras, title=None, num=None, anchor="top", size=None):
        """A text panel. `xy` is (x0, y0, x1, y1); the y it is anchored to is
        kept and the other is derived from the content, so rewording a callout
        never leaves dead space or overflows the box."""
        if size:
            self._set_size(size)
        x0, y0, x1, y1 = xy
        s, pad = self.s, self.pad
        inner = (x1 - pad) - (x0 + pad)
        badge = round(self.body_px * 1.9)
        head_h = badge + round(self.body_px * 1.1) if title else 0
        lines, text_h = self._flow(paras, inner)
        height = pad + head_h + text_h + pad
        if anchor == "bottom":
            y0 = y1 - height
        else:
            y1 = y0 + height

        self.ds.rounded_rectangle(self._s((x0, y0 + 9, x1, y1 + 9)),
                                  radius=14 * s, fill=SHADOW)
        self.d.rounded_rectangle(self._s((x0, y0, x1, y1)), radius=14 * s,
                                 fill=PANEL, outline=color + (255,), width=3 * s)

        y = (y0 + pad) * s
        if title:
            tx = (x0 + pad) * s
            if num:
                self.d.ellipse((tx, y, tx + badge * s, y + badge * s), fill=color + (255,))
                self.d.text((tx + badge * s / 2, y + badge * s / 2 + s), num,
                            font=self.f_num, fill=(12, 14, 18, 255), anchor="mm")
                tx += (badge + round(self.body_px * 0.62)) * s
            self.d.text((tx, y + badge * s / 2), title, font=self.f_title,
                        fill=color + (255,), anchor="lm")
            y += badge * s
            rule = y + round(self.body_px * 0.5) * s
            self.d.line([((x0 + pad) * s, rule), ((x1 - pad) * s, rule)],
                        fill=color + (70,), width=max(1, s))
            y += round(self.body_px * 1.1) * s

        for line in lines:
            if line is None:
                y += self.lead * s // 2
                continue
            self.d.text(((x0 + pad) * s, y), line, font=self.f_body, fill=BODY)
            y += self.lead * s
        return y0, y1

    def save(self, name):
        shadow = self.shadow.filter(ImageFilter.GaussianBlur(7 * self.s))
        out = self.im.convert("RGBA")
        for big in (shadow, self.layer):
            out = Image.alpha_composite(out, big.resize(self.im.size, Image.LANCZOS))
        out.convert("RGB").save(OUT / name, optimize=True, quality=82)  # quality: JPEG only
        print(f"wrote {OUT / name}  ({(OUT / name).stat().st_size / 1e6:.1f} MB)")


def chat_layout():
    """The in-game chat split: Local Chat on the left, Loot on the right."""
    c = Canvas(Image.open(SRC / "chat_frame.png").convert("RGB"), body_px=26)
    c.blur((2212, 1056, 2386, 1212))  # VIP list -- real player names

    c.box((357, 890, 800, 1418), CYAN)            # Local Chat pane
    c.box((806, 890, 2192, 1418), AMBER)          # Loot pane
    c.box((468, 860, 560, 894), GREEN, radius=4)  # Server Log tab
    c.box((2116, 860, 2202, 894), AMBER, radius=4)  # Loot tab

    c.panel((780, 236, 1268, 0), GREEN, num="3", title="Don't care about loot?", paras=[
        "Then make Server Log the read-only tab instead. Damage only, nothing to tune.",
    ])
    c.panel((1316, 236, 1812, 0), PINK, num="4", title="Loot value highlighting", paras=[
        "Turn it OFF. It prints item names in blue, and the glyph matcher reads blue "
        "letters badly.",
    ])
    c.panel((780, 560, 1268, 0), CYAN, num="1", title="Local Chat", paras=[
        "Make it wide enough that no spell line wraps.",
    ])
    c.panel((1316, 560, 1812, 0), AMBER, num="2", title="Loot (the read-only tab)", paras=[
        "Enable Show Server Messages here so this one pane carries both the damage log "
        "and the loot log.",
    ])
    c.panel((1648, 0, 2178, 1404), GREY, size=21, anchor="bottom", paras=[
        "In this case, the game is at 2560x1440. 40 lines are visible in chat "
        "— the more the better.",
        "If the player casts Hell's Core, hits 12 monsters and kills them all, that's up "
        "to 60 lines: damage + life drain + mana drain + experience + loot.",
        "Full frame skips will lead to undetected damage instances.",
    ])

    c.arrow([(828, 790), (648, 952)], CYAN)
    c.arrow([(1498, 826), (1438, 952)], AMBER)
    c.arrow([(1818, 650), (2150, 848)], AMBER)
    c.arrow([(788, 500), (566, 848)], GREEN)
    c.save("chat-layout.png")


def clear_window():
    """Clearing both chat panes, so calibration finds an empty background frame."""
    c = Canvas(Image.open(SRC / "empty_chat_frame.png").convert("RGB"), body_px=26)
    c.blur((2212, 1056, 2386, 1212))  # VIP list -- real player names

    c.box((426, 949, 626, 981), CYAN, radius=4)  # the Clear Window entry
    c.box((358, 1000, 800, 1418), PINK)          # Local Chat, still full
    c.box((806, 1236, 1544, 1418), PINK)         # read-only pane, still full

    c.panel((790, 470, 1300, 0), CYAN, num="1", title="Clear Window", paras=[
        "First thing to do after starting the recording.",
    ])
    c.panel((1350, 470, 1812, 0), PINK, num="2", title="Nothing may be left", paras=[
        "If we do not have a frame with a fully clear chat, the extraction fails.",
    ])

    c.arrow([(828, 690), (700, 872), (654, 962)], CYAN)
    c.arrow([(1418, 700), (1222, 1224)], PINK)
    c.save("clear-window.png")


def obs_resize_output():
    """OBS: record at the captured window's native resolution."""
    c = Canvas(Image.open(SRC / "obs_settings.png").convert("RGB"), body_px=15)
    c.panel((1112, 72, 1408, 0), CYAN, title="Resize output (source size)", paras=[
        "Right-click the source in the preview and pick this. OBS then records at the "
        "captured window's native resolution.",
        "",
        "Any other output size resamples the 11 px chat font, and the glyph matcher "
        "stops reading the text.",
    ])
    c.arrow([(1260, 72), (1260, 50), (380, 50)], CYAN, width=3, head=15)
    c.save("obs-resize-output.png")


def frame_to_lines():
    """One frame of a fight: the two panes that get read, and their new lines."""
    frame = Image.open(SRC / "hunt_frame.jpg").convert("RGB")
    chat, log = (357, 896, 799, 1416), (817, 896, 2189, 1416)  # its calibration.json
    dimmed = ImageEnhance.Brightness(frame).enhance(0.45)
    for pane in (chat, log):
        dimmed.paste(frame.crop(pane), pane)

    c = Canvas(dimmed, body_px=40)
    c.blur((2212, 1172, 2386, 1302))  # VIP list -- real player names

    c.box((351, 890, 805, 1422), CYAN, width=6)
    c.box((811, 890, 2195, 1422), AMBER, width=6)
    _, bottom = c.panel((357, 540, 1057, 0), CYAN, num="1", title="Local Chat", paras=[
        "Who cast which spell.",
    ])
    c.panel((1240, 540, 2189, 0), AMBER, num="2", title="Server Log", paras=[
        "What happened: damage, healing, kills, loot.",
    ])
    c.arrow([(580, bottom), (580, 884)], CYAN, width=9, head=42)
    c.arrow([(1640, bottom), (1640, 884)], AMBER, width=9, head=42)
    c.save("frame-panes.jpg")

    # The crops at double size, with the lines behind the example row outlined.
    for source, name, width, row, color in (
        ("hunt_local_chat.png", "local-chat-lines.png", 442, 0, CYAN),
        ("hunt_server_log.png", "server-log-lines.png", 800, 3, AMBER),
    ):
        crop = Image.open(SRC / source).convert("RGB")
        crop = crop.crop((0, 0, width, crop.height))
        crop = crop.resize((crop.width * 2, crop.height * 2), Image.NEAREST)
        c = Canvas(crop, body_px=20)
        c.box((1, row * 26, crop.width - 2, row * 26 + 25), color, width=2, radius=3)
        c.save(name)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    chat_layout()
    clear_window()
    obs_resize_output()
    frame_to_lines()
