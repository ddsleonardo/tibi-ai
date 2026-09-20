# Recording a hunt

Everything downstream reads pixels. The OCR is exact — it matches the game's
own 11px bitmap font — but only if the recording still contains that font at
its original size, and only if the messages it needs are on screen long enough
to be captured. That is entirely down to how you set up the client and OBS.

Get these two screens right once and you can forget about them.

## 1. The game client

![Chat layout](images/chat-layout.png)

The pipeline reads two regions, so the chat area has to be split into two
panes — drag a second tab out to the right to get the split.

**① Local Chat, on the left.** This is where your spell words appear. Make the
pane wide enough that no spell line wraps: a wrapped line is a line the
template matcher cannot match, and it is silently dropped.

**② Loot, on the right — the read-only tab.** Turn on **Show Server Messages**
for this tab. One pane then carries both the damage log and the loot log,
which is what `tibiai ocr` expects.

**③ If you don't care about loot,** make Server Log the read-only tab instead.
Damage, healing and mana drain all still work, and there is nothing to
configure.

**④ Turn loot value highlighting off.** It prints item names in blue, and the
glyph matcher reads blue letters badly. Plain white loot lines read cleanly.

### Make the chat tall

The more lines visible at once, the more headroom you have. In the screenshot
the game runs at 2560×1440 with 40 lines showing.

That is not as generous as it sounds. One Hell's Core that hits 12 monsters and
kills them all produces up to 60 lines — damage, life drain, mana drain,
experience and loot. If more lines arrive between two frames than the window
can hold, the overflow is gone before it was ever drawn, and those hits never
reach `damage.csv`. `tibiai damage` lists every frame this happened on as it
runs, and flags those rows with a `skip` column in `damage.csv` and in the
damage browser.

### Clear both panes before you record

![Clear Window](images/clear-window.png)

**① Right-click each chat tab and pick Clear Window.** Both panes, every time,
as the last thing you do before hitting record.

**② Calibration needs a frame with nothing in it.** It scans the first 30
seconds and keeps the emptiest frame it finds as each region's background
plate, which every later frame is then subtracted against. A plate harvested
while a line of chat was still on screen leaves that line's pixels subtracted
out of the whole video — a permanent hole in the text, in exactly the region
the OCR is trying to read.

In the screenshot neither pane is clear yet: Local Chat still holds the
morning's conversation and the read-only pane still has the subarea and
mushroom messages. Recording from here gives calibration nothing clean to
work with.

## 2. OBS

![Resize output (source size)](images/obs-resize-output.png)

Capture the client with **Capture specific window** so the recording is not at
the mercy of what else is on your desktop.

Then right-click the source in the preview and pick **Resize output (source
size)**. OBS records at the captured window's native resolution from then on.
Any other output size resamples the 11px font, the glyph templates stop
matching, and the OCR returns nothing usable — this is the single most common
reason a recording produces an empty log.

Two more settings that matter:

- **Frame rate.** 60 FPS in the screenshot. Higher is better — the harvester
  only keeps frames where the chat changed, so a high frame rate costs disk
  during recording but buys you the log lines that a low one would skip.
- **Encoder.** Anything that does not smear text. Hardware H.264 at a high
  bitrate is fine; heavy compression is not, because the first thing a low
  bitrate throws away is exactly the thin bright strokes the matcher needs.

## 3. Check it worked

Record a minute or two, then calibrate:

```bash
uv run tibiai calibrate videos/hunt.mp4
```

Calibration opens a browser and shows you the two regions it found. If it
cannot find the chat windows, or the crops come back blurry, the recording
resolution is wrong — go back to step 2.

From there, [USAGE.md](USAGE.md) covers running the pipeline.

---

The annotated screenshots above are produced by
`scripts/annotate_docs_images.py` from raw captures kept in
`output/doc_sources/`.
