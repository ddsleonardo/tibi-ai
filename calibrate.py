"""
Dual-window calibration for the new chat layout.

Extracts a frame from near the end of the video, auto-detects the two chat
windows (Local Chat and Server Log + Loot), opens a browser for the user to
confirm or adjust, then saves the result.

Usage:
    python calibrate.py videos/new_layout.mp4
    # → output/new_layout/calibration.json
"""
import argparse
import http.server
import json
import os
import shutil
import tempfile
import threading
import webbrowser
from pathlib import Path

import cv2
import numpy as np

from ocr_template import BRIGHTNESS_THRESHOLD, GAME_LINE_STRIDE


# ── Frame extraction ────────────────────────────────────────────────────────────

def extract_frame(video_path: str) -> np.ndarray:
    """Return a frame at 2/3 of video duration."""
    cap = cv2.VideoCapture(video_path)
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * 2 / 3))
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


def auto_detect(frame: np.ndarray) -> dict:
    """Detect Local Chat and Server Log regions from the frame.

    Strategy:
    - The chat top border is a 2-pixel-thick horizontal line.  Toolbar/action-bar
      lines are 1px thick.  We find the first consecutive pair of rows with >70%
      fill in the bottom half of the frame — that is the chat border.
    - Vertical UI borders (sidebars and the window separator) appear as columns
      with ≥85% fill inside the chat area.  We find all such columns, group them
      into clusters, and use the two LARGEST inter-cluster gaps to identify the
      Local Chat interior (smaller) and Server Log interior (larger).  The cluster
      immediately before the second-largest gap is the window separator.

    Returns {local_chat: {x,y,w,h}, server_log: {x,y,w,h}}.
    """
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
    y_top    = y_border + 3
    y_bottom = fh - 3

    # ── 2. Find vertical borders and window bounds via top-2-gaps ─────────────
    chat_h   = y_bottom - y_top
    col_sums = bw[y_top:y_bottom, :].sum(axis=0) / 255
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
    separator   = clusters[idx2]      # cluster just before the Server Log interior
    right_outer = clusters[idx2 + 1]  # cluster just after the Server Log interior

    x_chat_left  = left_outer[-1] + 1   # pixel just inside left sidebar border
    x_chat_right = right_outer[0] - 1   # pixel just before right sidebar border
    x_sep_start  = separator[0]   - 1   # Local Chat ends here
    x_sep_end    = separator[-1]  + 1   # Server Log starts here

    # ── 3. Snap y to line grid ─────────────────────────────────────────────────
    lc_bw   = bw[y_top:y_bottom, x_chat_left:x_sep_start]
    y_first = y_top
    for dy in range(min(30, chat_h)):
        if lc_bw[dy].sum() / 255 > 3:
            y_first = y_top + dy
            break

    n_lines = (y_bottom - y_first) // GAME_LINE_STRIDE
    y_end   = y_first + n_lines * GAME_LINE_STRIDE

    return {
        "local_chat": {
            "x": x_chat_left,
            "y": y_first,
            "w": x_sep_start - x_chat_left,
            "h": y_end - y_first,
        },
        "server_log": {
            "x": x_sep_end,
            "y": y_first,
            "w": x_chat_right - x_sep_end,
            "h": y_end - y_first,
        },
    }


def _compute_line_start_phase(frame: np.ndarray, region: dict) -> int:
    """Find line_start_phase via mod-GAME_LINE_STRIDE analysis on the region crop.

    Averages lit pixels per phase index across all rows.  The two phases with
    near-zero averages are the 2-pixel gap between lines; the phase immediately
    after is where text lines begin.
    """
    r    = region
    crop = frame[r["y"]:r["y"]+r["h"], r["x"]:r["x"]+r["w"]]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 128, 255, cv2.THRESH_BINARY)

    lit_per_row  = (bw > 0).sum(axis=1)
    avg_by_phase = np.array(
        [lit_per_row[p::GAME_LINE_STRIDE].mean() for p in range(GAME_LINE_STRIDE)]
    )

    near_zero = [p for p in range(GAME_LINE_STRIDE) if avg_by_phase[p] < 1.0]
    if len(near_zero) >= 2:
        return int((max(near_zero) + 1) % GAME_LINE_STRIDE)

    # Fallback: use the two lowest phases
    sorted_phases = sorted(range(GAME_LINE_STRIDE), key=lambda p: avg_by_phase[p])
    return int((max(sorted_phases[:2]) + 1) % GAME_LINE_STRIDE)


def snap_to_grid(regions: dict, frame: np.ndarray) -> dict:
    """Re-snap y boundaries to the 13px text line grid after user adjustment."""
    bw = _binarize(frame)
    lc = regions["local_chat"]

    lc_bw   = bw[lc["y"] : lc["y"] + lc["h"], lc["x"] : lc["x"] + lc["w"]]
    y_first = lc["y"]
    for dy in range(min(30, lc["h"])):
        if lc_bw[dy].sum() / 255 > 3:
            y_first = lc["y"] + dy
            break

    n_lines   = (lc["y"] + lc["h"] - y_first) // GAME_LINE_STRIDE
    snapped_h = n_lines * GAME_LINE_STRIDE

    for key in ("local_chat", "server_log"):
        regions[key]["y"] = y_first
        regions[key]["h"] = snapped_h
    return regions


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

  document.getElementById('status').textContent =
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

function confirm_() {
  const data = {
    local_chat: { x: Math.round(lx   + CROP_X), y: Math.round(ty + CROP_Y), w: Math.round(lsep-lx),  h: Math.round(by-ty) },
    server_log: { x: Math.round(rsep + CROP_X), y: Math.round(ty + CROP_Y), w: Math.round(rx-rsep),  h: Math.round(by-ty) },
  };
  fetch('/save', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data) })
    .then(r => r.text())
    .then(t => {
      document.getElementById('status').textContent = t;
      document.getElementById('btn').textContent  = 'Saved!';
      document.getElementById('btn').disabled = true;
    });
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


def run_browser_ui(frame: np.ndarray, regions: dict, output_path: Path) -> None:
    """Serve the calibration UI, block until the user confirms, then save."""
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

    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._serve_file(html_file, "text/html")
            elif self.path == "/frame.png":
                self._serve_file(frame_file, "image/png")
            else:
                self.send_response(404); self.end_headers()

        def _serve_file(self, path, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            with open(path, "rb") as f:
                self.wfile.write(f.read())

        def do_POST(self):
            if self.path != "/save":
                self.send_response(404); self.end_headers(); return
            n = int(self.headers.get("Content-Length", 0))
            submitted = json.loads(self.rfile.read(n))
            snapped   = snap_to_grid(submitted, frame)
            # All regions share the same y/h alignment — compute phase once
            ref_region = snapped.get("local_chat") or next(iter(snapped.values()))
            phase = _compute_line_start_phase(frame, ref_region)
            for name in snapped:
                snapped[name]["line_start_phase"] = phase
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(snapped, indent=2))
            print(f"\nSaved to {output_path}:")
            print(json.dumps(snapped, indent=2))
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Calibration saved. You can close this tab.")
            done.set()

    srv = http.server.HTTPServer(("127.0.0.1", 8765), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    url = "http://localhost:8765/"
    print(f"Opening {url}  (adjust if needed, then click Confirm)")
    webbrowser.open(url)

    done.wait()
    srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)


# ── Empty-frame detection ───────────────────────────────────────────────────────

def find_bg_frames(
    video_path: str,
    regions: dict,
    search_seconds: float = 30,
) -> dict[str, tuple]:
    """Scan the first search_seconds of video for the cleanest empty chat frame.

    Checks every frame (not just changed ones) so that a cursor disappearing in a
    stable window doesn't get missed. The frame with the fewest bright pixels per
    region is returned — cursor pixels inflate the count, so the cursor-free empty
    frame wins over one where the cursor happens to be present.

    Returns {region_name: (crop_bgr, frame_num, timestamp, pixel_count)}.
    """
    cap          = cv2.VideoCapture(video_path)
    fps          = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    end_frame    = min(int(search_seconds * fps), total_frames)

    best:        dict[str, tuple] = {}
    best_scores: dict[str, float] = {name: float("inf") for name in regions}

    frame_num = 0
    while frame_num < end_frame:
        ret, frame = cap.read()
        if not ret:
            break

        for name, region in regions.items():
            r    = region
            crop = frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]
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


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Calibrate dual-chat window regions")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--find-bg", action="store_true",
                        help="Search for empty (cleared) chat frames and save as bg templates. "
                             "Requires calibration.json to already exist.")
    parser.add_argument("--search-bg-seconds", type=float, default=30,
                        help="How far into the video to search for an empty frame (default: 30s)")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path("output") / video_name

    cal_dir = output_dir / "_calibration"

    if args.find_bg:
        cal_path = cal_dir / "calibration.json"
        if not cal_path.exists():
            print(f"Error: {cal_path} not found. Run calibration first.")
            return
        regions = json.loads(cal_path.read_text())
        print(f"Searching first {args.search_bg_seconds:.0f}s for empty (cleared) frames ...")
        bg_results = find_bg_frames(args.video, regions, args.search_bg_seconds)
        for name, (crop, frame_num, ts, score) in bg_results.items():
            out_path = cal_dir / f"bg_{name}.png"
            cv2.imwrite(str(out_path), crop)
            print(f"  {name}: frame {frame_num} ({ts}), {int(score)} bright pixels → {out_path}")
        if not bg_results:
            print("  No frame changes found in search window.")
        return

    output_path = cal_dir / "calibration.json"

    print(f"Extracting calibration frame from {args.video} ...")
    frame = extract_frame(args.video)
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

    run_browser_ui(frame, regions, output_path)
    print(f"\nCalibration saved. Run with --find-bg to detect empty background frames.")


if __name__ == "__main__":
    main()
