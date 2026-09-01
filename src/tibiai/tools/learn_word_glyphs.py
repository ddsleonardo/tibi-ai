"""
learn_word_glyphs.py — Auto-discover word glyphs from video frames.

Why this exists
---------------
The template-matching OCR in ocr.py works at two levels:
  • Word/phrase glyphs: large templates that match a whole phrase in one shot
    (fast, high-confidence, defined in font_template/words.json).
  • Character glyphs: 11-px wide templates for individual letters and digits.

Word glyphs are much faster to match than assembling the same phrase letter by
letter, and they prevent the character-level matcher from mis-reading individual
letters in common words. However, building them by hand is tedious.

This script automates the discovery step: it samples a small fraction of video
frames, runs character-level OCR on each line, and looks for "perfect runs" —
consecutive characters where every single character scored ≥ 0.9999 (i.e. a
near-exact pixel match). Such runs almost certainly represent real words or
phrases that appear frequently in the log, and are ideal candidates for word
glyphs.

The user reviews each candidate interactively: a preview PNG is saved to /tmp/
so the user can inspect the crop, then confirm or skip. Confirmed glyphs are
saved to font_template/words/ and registered in font_template/words.json.

Usage
-----
    python learn_word_glyphs.py videos/prison_minus3_pt1.mp4
    python learn_word_glyphs.py videos/prison_minus3_pt1.mp4 \\
        --sample-rate 0.001 --region server_log --min-run 3

The script requires calibration.json and a per-video background template to
already exist (produced by calibrate.py).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import cv2
import numpy as np

from tibiai.core import ocr as ocr_mod
from tibiai.paths import output_dir as output_dir_for
from tibiai.pipeline.frame_harvesting import (
    LineMap,
    load_bg_template,
    load_calibration,
    process_frame,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_filename(phrase: str) -> str:
    """Convert a phrase to a safe filename fragment.

    Replaces characters that are awkward in filenames:
      spaces → underscore
      colon  → 'colon'
      period → 'dot'
      ()/[]  → removed
    """
    name = phrase
    name = name.replace(" ", "_")
    name = name.replace(":", "colon")
    name = name.replace(".", "dot")
    name = re.sub(r"[()[\]/\\]", "", name)
    return name


def _existing_phrases(words_meta: Path) -> set[str]:
    """Return the set of phrases already registered in words.json."""
    if not words_meta.exists():
        return set()
    with open(words_meta) as f:
        return set(json.load(f).keys())


def _find_perfect_runs(
    tokens: list[tuple[int, int, str, float]],
    min_run: int,
) -> list[tuple[str, int, int]]:
    """Find runs of consecutive character tokens all scoring near 1.0.

    A "perfect run" is a maximal sequence of tokens where:
      • Every score ≥ PERFECT_SCORE_THRESHOLD (≈ 1.0).
      • No gap between adjacent tokens is ≥ MIN_SPACE_GAP (i.e. no word space).
      • The run has at least min_run characters.

    Returns a list of (phrase_text, x_start, x_end) tuples.

    Why require all scores == 1.0?
    --------------------------------
    A score of 1.0 from TM_CCOEFF_NORMED means the template matches the image
    region pixel-for-pixel. This only happens when the exact same glyph bitmap
    appears in the frame, which is guaranteed for Tibia's fixed bitmap font.
    Requiring this high bar means we only promote runs that are definitely
    correct text — not guesses.
    """
    if not tokens:
        return []

    runs = []
    run_start_idx = 0

    for i in range(len(tokens)):
        xs, xe, char, score = tokens[i]

        # Check whether this token can extend the current run.
        if i > 0:
            prev_xe = tokens[i - 1][1]
            gap = xs - prev_xe

            # A gap of ≥ MIN_SPACE_GAP means a word boundary: end the current
            # run and start a new one from this token (if score qualifies).
            if gap >= ocr_mod.MIN_SPACE_GAP or score < ocr_mod.PERFECT_SCORE_THRESHOLD:
                # Flush the current run.
                run_tokens = tokens[run_start_idx:i]
                if all(t[3] >= ocr_mod.PERFECT_SCORE_THRESHOLD for t in run_tokens):
                    phrase = "".join(t[2] for t in run_tokens)
                    if len(phrase) >= min_run:
                        runs.append((phrase, run_tokens[0][0], run_tokens[-1][1]))
                # Start a new run.
                run_start_idx = i

    # Flush the final run.
    run_tokens = tokens[run_start_idx:]
    if run_tokens and all(t[3] >= ocr_mod.PERFECT_SCORE_THRESHOLD for t in run_tokens):
        phrase = "".join(t[2] for t in run_tokens)
        if len(phrase) >= min_run:
            runs.append((phrase, run_tokens[0][0], run_tokens[-1][1]))

    # Strip leading/trailing punctuation tokens from each run so that e.g.
    # "poisoned." becomes "poisoned" and passes the alphanumeric filter.
    trimmed = []
    for phrase, xs, xe in runs:
        rtokens = [t for t in tokens if xs <= t[0] <= xe]
        while rtokens and not rtokens[0][2].isalnum():
            rtokens = rtokens[1:]
        while rtokens and not rtokens[-1][2].isalnum():
            rtokens = rtokens[:-1]
        if not rtokens:
            continue
        phrase = "".join(t[2] for t in rtokens)
        trimmed.append((phrase, rtokens[0][0], rtokens[-1][1]))
    return trimmed


def _save_glyph(
    phrase: str,
    x_start: int,
    x_end: int,
    line_strip: np.ndarray,
    words_meta: Path,
) -> None:
    """Save a confirmed word glyph PNG and register it in words.json.

    The crop is taken directly from the binarized line strip, so it represents
    the exact pixels that were matched — no re-reading from the video needed.

    Default padding values (3, 3) are assigned; the user can edit words.json
    afterwards if different padding is needed for a specific phrase.
    """
    safe_name = _safe_filename(phrase)
    out_dir   = words_meta.parent / "words"
    out_dir.mkdir(exist_ok=True)
    out_path  = out_dir / f"{safe_name}.png"

    # Crop the exact pixel region of the phrase from the binarized line.
    crop = line_strip[:, x_start : x_end + 1]
    cv2.imwrite(str(out_path), crop)

    # Append to words.json.
    with open(words_meta) as f:
        meta = json.load(f)

    meta[phrase] = {
        "file":           f"words/{safe_name}.png",
        "width":          crop.shape[1],
        "height":         crop.shape[0],
        "source":         "learn_word_glyphs",
        "auto_generated": True,
        "left_pad":       1,
        "right_pad":      1,
    }

    with open(words_meta, "w") as f:
        json.dump(meta, f, indent=2)

    print(f"  → Saved '{phrase}' to {out_path}")


# ---------------------------------------------------------------------------
# Non-interactive staging
# ---------------------------------------------------------------------------

def _save_candidates_non_interactive(
    candidates: dict[str, tuple[int, int, np.ndarray]],
    video_path: Path,
    words_meta: Path,
) -> None:
    """Save all candidates to output/<stem>/_word_glyphs/ and print sentinel.

    Called instead of the interactive prompt loop when --non-interactive is set.
    Saves numbered PNG crops (000.png, 001.png, …) and a candidates.json index.
    The web UI reads these, lets the user review, then POSTs approved phrases to
    the confirm endpoint which calls _save_glyph() for each.
    """
    out_dir = output_dir_for(video_path.stem) / "_word_glyphs"
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = []
    # Sort longest-phrase-first, matching the interactive ordering.
    for idx, (phrase, (xs, xe, line_strip)) in enumerate(
        sorted(candidates.items(), key=lambda kv: -len(kv[0]))
    ):
        filename = f"{idx:03d}.png"
        crop = line_strip[:, xs : xe + 1]
        cv2.imwrite(str(out_dir / filename), crop)
        manifest.append({"phrase": phrase, "file": filename})

    manifest_path = out_dir / "candidates.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False))

    print(f"  Saved {len(manifest)} candidate(s) to {out_dir}")
    print(json.dumps({"GLYPHS_DISCOVERED": True, "count": len(manifest)}))


# ---------------------------------------------------------------------------
# Main discovery loop
# ---------------------------------------------------------------------------

def discover(
    video_path: str,
    region_name: str,
    sample_rate: float,
    min_run: int,
    words_meta: Path,
    non_interactive: bool = False,
    frame_indices: list[int] | None = None,
) -> None:
    """Sample frames from a video, find perfect character runs, prompt user.

    For each sampled frame:
      1. Extract the log region crop.
      2. Subtract background and binarize.
      3. Detect line positions using the region's linemap.
      4. For each line, run character-only OCR (_ocr_line_raw_tokens).
      5. Find perfect runs in the token list.
      6. Collect all discovered phrases, deduplicating across frames.

    After scanning, present each new phrase to the user for confirmation.
    """
    video_path = Path(video_path)
    video_name = video_path.stem
    output_dir = output_dir_for(video_name)

    # Load calibration and linemap.
    cal_path = output_dir / "_calibration" / "calibration.json"
    if not cal_path.exists():
        print(f"ERROR: calibration not found at {cal_path}")
        sys.exit(1)
    cal    = load_calibration(str(cal_path))
    region = cal[region_name]

    linemap_path = output_dir / f"_frames_{region_name}" / "linemap.json"
    if not linemap_path.exists():
        print(f"ERROR: linemap not found at {linemap_path}")
        sys.exit(1)
    linemap = LineMap.from_dict(json.loads(linemap_path.read_text()))

    # Load per-video background template (preferred) or fall back to global.
    bg_path = output_dir / "_calibration" / f"bg_{region_name}.png"
    bg = load_bg_template(bg_path)
    if bg is None:
        bg = load_bg_template(ocr_mod.BG_TEMPLATE)
    if bg is None:
        print("WARNING: no background template found; OCR quality may be lower")

    # Load and prepare character glyphs (no word glyphs for discovery pass).
    glyphs = ocr_mod.prepare_glyphs()

    # Open video and determine which frames to sample.
    cap = cv2.VideoCapture(str(video_path))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if frame_indices is None:
        sample_every = max(1, int(1.0 / sample_rate))
        frame_indices = list(range(0, total_frames, sample_every))
        sampling_desc = f"sampling every {sample_every} frames → {len(frame_indices)} samples ({sample_rate:.3%})"
    else:
        sampling_desc = f"using {len(frame_indices)} explicit frame indices"

    print(f"Video : {video_path.name}  ({total_frames} frames)")
    print(f"Region: {region_name}  |  {sampling_desc}")
    print(f"Glyphs: {len(glyphs)} character glyphs loaded")
    print(f"Known word glyphs: {len(_existing_phrases(words_meta))} (will be skipped)")
    print()

    # Already-known phrases — skip these when reporting candidates.
    known = _existing_phrases(words_meta)

    # candidates[phrase] = (x_start, x_end, line_strip_crop)
    # We keep the first occurrence for display purposes.
    candidates: dict[str, tuple[int, int, np.ndarray]] = {}

    n_total    = len(frame_indices)
    n_empty    = 0   # frames with no readable content
    n_runs     = 0   # total perfect runs found (including duplicates)

    for i, frame_idx in enumerate(frame_indices):
        # Progress line — overwrite in place.
        pct = (i + 1) / n_total * 100
        print(
            f"\r  Scanning {i+1:>{len(str(n_total))}}/{n_total}  "
            f"({pct:5.1f}%)  "
            f"candidates so far: {len(candidates)}  "
            f"empty frames: {n_empty}",
            end="", flush=True,
        )

        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, full_frame = cap.read()
        if not ret:
            n_empty += 1
            continue

        # Crop the log region.
        r = region
        crop_bgr = full_frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]

        # Binarize using frame_harvesting's process_frame (bg subtract + threshold).
        if bg is not None:
            bw = process_frame(crop_bgr, bg)
        else:
            bw = ocr_mod.binarize_white(crop_bgr)

        frame_had_content = False

        # Iterate over each line in the region.
        for line_y in linemap.line_ys:
            line_strip = bw[line_y : line_y + ocr_mod.GLYPH_HEIGHT, :]
            tokens = ocr_mod._ocr_line_raw_tokens(line_strip, glyphs)
            if not tokens:
                continue

            frame_had_content = True
            perfect_runs = _find_perfect_runs(tokens, min_run)
            n_runs += len(perfect_runs)

            for phrase, xs, xe in perfect_runs:
                # Skip phrases containing special characters — these are almost
                # always OCR noise or punctuation fragments, not real words.
                if not re.match(r'^[A-Za-z0-9 ]+$', phrase):
                    continue
                # Skip pure numbers (digits only) — not useful as word glyphs.
                if re.match(r'^\d+$', phrase):
                    continue
                # Skip short phrases (3 chars or fewer) — too likely to false-match.
                if len(phrase) <= 3:
                    continue
                # Skip edge-adjacent runs that are likely incomplete words
                # (cut off at the left or right boundary of the visible region).
                strip_w = line_strip.shape[1]
                if xs < ocr_mod.GLYPH_HEIGHT or xe >= strip_w - ocr_mod.GLYPH_HEIGHT:
                    continue
                if phrase in known or phrase in candidates:
                    continue
                # Store the first occurrence as the display crop.
                candidates[phrase] = (xs, xe, line_strip.copy())

        if not frame_had_content:
            n_empty += 1

    cap.release()
    print()  # end progress line
    print()
    print("Scan complete.")
    print(f"  Frames sampled  : {n_total}")
    print(f"  Empty frames    : {n_empty}")
    print(f"  Perfect runs    : {n_runs} (including duplicates)")
    print(f"  New candidates  : {len(candidates)}")
    print()

    if not candidates:
        print("No new word glyph candidates found.")
        if non_interactive:
            import json as _json
            print(_json.dumps({"GLYPHS_DISCOVERED": True, "count": 0}))
        return

    if non_interactive:
        _save_candidates_non_interactive(candidates, video_path, words_meta)
        return

    print(f"Found {len(candidates)} candidate(s). Review each one:\n")
    print("  y = save as word glyph")
    print("  n = skip")
    print("  q = quit\n")

    for phrase, (xs, xe, line_strip) in sorted(candidates.items(), key=lambda kv: -len(kv[0])):
        crop = line_strip[:, xs : xe + 1]

        # Save a preview so the user can inspect it in VS Code or an image viewer.
        preview_path = Path("/tmp/wg_preview.png")
        # Scale up 4× vertically for easier viewing.
        preview = cv2.resize(
            crop,
            (crop.shape[1] * 4, crop.shape[0] * 4),
            interpolation=cv2.INTER_NEAREST,
        )
        cv2.imwrite(str(preview_path), preview)

        print(f"Phrase : '{phrase}'  ({crop.shape[1]}×{crop.shape[0]} px)")
        print(f"Preview: {preview_path}  (open in VS Code to inspect)")

        while True:
            choice = input("  Save? [y/n/q] ").strip().lower()
            if choice in ("y", "n", "q"):
                break
            print("  Please enter y, n, or q.")

        if choice == "q":
            print("Aborted.")
            return
        if choice == "y":
            _save_glyph(phrase, xs, xe, line_strip, words_meta)
        else:
            print(f"  Skipped '{phrase}'")
        print()

    print("Done.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Discover new word glyphs from a Tibia video by sampling frames.",
    )
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument(
        "--region",
        default="server_log",
        help="Log region to scan (default: server_log)",
    )
    parser.add_argument(
        "--sample-rate",
        type=float,
        default=0.001,
        metavar="RATE",
        help="Fraction of frames to sample, e.g. 0.001 = 0.1%% (default: 0.001)",
    )
    parser.add_argument(
        "--min-run",
        type=int,
        default=3,
        metavar="N",
        help="Minimum number of characters in a run to be a candidate (default: 3)",
    )
    parser.add_argument(
        "--words-meta",
        default=str(ocr_mod.WORDS_META),
        metavar="PATH",
        help="Path to words.json (default: font_template/words.json)",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Write candidates to output dir and exit without prompting (web UI mode)",
    )
    parser.add_argument(
        "--frame-indices",
        default=None,
        metavar="N,N,N",
        help="Comma-separated frame numbers to scan instead of using --sample-rate",
    )
    args = parser.parse_args()

    explicit = (
        [int(x) for x in args.frame_indices.split(",") if x.strip()]
        if args.frame_indices else None
    )

    discover(
        video_path=args.video,
        region_name=args.region,
        sample_rate=args.sample_rate,
        min_run=args.min_run,
        words_meta=Path(args.words_meta),
        non_interactive=args.non_interactive,
        frame_indices=explicit,
    )


if __name__ == "__main__":
    main()
