"""
Dual-window calibration for the new chat layout.

Extracts a frame from near the end of the video, auto-detects the two chat
windows (Local Chat and Server Log + Loot), opens a browser for the user to
confirm or adjust, then saves the result.

After the user confirms regions, the script automatically:
  1. Seeks to the video midpoint and uses mod-13 analysis to locate exact line
     positions, then tightens y/h so the crop starts on the first text row and
     covers every line whose glyph rows fit (line_start_phase = 1).
  2. Saves linemap_<region>.png visualisations overlaid on that same frame.
  3. Scans the first --scan-seconds of the video for the emptiest frame per
     region and saves it as bg_<region>.png.

It also locates every titled sidebar panel (Skills, Hunt Analyser, backpacks ...)
and saves them to windows.json, with an overlay in windows.png.

With --auto the browser step is skipped whenever the chat borders are found in
the same place at several points of the video.

Usage:
    tibiai calibrate videos/<video>.mp4
    tibiai calibrate videos/<video>.mp4 --auto
    tibiai calibrate --new                        # every uncalibrated video
    tibiai calibrate videos/<video>.mp4 --rescan-bg   # redo bg only
"""

import argparse
import http.server
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from tibiai.core.ocr import (
    BRIGHTNESS_THRESHOLD,
    GAME_LINE_STRIDE,
    binarize_colored,
    binarize_white,
    ocr_line,
    prepare_glyphs,
)
from tibiai.core.windows import draw_windows, find_chat_regions, find_panels
from tibiai.paths import VIDEOS_DIR, calibration_path
from tibiai.webui.videos_meta import discover_videos

GLYPH_HEIGHT: int = 11   # pixel height of each text glyph (11px glyph + 2px gap = 13px stride)

# A chat window's horizontal rules are lit edge to edge; the densest row of text
# measured across a window is ~40% lit, so anything above this is structural.
FULL_ROW_FILL: float = 0.70
# Distance from the panel's bottom border up to the input box's top rule: 20px
# at 1440p, 16px at 1280p. 60px leaves room for a larger UI scale without
# reaching far enough up to swallow a text line.
INPUT_BOX_MAX_HEIGHT: int = 60
# Seconds to keep the calibration server up after the work finishes, so the
# page can show the final state before the process exits.
_STATUS_LINGER: float = 10.0
# Points of the video --auto compares. The layout must be the same at all of them.
AUTO_FRACTIONS: tuple[float, ...] = (1 / 3, 1 / 2, 2 / 3)


# ── Frame extraction ────────────────────────────────────────────────────────────

def extract_frame(video_path: str, fraction: float = 2 / 3) -> np.ndarray:
    """Return a frame at the given fraction of video duration."""
    cap = cv2.VideoCapture(video_path)
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * fraction))
    ret, frame = cap.read()
    cap.release()
    if not ret:
        raise RuntimeError(f"Could not read frame from {video_path}")
    return frame


# ── Auto-detection ─────────────────────────────────────────────────────────────

def _binarize(frame: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
    return bw


def _cluster(xs: list[int], gap: int = 5) -> list[list[int]]:
    """Group a sorted list of ints into clusters of adjacent values."""
    if not xs:
        return []
    groups = [[xs[0]]]
    for x in xs[1:]:
        if x - groups[-1][-1] <= gap:
            groups[-1].append(x)
        else:
            groups.append([x])
    return groups


def _find_text_area_bottom(
    bw: np.ndarray, x_left: int, x_right: int, y_top: int
) -> int | None:
    """Return the row where the chat *text* area ends, or None if undetectable.

    A chat panel closes with two full-width rules about 20 px apart::

        ... last text line ...
        ───────────────────  separator between the text area and the input box
        [ input box       ]
        ───────────────────  panel bottom border

    Both rules span the full window width; text never does (the densest text
    row measured is ~40% lit). So we take every row below ``y_top`` that is
    ``FULL_ROW_FILL`` lit across the chat span: the lowest is the panel border,
    and a second one within ``INPUT_BOX_MAX_HEIGHT`` above it is the separator
    we actually want. The returned row is exclusive — cropping to it stops on
    the last text row and leaves the rule itself out.

    When the panel border is the only rule found (a window whose input box is
    off-screen, say), that row is returned instead.
    """
    span  = bw[:, x_left:x_right]
    width = span.shape[1]
    if width <= 0:
        return None
    fill = span.sum(axis=1) / 255 / width

    # Skip the first few rows: the tab-bar rules sit just under y_top.
    first = y_top + 3 * GAME_LINE_STRIDE
    full_rows = [y for y in range(first, len(fill)) if fill[y] >= FULL_ROW_FILL]
    if not full_rows:
        return None

    y_panel = full_rows[-1]
    above   = [y for y in full_rows if y_panel - INPUT_BOX_MAX_HEIGHT <= y < y_panel]
    # Topmost, so a panel with extra chrome errs towards dropping a text line
    # rather than towards feeding input-box pixels to the OCR.
    return above[0] if above else y_panel


def auto_detect(frame: np.ndarray) -> dict:
    """Detect Local Chat and Server Log regions from the frame.

    The pane borders are matched exactly first (``windows.find_chat_regions``).
    What follows is the fallback for a chat drawn differently, such as in a
    rescaled recording, and its result needs checking by eye:

    - The chat top border is a 2-pixel-thick horizontal line.  Toolbar/action-bar
      lines are 1px thick.  We find the first consecutive pair of rows with >70%
      fill in the bottom half of the frame — that is the chat border.
    - Vertical UI borders (sidebars and the window separator) appear as columns
      with ≥85% fill inside the chat area.  We find all such columns, group them
      into clusters, and use the two LARGEST inter-cluster gaps to identify the
      Local Chat interior (smaller) and Server Log interior (larger).  The cluster
      immediately before the second-largest gap is the window separator.
    - Each interior ends at that window's scrollbar, not at its border: the
      cluster closing the gap is the scrollbar divider ~12px further in.
    - The text area stops above the chat input box, not at the panel border —
      see ``_find_text_area_bottom``; the separating rule itself is kept as the
      final gap row so the last text line gets a whole stride.

    Returns {local_chat: {x,y,w,h}, server_log: {x,y,w,h}}.
    """
    if (regions := find_chat_regions(frame)) is not None:
        return regions

    fh, fw = frame.shape[:2]
    bw = _binarize(frame)

    # ── 1. Find y_top via consecutive-pair detection ───────────────────────────
    # Restrict search to bottom half — top UI borders are single-pixel wide and
    # would otherwise score higher than the 2px chat border.
    search_start = fh // 2
    central_bw   = bw[search_start:, fw // 6 : fw * 5 // 6]
    central_w    = central_bw.shape[1]
    row_sums     = central_bw.sum(axis=1) / 255
    row_threshold = central_w * 0.70

    y_border = None
    for dy in range(len(row_sums) - 1):
        if row_sums[dy] >= row_threshold and row_sums[dy + 1] >= row_threshold:
            y_border = search_start + dy + 1   # use the lower of the two rows
            break
    if y_border is None:
        raise ValueError(
            "Could not detect horizontal chat top border (no consecutive high-sum "
            "row pair found in the bottom half of the frame)."
        )
    y_top = y_border + 3

    # ── 2. Find vertical borders and window bounds via top-2-gaps ─────────────
    # The vertical borders run the whole panel height, input box included, so a
    # rough bottom is good enough here; step 3 tightens it.
    y_rough_bottom = fh - 3
    chat_h   = y_rough_bottom - y_top
    col_sums = bw[y_top:y_rough_bottom, :].sum(axis=0) / 255
    col_threshold = chat_h * 0.85

    border_cols = sorted([x for x in range(50, fw - 50) if col_sums[x] >= col_threshold])
    clusters    = _cluster(border_cols)

    if len(clusters) < 3:
        raise ValueError(
            f"Expected ≥3 vertical border clusters in the chat area, found {len(clusters)}. "
            "Make sure both chat windows are fully visible at the calibration frame."
        )

    # Gaps between consecutive cluster edges: (gap_size, index_of_cluster_before_gap)
    gaps = sorted(
        [(clusters[i + 1][0] - clusters[i][-1], i) for i in range(len(clusters) - 1)],
        reverse=True,
    )
    # The two largest gaps are the chat window interiors (Local Chat and Server Log).
    idx1, idx2 = sorted([gaps[0][1], gaps[1][1]])
    left_outer  = clusters[idx1]      # cluster just before the Local Chat interior
    lc_close    = clusters[idx1 + 1]  # cluster just after  the Local Chat interior
    separator   = clusters[idx2]      # cluster just before the Server Log interior
    right_outer = clusters[idx2 + 1]  # cluster just after  the Server Log interior

    # Each interior is closed by its own scrollbar divider, ~12px inside the
    # window border, so take the cluster that ends the gap rather than the one
    # that starts the next. A window with nothing to scroll has no divider and
    # lc_close is then the separator itself, which is the edge we want anyway.
    x_chat_left  = left_outer[-1] + 1   # pixel just inside left sidebar border
    x_chat_right = right_outer[0] - 1   # pixel just before the Server Log scrollbar
    x_sep_start  = lc_close[0]    - 1   # pixel just before the Local Chat scrollbar
    x_sep_end    = separator[-1]  + 1   # Server Log starts here

    # ── 3. Drop the input box off the bottom ─────────────────────────────────
    y_bottom = _find_text_area_bottom(bw, x_chat_left, x_chat_right, y_top)
    if y_bottom is None:
        y_bottom = y_rough_bottom
    else:
        # Keep the rule row itself. It falls in the last line's *gap*, never in
        # a glyph band, so it is never read as text — and the spare row lets
        # tighten_to_lines close on a whole stride instead of clipping that
        # line's trailing gap, which is the margin the line map needs.
        y_bottom = min(y_bottom + 1, fh)

    return {
        "local_chat": {
            "x": x_chat_left,
            "y": y_top,
            "w": x_sep_start - x_chat_left,
            "h": y_bottom - y_top,
        },
        "server_log": {
            "x": x_sep_end,
            "y": y_top,
            "w": x_chat_right - x_sep_end,
            "h": y_bottom - y_top,
        },
    }


def auto_detect_video(video_path: str) -> dict:
    """Return the chat regions if they can be trusted without a human check.

    The borders must be found in at least two of the ``AUTO_FRACTIONS`` frames
    and agree wherever they are found. Raises ValueError otherwise.
    """
    found = [r for f in AUTO_FRACTIONS
             if (r := find_chat_regions(extract_frame(video_path, f))) is not None]
    if len(found) < 2:
        raise ValueError(f"chat borders found in only {len(found)} of {len(AUTO_FRACTIONS)} frames")
    if any(r != found[0] for r in found):
        raise ValueError("the chat windows move or resize during the video")
    return found[0]


# ── Line-based tightening ──────────────────────────────────────────────────────

def tighten_to_lines(region: dict, frame: np.ndarray) -> tuple[dict, list[int]]:
    """Use mod-GAME_LINE_STRIDE analysis to find where text lines actually land
    in the rough region crop, then return a tightened {y, h} and the resulting
    line_ys (always [1, 14, 27, ...] in the tightened crop).

    The height covers whole strides except possibly the last line, which keeps
    its glyph rows even when the region ends before its trailing gap row.

    frame must contain actual text in the region for reliable phase detection.
    Returns:
        tightened: dict with updated y and h (x and w are unchanged)
        line_ys:   list of line top-row offsets within the tightened crop
    """
    r    = region
    crop = frame[r["y"] : r["y"] + r["h"], r["x"] : r["x"] + r["w"]]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 128, 255, cv2.THRESH_BINARY)

    H = crop.shape[0]
    lit_per_row  = (bw > 0).sum(axis=1)
    avg_by_phase = np.array(
        [lit_per_row[p::GAME_LINE_STRIDE].mean() for p in range(GAME_LINE_STRIDE)]
    )

    near_zero = [p for p in range(GAME_LINE_STRIDE) if avg_by_phase[p] < 1.0]
    if len(near_zero) >= 2:
        phase = int((max(near_zero) + 1) % GAME_LINE_STRIDE)
    else:
        # Fallback: two lowest phases (may be inaccurate on frames with little text)
        sorted_phases = sorted(range(GAME_LINE_STRIDE), key=lambda p: avg_by_phase[p])
        phase = int((max(sorted_phases[:2]) + 1) % GAME_LINE_STRIDE)

    # Lines within the rough crop
    rough_line_ys = [y for y in range(H) if y % GAME_LINE_STRIDE == phase]
    n_lines = len(rough_line_ys)

    # Tighten: position the crop so there is exactly 1 gap row at the top
    # (before the first glyph) and 1 gap row at the bottom (after the last
    # glyph), with h = n_lines * GAME_LINE_STRIDE covering all strides exactly.
    # This gives line_start_phase = 1 (lines at rows 1, 14, 27, ...).
    # The rough crop from the browser always includes at least one gap row above
    # the first glyph (rough_line_ys[0] >= 1), so backing up by 1 is safe.
    offset = rough_line_ys[0] - 1   # rows to skip from top of rough crop
    new_y  = r["y"] + offset

    # Never grow past the user-submitted region: clamp n_lines so the tightened
    # h cannot exceed the rough h (after accounting for the top offset).
    #
    # A line is usable once its GLYPH_HEIGHT glyph rows fit — the trailing gap
    # row is not part of the text, and build_line_map applies exactly that rule
    # (`y + GLYPH_HEIGHT <= H`). The crop keeps one gap row on top, so line i
    # ends at row 1 + i*STRIDE + GLYPH_HEIGHT and n lines need n*STRIDE - 1
    # rows. Flooring to whole strides instead would drop a fully readable last
    # line whenever the region ends right after its glyphs — and that line is
    # the newest one, which frames_differ keys on, so every update would go
    # unnoticed until the following line pushed it up into view.
    max_h   = H - offset
    n_lines = min(n_lines, (max_h + 1) // GAME_LINE_STRIDE)
    new_h   = min(n_lines * GAME_LINE_STRIDE, max_h)

    tightened = dict(r)   # copy x, w, and any other keys
    tightened["y"] = new_y
    tightened["h"] = new_h
    tightened["line_start_phase"] = 1

    line_ys = [1 + i * GAME_LINE_STRIDE for i in range(n_lines)]
    return tightened, line_ys


def snap_to_border(region: dict) -> tuple[dict, list[int]]:
    """Like tighten_to_lines, for a region whose bottom row is the pane's own rule.

    The client stacks lines upwards from that rule, so the grid follows from
    the border alone and no text has to be on screen.
    """
    n_lines = region["h"] // GAME_LINE_STRIDE
    new_h   = n_lines * GAME_LINE_STRIDE
    snapped = {**region, "y": region["y"] + region["h"] - new_h, "h": new_h,
               "line_start_phase": 1}
    return snapped, [1 + i * GAME_LINE_STRIDE for i in range(n_lines)]


def save_linemap_vis(cal_dir: Path, regions: dict, frame: np.ndarray, line_ys: list[int]) -> None:
    """Save a linemap PNG per region: the frame crop with cyan lines marking
    the top and bottom pixel of each text row."""
    for name, region in regions.items():
        r    = region
        crop = frame[r["y"] : r["y"] + r["h"], r["x"] : r["x"] + r["w"]].copy()
        H    = crop.shape[0]
        for y in line_ys:
            if y < H:
                crop[y, :] = (0, 255, 255)           # cyan — line top
            bot = y + GLYPH_HEIGHT - 1
            if bot < H:
                crop[bot, :] = (0, 180, 180)          # dimmer cyan — line bottom
        out_path = cal_dir / f"linemap_{name}.png"
        cv2.imwrite(str(out_path), crop)
        print(f"  linemap_{name}.png  ({len(line_ys)} lines)")


# ── Background scanning ────────────────────────────────────────────────────────

def scan_video_for_bg(
    video_path: str,
    regions: dict,
    from_seconds: float = 0,
    to_seconds: float = 30,
    extend_seconds: float = 0,
) -> dict[str, tuple]:
    """Scan [from_seconds, to_seconds] for the emptiest frame per region.

    The frame with the fewest bright pixels wins — cursor pixels inflate the
    count, so the cursor-free empty frame beats one where the cursor happens
    to be visible.

    When ``extend_seconds`` > 0 and the base window did not yield a perfectly
    empty frame (0 bright pixels) for every region, the scan continues past
    ``to_seconds`` for up to ``extend_seconds`` more seconds (capped at the end
    of the video), stopping early as soon as a fully empty frame is found for
    all regions. This is useful when the first stretch of a video is never quiet
    enough to isolate a clean background.

    Returns {region_name: (crop_bgr, frame_num, timestamp, pixel_count)}.
    """
    cap          = cv2.VideoCapture(video_path)
    fps          = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    start_frame  = int(from_seconds * fps)
    base_end     = min(int(to_seconds * fps), total_frames)
    end_frame    = min(int((to_seconds + max(0, extend_seconds)) * fps), total_frames)

    best:        dict[str, tuple] = {}
    best_scores: dict[str, float] = {name: float("inf") for name in regions}

    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    frame_num = start_frame
    while frame_num < end_frame:
        # Once the base window is covered, stop the moment every region has a
        # perfectly empty frame — nothing in the extension can improve on that.
        if frame_num >= base_end and all(s <= 0 for s in best_scores.values()):
            break

        ret, frame = cap.read()
        if not ret:
            break

        for name, region in regions.items():
            r    = region
            crop = frame[r["y"] : r["y"] + r["h"], r["x"] : r["x"] + r["w"]]
            bw   = _binarize(crop)
            score = float(bw.sum() / 255)
            if score < best_scores[name]:
                best_scores[name] = score
                secs = frame_num / fps
                ts   = f"{int(secs // 60):02d}:{secs % 60:05.2f}"
                best[name] = (crop.copy(), frame_num, ts, score)

        frame_num += 1

    cap.release()
    return best


def count_text_lines(plate: np.ndarray) -> int:
    """Count the timestamped lines left in a background plate.

    Any text in the plate is subtracted from every frame, so chat lines drawn
    over it go missing. A usable plate has none.
    """
    glyphs = prepare_glyphs()
    count  = 0
    for y in range(1, plate.shape[0] - GLYPH_HEIGHT + 1, GAME_LINE_STRIDE):
        strip = plate[y : y + GLYPH_HEIGHT]
        count += any(re.match(r"\d\d:\d\d", ocr_line(to_bw(strip), glyphs)[0])
                     for to_bw in (binarize_white, binarize_colored))
    return count


# ── Browser UI ─────────────────────────────────────────────────────────────────
# Placeholders in HTML are __NAME__ tokens replaced via str.replace, avoiding
# conflicts between Python .format() and JavaScript curly braces.

_HTML = """\
<!DOCTYPE html>
<html>
<head>
<title>Calibrate chat windows</title>
<style>
  body { margin: 0; background: #111; display: flex; flex-direction: column;
         align-items: center; gap: 6px; padding: 8px; box-sizing: border-box; }
  h2   { color: #ddd; font-family: sans-serif; margin: 0; font-size: 16px; }
  p    { color: #999; font-family: sans-serif; font-size: 12px; margin: 0; }
  #wrap { position: relative; display: inline-block; user-select: none; }
  #img  { display: block; max-width: 98vw; max-height: 85vh; }
  canvas { position: absolute; top: 0; left: 0; pointer-events: none; }
  .handle  { position: absolute; z-index: 10; }
  .vline    { width: 2px; top: 0; cursor: ew-resize; }
  .vline-lc { background: rgba(80,180,255,0.9); }
  .vline-sl { background: rgba(80,240,130,0.9); }
  .hline    { height: 2px; left: 0; cursor: ns-resize; background: rgba(255,210,0,0.9); }
  .handle:hover { filter: brightness(1.5); }
  #controls { display: flex; gap: 14px; align-items: center; }
  button { padding: 10px 28px; font-size: 14px; background: #4CAF50;
           color: white; border: none; border-radius: 4px; cursor: pointer; }
  button:hover    { background: #45a049; }
  button:disabled { background: #555; cursor: default; }
  #status { color: #aaa; font-family: monospace; font-size: 11px; }
</style>
</head>
<body>
<h2>Calibrate chat windows</h2>
<p>Drag the handles to adjust.
   &nbsp;<span style="color:#50b4ff">Blue = Local Chat</span>
   &nbsp;<span style="color:#50f082">Green = Server Log</span></p>
<div id="wrap">
  <img id="img" src="/frame.png" />
  <canvas id="cv"></canvas>
  <div id="h-lx"   class="handle vline vline-lc" title="Local Chat left edge"></div>
  <div id="h-lsep" class="handle vline vline-lc" title="Local Chat right edge"></div>
  <div id="h-rsep" class="handle vline vline-sl" title="Server Log left edge"></div>
  <div id="h-rx"   class="handle vline vline-sl" title="Server Log right edge"></div>
  <div id="h-ty"   class="handle hline" title="Top edge"></div>
  <div id="h-by"   class="handle hline" title="Bottom edge"></div>
</div>
<div id="controls">
  <button id="btn" onclick="confirm_()">Confirm</button>
  <span id="status">—</span>
</div>
<script>
const OW = __ORIG_W__, OH = __ORIG_H__;
const CROP_X = __CROP_X__, CROP_Y = __CROP_Y__;
let lx = __LC_X__, lsep = __LSEP_X__, rsep = __RSEP_X__, rx = __RX__, ty = __TY__, by = __BY__;

const img = document.getElementById('img');
const cv  = document.getElementById('cv');
const ctx = cv.getContext('2d');
const sc  = () => img.clientWidth / OW;

function render() {
  const s = sc(), iw = img.clientWidth, ih = img.clientHeight;
  cv.width = iw; cv.height = ih;
  ctx.clearRect(0, 0, iw, ih);

  // Local Chat (blue)
  ctx.fillStyle = 'rgba(0,140,255,0.20)';
  ctx.fillRect(lx*s, ty*s, (lsep-lx)*s, (by-ty)*s);
  ctx.strokeStyle = 'rgba(80,180,255,0.9)'; ctx.lineWidth = 2;
  ctx.strokeRect(lx*s, ty*s, (lsep-lx)*s, (by-ty)*s);
  ctx.fillStyle = 'rgba(80,180,255,0.9)';
  ctx.font = 'bold 13px sans-serif';
  ctx.fillText('Local Chat', lx*s + 6, ty*s + 16);

  // Separator gap (dark overlay)
  ctx.fillStyle = 'rgba(0,0,0,0.40)';
  ctx.fillRect(lsep*s, ty*s, (rsep-lsep)*s, (by-ty)*s);

  // Server Log (green)
  ctx.fillStyle = 'rgba(0,210,80,0.16)';
  ctx.fillRect(rsep*s, ty*s, (rx-rsep)*s, (by-ty)*s);
  ctx.strokeStyle = 'rgba(80,240,130,0.9)'; ctx.lineWidth = 2;
  ctx.strokeRect(rsep*s, ty*s, (rx-rsep)*s, (by-ty)*s);
  ctx.fillStyle = 'rgba(80,240,130,0.9)';
  ctx.fillText('Server Log', rsep*s + 6, ty*s + 16);

  // Handles — left/top handles: leading edge sits at boundary (right/lower edge = limit)
  //          — right/bottom handles: trailing edge sits at boundary (left/upper edge = limit)
  const svL = (id, x) => { const e = document.getElementById(id); e.style.left = (x*s-2)+'px'; e.style.height = ih+'px'; };
  const svR = (id, x) => { const e = document.getElementById(id); e.style.left = (x*s)  +'px'; e.style.height = ih+'px'; };
  const shT = (id, y) => { const e = document.getElementById(id); e.style.top  = (y*s-2)+'px'; e.style.width  = iw+'px'; };
  const shB = (id, y) => { const e = document.getElementById(id); e.style.top  = (y*s)  +'px'; e.style.width  = iw+'px'; };
  svL('h-lx', lx); svR('h-lsep', lsep); svL('h-rsep', rsep); svR('h-rx', rx);
  shT('h-ty', ty); shB('h-by', by);

  if (!confirmed) document.getElementById('status').textContent =
    'LocalChat  x=' + Math.round(lx)   + '  w=' + Math.round(lsep-lx)  + '  |  ' +
    'sep='           + Math.round(rsep-lsep)                              + 'px  |  ' +
    'ServerLog  x=' + Math.round(rsep) + '  w=' + Math.round(rx-rsep)  + '  |  ' +
    'y=' + Math.round(ty) + '  h=' + Math.round(by-ty);
}

function drag(id, isV, get, set) {
  document.getElementById(id).addEventListener('mousedown', e => {
    e.preventDefault();
    const s = sc(), v0 = get(), start = isV ? e.clientX : e.clientY;
    const move = e => { set(v0 + (isV ? e.clientX - start : e.clientY - start) / s); render(); };
    const up   = () => { document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); };
    document.addEventListener('mousemove', move);
    document.addEventListener('mouseup', up);
  });
}

drag('h-lx',   true,  () => lx,   v => { lx   = Math.max(0,          Math.min(v, lsep - 20)); });
drag('h-lsep', true,  () => lsep, v => { lsep = Math.max(lx   + 20,  Math.min(v, rsep - 5));  });
drag('h-rsep', true,  () => rsep, v => { rsep = Math.max(lsep + 5,   Math.min(v, rx   - 20)); });
drag('h-rx',   true,  () => rx,   v => { rx   = Math.max(rsep + 20,  Math.min(v, OW));         });
drag('h-ty',   false, () => ty,   v => { ty   = Math.max(0,           Math.min(v, by   - 20)); });
drag('h-by',   false, () => by,   v => { by   = Math.max(ty   + 20,  Math.min(v, OH));         });

let confirmed = false;

// The work that follows Confirm (line map, then the background scan) runs in
// the CLI process, so the page has to ask how far along it is.
let pollMisses = 0;
function poll() {
  fetch('/status')
    .then(r => r.json())
    .then(s => {
      pollMisses = 0;
      document.getElementById('status').textContent = s.message;
      if (s.phase === 'done' || s.phase === 'error') {
        document.getElementById('btn').textContent = s.phase === 'done' ? 'Done' : 'Failed';
        document.getElementById('status').style.color = s.phase === 'done' ? '#50f082' : '#f87171';
        return;   // terminal — stop polling
      }
      setTimeout(poll, 500);
    })
    .catch(() => {
      // The server is torn down once the page has seen the final state, so a
      // few misses in a row means we missed it rather than that it is stuck.
      if (++pollMisses >= 5) {
        document.getElementById('status').textContent =
          'Lost contact with the calibration server — check the task log.';
        return;
      }
      setTimeout(poll, 1000);
    });
}

function confirm_() {
  const data = {
    local_chat: { x: Math.round(lx   + CROP_X), y: Math.round(ty + CROP_Y), w: Math.round(lsep-lx),  h: Math.round(by-ty) },
    server_log: { x: Math.round(rsep + CROP_X), y: Math.round(ty + CROP_Y), w: Math.round(rx-rsep),  h: Math.round(by-ty) },
  };
  confirmed = true;
  document.getElementById('btn').textContent = 'Working ...';
  document.getElementById('btn').disabled = true;
  fetch('/save', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data) })
    .then(() => poll());
}

img.onload = render;
if (img.complete) render();
window.addEventListener('resize', render);
</script>
</body>
</html>"""


def _make_html(regions: dict, crop_x: int, crop_y: int, cw: int, ch: int) -> str:
    """Build the calibration HTML with coordinates relative to the cropped frame."""
    lc = regions["local_chat"]
    sl = regions["server_log"]
    return (
        _HTML
        .replace("__ORIG_W__", str(cw))
        .replace("__ORIG_H__",  str(ch))
        .replace("__CROP_X__",  str(crop_x))
        .replace("__CROP_Y__",  str(crop_y))
        .replace("__LC_X__",    str(lc["x"] - crop_x))
        .replace("__LSEP_X__",  str(lc["x"] + lc["w"] - crop_x))
        .replace("__RSEP_X__",  str(sl["x"] - crop_x))
        .replace("__RX__",      str(sl["x"] + sl["w"] - crop_x))
        .replace("__TY__",      str(lc["y"] - crop_y))
        .replace("__BY__",      str(lc["y"] + lc["h"] - crop_y))
    )


# ── HTTP server ────────────────────────────────────────────────────────────────

_CROP_PAD = 50   # px of context shown outside the detected chat area


def run_browser_ui(
    frame: np.ndarray,
    regions: dict,
    output_path: Path,
    open_browser: bool = True,
    on_confirm: Callable[[], None] | None = None,
    port: int = 8765,
) -> None:
    """Serve the calibration UI, block until the user confirms, then save.

    ``on_confirm`` runs after the regions are written and *before* the server
    is torn down, so the page can poll ``/status`` and report the work as it
    happens instead of sitting on "please wait" forever.
    """
    fh, fw = frame.shape[:2]
    lc, sl = regions["local_chat"], regions["server_log"]

    # Crop to the chat area with padding so the user can see the surrounding UI.
    x0 = max(0, lc["x"] - _CROP_PAD)
    y0 = max(0, lc["y"] - _CROP_PAD)
    x1 = min(fw, sl["x"] + sl["w"] + _CROP_PAD)
    y1 = min(fh, lc["y"] + lc["h"] + _CROP_PAD)
    crop = frame[y0:y1, x0:x1]
    ch, cw = crop.shape[:2]

    tmp = tempfile.mkdtemp()
    frame_file = os.path.join(tmp, "frame.png")
    html_file  = os.path.join(tmp, "index.html")
    cv2.imwrite(frame_file, crop)
    with open(html_file, "w") as f:
        f.write(_make_html(regions, x0, y0, cw, ch))

    done = threading.Event()   # set when the user confirms
    seen = threading.Event()   # set once the page has read a terminal phase
    state = {"phase": "waiting", "message": "Waiting for you to confirm the regions ..."}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._serve_file(html_file, "text/html")
            elif self.path == "/frame.png":
                self._serve_file(frame_file, "image/png")
            elif self.path == "/status":
                now = dict(state)   # the work may finish while this is being sent
                payload = json.dumps(now).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                if now["phase"] in ("done", "error"):
                    seen.set()
            else:
                self.send_response(404)
                self.end_headers()

        def _serve_file(self, path, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            with open(path, "rb") as f:
                self.wfile.write(f.read())

        def do_POST(self):
            if self.path != "/save":
                self.send_response(404)
                self.end_headers()
                return
            n = int(self.headers.get("Content-Length", 0))
            submitted = json.loads(self.rfile.read(n))
            # Save rough regions as-is; tightening happens in main() after
            # the browser closes, using the video mid frame for line analysis.
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(submitted, indent=2))
            state.update(phase="working",
                         message="Regions saved - computing line map, please wait ...")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(state["message"].encode())
            done.set()

    srv = http.server.HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    url = f"http://localhost:{port}/"
    print(f"Calibration UI at {url}")
    if open_browser:
        webbrowser.open(url)

    done.wait()
    try:
        if on_confirm is not None:
            on_confirm()
    except Exception as exc:
        state.update(phase="error", message=f"Calibration failed: {exc}")
        raise
    else:
        state.update(phase="done", message="Done - calibration complete. You can close this tab.")
    finally:
        # Serve just long enough for the page to pick up the final phase. The
        # timeout keeps a closed tab from stranding the CLI.
        seen.wait(timeout=_STATUS_LINGER)
        srv.shutdown()
        srv.server_close()   # shutdown() only stops serving; the port stays bound
        shutil.rmtree(tmp, ignore_errors=True)


# ── Post-calibration processing ────────────────────────────────────────────────

def post_calibration(
    video_path: str, cal_path: Path, bg_from: float, bg_to: float, bg_extend: float = 0
) -> None:
    """After regions are confirmed in the browser, do the full post-processing:
      1. Seek to the video midpoint, find exact line positions, tighten regions.
      2. Save linemap visualisations.
      3. Scan first scan_seconds for background frames and save bg templates.
      4. Locate every sidebar panel and save windows.json + windows.png.
    """
    cal     = json.loads(cal_path.read_text())
    cal_dir = cal_path.parent

    # ── Step 1: tighten y/h from mid-frame line analysis ──────────────────────
    print("\nExtracting mid frame for line analysis ...")
    mid_frame = extract_frame(video_path, fraction=0.5)

    ref_name   = "local_chat" if "local_chat" in cal else next(iter(cal))
    ref_region = cal[ref_name]
    detected   = (find_chat_regions(mid_frame) or {}).get(ref_name)
    if detected and all(detected[k] == ref_region[k] for k in ("y", "h")):
        tightened, line_ys = snap_to_border(ref_region)
    else:   # adjusted by hand, or the borders were not recognised
        tightened, line_ys = tighten_to_lines(ref_region, mid_frame)
    n_lines = len(line_ys)
    print(f"  {n_lines} lines detected  →  y={tightened['y']}  h={tightened['h']}  "
          f"(line_start_phase=1: 1 gap row top + bottom)")

    # Apply tightened y/h + phase to all regions (x and w unchanged).
    for name in cal:
        cal[name]["y"]                = tightened["y"]
        cal[name]["h"]                = tightened["h"]
        cal[name]["line_start_phase"]  = 1
    cal_path.write_text(json.dumps(cal, indent=2))
    print(f"  Saved → {cal_path}")

    # ── Step 2: linemap visualisations ────────────────────────────────────────
    print("\nSaving linemap visualisations ...")
    save_linemap_vis(cal_dir, cal, mid_frame, line_ys)

    # ── Step 3: background scan ────────────────────────────────────────────────
    span = f"{bg_from:.0f}s–{bg_to:.0f}s"
    if bg_extend > 0:
        span += f" (extend up to +{bg_extend:.0f}s if not empty)"
    print(f"\nScanning {span} for background frames ...")
    bg_results = scan_video_for_bg(video_path, cal, bg_from, bg_to, bg_extend)
    warnings   = []
    for name, (crop, frame_num, ts, score) in bg_results.items():
        out_path = cal_dir / f"bg_{name}.png"
        cv2.imwrite(str(out_path), crop)
        print(f"  bg_{name}.png  ← frame {frame_num} ({ts}), {int(score)} bright pixels")
        if n_text := count_text_lines(crop):
            warnings.append(f"bg_{name}.png still holds {n_text} lines of text; "
                            "log lines drawn over them can be lost")

    # ── Step 4: every other window ────────────────────────────────────────────
    print("\nLocating game windows ...")
    panels = find_panels(mid_frame)
    if not panels:
        warnings.append("no sidebar panels found; the recording may be rescaled")
    for p in panels:
        print(f"  {p.title:<20} x={p.x}  y={p.y}  w={p.w}  h={p.h}")
    (cal_dir / "windows.json").write_text(json.dumps(
        {"windows": [p.as_dict() for p in panels], "warnings": warnings}, indent=2))
    cv2.imwrite(str(cal_dir / "windows.png"), draw_windows(mid_frame, panels, cal))
    for w in warnings:
        print(f"  Warning: {w}")


def calibrate_auto(video_path: str, cal_path: Path, *bg_args: float) -> None:
    """Calibrate without a browser. Raises ValueError if it needs a human."""
    regions = auto_detect_video(video_path)
    # Work next to the real directory and move the files over at the end, with
    # calibration.json last: an interrupted run must not look calibrated.
    partial = cal_path.parent.with_name("_calibration.partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    work_path = partial / cal_path.name
    work_path.write_text(json.dumps(regions, indent=2))
    try:
        post_calibration(video_path, work_path, *bg_args)
        cal_path.parent.mkdir(exist_ok=True)
        for f in sorted(partial.iterdir(), key=lambda f: f == work_path):
            f.replace(cal_path.parent / f.name)
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    print(f"  Calibrated → {cal_path.parent}")


def calibrate_interactive(
    video_path: str, cal_path: Path, open_browser: bool, *bg_args: float
) -> None:
    """Detect the regions and have the user confirm them in the browser."""
    print(f"Extracting calibration frame from {video_path} ...")
    frame = extract_frame(video_path)
    fh, fw = frame.shape[:2]
    print(f"  Frame size: {fw}×{fh}")

    print("Auto-detecting chat windows ...")
    try:
        regions = auto_detect(frame)
        lc, sl = regions["local_chat"], regions["server_log"]
        print(f"  Local Chat : x={lc['x']}  y={lc['y']}  w={lc['w']}  h={lc['h']}")
        print(f"  Server Log : x={sl['x']}  y={sl['y']}  w={sl['w']}  h={sl['h']}")
    except ValueError as e:
        print(f"  Auto-detection failed: {e}")
        print("  Falling back to full-frame halves — adjust in the browser.")
        mid = fw // 2
        y0  = fh // 2
        regions = {
            "local_chat": {"x": 0,   "y": y0, "w": mid,      "h": fh - y0},
            "server_log": {"x": mid, "y": y0, "w": fw - mid, "h": fh - y0},
        }

    run_browser_ui(
        frame, regions, cal_path,
        open_browser=open_browser,
        on_confirm=lambda: post_calibration(video_path, cal_path, *bg_args),
    )


def _run_auto(videos: list[Path], no_browser: bool, *bg_args: float) -> int:
    """Calibrate each video unattended, then ask about the ones that need it."""
    unsure = []
    for video in videos:
        print(f"\n=== {video.name} ===", flush=True)
        try:
            calibrate_auto(str(video), calibration_path(video), *bg_args)
        except (ValueError, RuntimeError) as exc:
            print(f"  Cannot calibrate automatically: {exc}")
            unsure.append(video)
    if no_browser:
        for video in unsure:
            print(f"Needs calibrating by hand: tibiai calibrate {video}")
        return 1 if unsure else 0
    for video in unsure:
        calibrate_interactive(str(video), calibration_path(video), True, *bg_args)
    return 0


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> int | None:
    parser = argparse.ArgumentParser(description="Calibrate dual-chat window regions")
    parser.add_argument("video", nargs="?", help="Path to the video file")
    parser.add_argument("--auto", action="store_true",
                        help="Skip the browser when the chat borders are found reliably. "
                             "Otherwise the browser opens as usual, or with --no-browser "
                             "the command fails.")
    parser.add_argument("--new", action="store_true",
                        help="Run --auto on every video in videos/ that has no calibration yet.")
    parser.add_argument("--rescan-bg", action="store_true",
                        help="Re-scan for background frames without re-opening the browser UI. "
                             "Requires calibration.json to already exist.")
    parser.add_argument("--no-browser", action="store_true",
                        help="Start the calibration HTTP server but do not open a browser tab "
                             "(used when the web UI embeds the page in an iframe).")
    parser.add_argument("--post-calibration", action="store_true",
                        help="Skip the browser UI; read existing calibration.json and run "
                             "post-calibration only (line-tighten + bg scan). Used by the web UI "
                             "after the user confirms regions via the inline canvas.")
    parser.add_argument("--bg-from", type=float, default=0, metavar="SECONDS",
                        help="Start of scan interval for background search (default: 0)")
    parser.add_argument("--bg-to", type=float, default=30, metavar="SECONDS",
                        help="End of scan interval for background search (default: 30s)")
    parser.add_argument("--bg-extend", type=float, default=0, metavar="SECONDS",
                        help="If the base scan window yields no perfectly empty frame, keep "
                             "scanning up to this many extra seconds past --bg-to, stopping early "
                             "once a fully empty frame is found (default: 0, disabled).")
    parser.add_argument("--bg-at", type=float, metavar="SECONDS",
                        help="Extract background from this exact timestamp (seconds) instead of "
                             "auto-scanning. Use --region to limit to one region. "
                             "Requires calibration.json to already exist.")
    parser.add_argument("--region", metavar="NAME",
                        help="Which region to update with --bg-at (e.g. server_log, local_chat). "
                             "Omit to update all regions.")
    args = parser.parse_args()

    bg_args = (args.bg_from, args.bg_to, args.bg_extend)
    if args.new == bool(args.video):
        parser.error("give either a video or --new")
    if args.new:
        videos = [VIDEOS_DIR / name for name in discover_videos()
                  if not calibration_path(name).exists()]
        print(f"{len(videos)} video(s) without a calibration.")
        return _run_auto(videos, args.no_browser, *bg_args)
    if args.auto:
        return _run_auto([Path(args.video)], args.no_browser, *bg_args)

    cal_path = calibration_path(args.video)
    cal_dir  = cal_path.parent

    if args.post_calibration:
        if not cal_path.exists():
            print(f"Error: {cal_path} not found. Confirm regions first.")
            sys.exit(1)
        print("Running post-calibration (line-tighten + bg scan) ...")
        post_calibration(args.video, cal_path, *bg_args)
        print("Done.")
        return

    if args.bg_at is not None:
        if not cal_path.exists():
            print(f"Error: {cal_path} not found. Run calibration first.")
            return
        cal = json.loads(cal_path.read_text())
        cap = cv2.VideoCapture(args.video)
        cap.set(cv2.CAP_PROP_POS_MSEC, args.bg_at * 1000)
        ret, frame = cap.read()
        cap.release()
        if not ret:
            print(f"Error: could not read frame at {args.bg_at}s")
            return
        regions_to_update = (
            {args.region: cal[args.region]} if args.region else cal
        )
        for name, region in regions_to_update.items():
            r = region
            crop = frame[r["y"] : r["y"] + r["h"], r["x"] : r["x"] + r["w"]]
            out_path = cal_dir / f"bg_{name}.png"
            cv2.imwrite(str(out_path), crop)
            score = float(_binarize(crop).sum() / 255)
            print(f"  bg_{name}.png  ← {args.bg_at}s, {int(score)} bright pixels")
        return

    if args.rescan_bg:
        if not cal_path.exists():
            print(f"Error: {cal_path} not found. Run calibration first.")
            return
        cal = json.loads(cal_path.read_text())
        span = f"{args.bg_from:.0f}s–{args.bg_to:.0f}s"
        if args.bg_extend > 0:
            span += f" (extend up to +{args.bg_extend:.0f}s if not empty)"
        print(f"Scanning {span} for background frames ...")
        bg_results = scan_video_for_bg(args.video, cal, args.bg_from, args.bg_to, args.bg_extend)
        for name, (crop, frame_num, ts, score) in bg_results.items():
            out_path = cal_dir / f"bg_{name}.png"
            cv2.imwrite(str(out_path), crop)
            print(f"  bg_{name}.png  ← frame {frame_num} ({ts}), {int(score)} bright pixels")
        return

    calibrate_interactive(args.video, cal_path, not args.no_browser, *bg_args)
    print("\nDone. You can now run frame_harvesting.py.")


if __name__ == "__main__":
    sys.exit(main())
