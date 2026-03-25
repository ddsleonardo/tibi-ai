"""
Overlap heatmap diagnostic for the server log region.

For each "new" frame detected in the video, computes the similarity score
at every valid line-stride shift between the previous and current crop.
Saves:
  - overlap_scores.npy   raw score matrix (frames × shifts)
  - overlap_heatmap.png  heatmap (x=frame index, y=line shift, red=100%, blue=0%)

Usage:
    python overlap_heatmap.py <video_path> [--calibration calibration.json]
"""

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
import numpy as np

from extract_log import (
    crop_region,
    downscale_gray,
    frames_differ,
    load_calibration,
    format_timestamp,
)
from ocr_template import load_bg_template, GAME_LINE_STRIDE


def compute_all_overlap_scores(
    prev_gray: np.ndarray,
    curr_gray: np.ndarray,
    bg_gray: np.ndarray | None,
) -> list[tuple[int, float]]:
    """Return similarity score at every line-stride shift (no filtering)."""
    BG_DIFF_THRESH = 30
    BRIGHTNESS_THRESH = 80

    def binarize(g):
        if bg_gray is not None:
            fg = cv2.absdiff(g, bg_gray)
            fg[fg <= BG_DIFF_THRESH] = 0
            _, bw = cv2.threshold(fg, BRIGHTNESS_THRESH, 255, cv2.THRESH_BINARY)
        else:
            _, bw = cv2.threshold(g, BRIGHTNESS_THRESH, 255, cv2.THRESH_BINARY)
        return bw

    prev_bw = binarize(prev_gray)
    curr_bw = binarize(curr_gray)
    h = prev_bw.shape[0]

    results = []
    for shift in range(GAME_LINE_STRIDE, h, GAME_LINE_STRIDE):
        prev_slice = prev_bw[shift:, :]
        curr_slice = curr_bw[:h - shift, :]
        mask = (prev_slice > 0) | (curr_slice > 0)
        n = mask.sum()
        if n == 0:
            results.append((shift, 0.0))
            continue
        diff = cv2.absdiff(prev_slice, curr_slice)
        mean_diff = diff[mask].mean()
        similarity = 100.0 - (mean_diff / 255.0 * 100.0)
        results.append((shift, similarity))
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("video_path")
    parser.add_argument("--calibration", default="calibration.json")
    parser.add_argument("--diff-threshold", type=float, default=5.0)
    args = parser.parse_args()

    video_path = args.video_path
    output_dir = Path("output") / Path(video_path).stem
    output_dir.mkdir(parents=True, exist_ok=True)

    cal = load_calibration(args.calibration)
    log_region = cal["server_log"]

    bg = load_bg_template()
    bg_gray = cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Error: cannot open '{video_path}'")
        sys.exit(1)

    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    print(f"Video: {total_frames} frames @ {fps:.1f} fps ({total_frames/fps:.1f}s)")

    h_region = log_region["h"]
    max_shifts = (h_region // GAME_LINE_STRIDE) - 1  # number of valid shifts
    shift_labels = [(s + 1) for s in range(max_shifts)]  # in lines (1-indexed)

    # score_matrix[frame_idx][shift_idx] = similarity %
    score_matrix: list[list[float]] = []
    frame_indices: list[int] = []

    prev_crop_small = None
    prev_crop_gray = None
    frame_number = 0
    t0 = time.time()

    print("Scanning video...")
    while True:
        ret, frame = cap.read()
        if not ret:
            break

        crop = crop_region(frame, log_region)
        crop_small = downscale_gray(crop)

        if prev_crop_small is None or frames_differ(crop_small, prev_crop_small, args.diff_threshold):
            crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

            if prev_crop_gray is not None:
                scores = compute_all_overlap_scores(prev_crop_gray, crop_gray, bg_gray)
                row = [sim for _, sim in scores]
                # pad to max_shifts if needed
                while len(row) < max_shifts:
                    row.append(0.0)
                score_matrix.append(row[:max_shifts])
                frame_indices.append(frame_number)

            prev_crop_gray = crop_gray

        prev_crop_small = crop_small
        frame_number += 1

        if frame_number % 1000 == 0:
            elapsed = time.time() - t0
            print(f"  frame {frame_number}/{total_frames} ({elapsed:.1f}s)")

    cap.release()

    n_frames = len(score_matrix)
    print(f"Found {n_frames} 'new' frame transitions.")

    if n_frames == 0:
        print("No transitions found — nothing to plot.")
        sys.exit(0)

    mat = np.array(score_matrix).T  # shape: (max_shifts, n_frames)

    npy_path = output_dir / "overlap_scores.npy"
    np.save(npy_path, mat)
    print(f"Saved scores to {npy_path}")

    # ── Winner line (mirrors find_overlap algorithm) ──────────────────────────
    MIN_OVERLAP_SIMILARITY = 80.0
    OVERLAP_WITHIN_PCT = 2.0

    winners = []  # y-axis index (0-based row in mat), or None
    for col in range(n_frames):
        col_scores = mat[:, col]  # similarity at each shift for this frame
        valid = [(i, s) for i, s in enumerate(col_scores) if s > 0]
        if not valid:
            winners.append(None)
            continue
        best_idx, best_score = max(valid, key=lambda x: x[1])
        if best_score < MIN_OVERLAP_SIMILARITY:
            winners.append(None)
            continue
        qualifying = [i for i, s in valid if s >= best_score - OVERLAP_WITHIN_PCT]
        winners.append(min(qualifying))  # prefer smallest shift (most overlap)

    # ── Plot ──────────────────────────────────────────────────────────────────
    cmap = mcolors.LinearSegmentedColormap.from_list(
        "blue_red", ["#0000cc", "#ffffff", "#cc0000"]
    )

    fig, ax = plt.subplots(figsize=(max(12, n_frames // 10), 6))
    im = ax.imshow(
        mat,
        aspect="auto",
        origin="lower",
        cmap=cmap,
        vmin=0,
        vmax=100,
        interpolation="nearest",
    )

    # y-axis: line shifts
    y_ticks = list(range(0, max_shifts, max(1, max_shifts // 10)))
    ax.set_yticks(y_ticks)
    ax.set_yticklabels([f"{(t+1)}" for t in y_ticks])
    ax.set_ylabel("Y-shift (lines)")

    # x-axis: frame index
    x_step = max(1, n_frames // 20)
    ax.set_xticks(range(0, n_frames, x_step))
    ax.set_xticklabels(range(1, n_frames + 1, x_step), rotation=45, ha="right", fontsize=7)
    ax.set_xlabel("New frame index")

    # Winner line trace
    winner_x = [i for i, w in enumerate(winners) if w is not None]
    winner_y = [w for w in winners if w is not None]
    if winner_x:
        ax.plot(winner_x, winner_y, color="lime", linewidth=0.8, alpha=0.85,
                label="winning shift")
        ax.legend(loc="upper right", fontsize=8)

    ax.set_title("Overlap similarity heatmap (red=100%, blue=0%)")
    plt.colorbar(im, ax=ax, label="Similarity (%)")
    plt.tight_layout()

    plot_path = output_dir / "overlap_heatmap.png"
    plt.savefig(plot_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"Saved heatmap to {plot_path}")


if __name__ == "__main__":
    main()
