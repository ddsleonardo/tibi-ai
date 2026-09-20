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
Both panes. The order matters: the clear has to happen *inside* the recording,
because what calibration looks for is a frame of the video itself where the
chat regions are empty. Clearing before you hit record leaves no such frame —
the first thing the video shows is chat already filling up again.

**② Do it early.** `tibiai calibrate` scans the **first 30 seconds** by
default and keeps the emptiest frame it finds as each region's background
plate; every later frame is then subtracted against that plate. A plate
harvested while a line of chat was still on screen leaves that line's pixels
subtracted out of the whole video — a permanent hole in the text, in exactly
the region the OCR is trying to read.

So: record, clear both panes, then hunt.

### If you cleared late

The 30-second window is a default, not a rule. If the clear landed outside it,
point calibration at the right part of the video instead of re-recording:

```bash
# widen the scan window on a fresh calibration
uv run tibiai calibrate videos/hunt.mp4 --bg-to 90

# keep scanning past --bg-to, but only until a perfectly empty frame turns up
uv run tibiai calibrate videos/hunt.mp4 --bg-extend 120

# already calibrated? redo the plate alone
uv run tibiai calibrate videos/hunt.mp4 --rescan-bg --bg-to 90
```

If you know the second the chat went blank, name it and skip the search
entirely. This one needs an existing `calibration.json`, so it is a follow-up
rather than a first run — add `--region local_chat` to fix one region only:

```bash
uv run tibiai calibrate videos/hunt.mp4 --bg-at 74
```

## 4. Check it worked

Stop after a minute or two and calibrate that test clip:

```bash
uv run tibiai calibrate videos/hunt.mp4
```

Calibration opens a browser and shows you the two regions it found. If it
cannot find the chat windows, or the crops come back blurry, the recording
resolution is wrong — go back to step 2.

It also prints how many bright pixels the frame it chose still had:

```
bg_local_chat.png  ← frame 412 (00:06), 0 bright pixels
bg_server_log.png  ← frame 412 (00:06), 0 bright pixels
```

`0 bright pixels` is what you want. Anything else means it never saw both panes
empty — the clear was late, or missed a pane.

From there, [USAGE.md](USAGE.md) covers running the pipeline.

---

The annotated screenshots above are produced by
`scripts/annotate_docs_images.py` from raw captures kept in
`output/doc_sources/`.
