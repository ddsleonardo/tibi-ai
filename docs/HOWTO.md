# Recording a hunt

Everything downstream reads pixels. The OCR is exact — it matches the game's
own 11px bitmap font — but only if the recording still contains that font at
its original size, and only if the messages it needs are on screen long enough
to be captured. That is entirely down to how you set up the client and OBS, and how you start
the recording.

The first two screens you set up once and forget. The third is a habit.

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

## 3. Recording a video

![Clear Window](images/clear-window.png)

**① Start recording, then right-click each chat tab and pick Clear Window.**
Both panes. Clearing inside the recording is the reliable order, not a
technical requirement: anything that lands between clearing and hitting record
— a party message, the last kill's loot — puts text back before the first
frame is captured.

> If the chat window was already fully empty at the start of the recording, this action is not necessary.

**② Do it early.** `tibiai calibrate` scans the **first 30 seconds** by
default and keeps the emptiest frame it finds as each region's background
plate; every later frame is then subtracted against that plate. The two
regions are scanned independently, so they can settle on different frames —
both panes never have to be clear at the same moment.

So: record, clear both panes, then hunt.

### If you cleared late

The 30-second window is a default, not a rule. If the clear landed outside it, the user can adjust this later in the front end.

## 4. Check it worked

Stop after a minute or two and calibrate that test clip:

```bash
uv run tibiai calibrate videos/hunt.mp4
```

Calibration opens a browser and shows you the two regions it found. If it
cannot find the chat windows, or the crops come back blurry, the recording
resolution is wrong — go back to step 2.

It also prints the frame it chose per region and how many bright pixels that
frame still had:

```
bg_local_chat.png  ← frame 112 (00:01.87), 3513 bright pixels
bg_server_log.png  ← frame 1577 (00:26.28), 11491 bright pixels
```

That count never reaches zero — the panel's own stone texture crosses the
brightness threshold, and capturing it is the whole point of the plate. The
number is only worth reading next to a frame that still held text, which
scores an order of magnitude higher. The check that matters is to open
`output/<video>/_calibration/bg_<region>.png`: it should be bare panel and
nothing else.

From there, [USAGE.md](USAGE.md) covers running the pipeline.

---

The annotated screenshots above are produced by
`scripts/annotate_docs_images.py` from raw captures kept in
`output/doc_sources/`.
