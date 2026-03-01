"""
Test overlap detection between two consecutive server log snapshots.

For each possible vertical shift (1px to full height), computes the
mean absolute difference of the overlapping region. Outputs:
  - A plot of similarity vs shift (overlap_plot.png)
  - The best-match overlay image (overlap_best.png)

Usage:
    python overlap_test.py <frame_a.png> <frame_b.png>
"""

import sys

import cv2
import numpy as np


def binarize(img):
    """Apply OTSU binarization to a grayscale image."""
    _, binary = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return binary


def main():
    if len(sys.argv) < 3:
        print("Usage: python overlap_test.py <frame_a.png> <frame_b.png> [--binarize]")
        sys.exit(1)

    use_binarize = "--binarize" in sys.argv

    img_a = cv2.imread(sys.argv[1], cv2.IMREAD_GRAYSCALE)
    img_b = cv2.imread(sys.argv[2], cv2.IMREAD_GRAYSCALE)

    if img_a is None or img_b is None:
        print("Error: could not read one of the images")
        sys.exit(1)

    if use_binarize:
        img_a = binarize(img_a)
        img_b = binarize(img_b)
        print("Mode: binarized (OTSU)")
    else:
        print("Mode: grayscale")

    h, w = img_a.shape
    print(f"Image size: {w}x{h}")

    # For each shift, compare: bottom of A with top of B
    # shift=1 means 1px overlap, shift=h-1 means almost full overlap
    shifts = []
    scores = []

    edge = 5  # ignore shifts within 5px of either edge
    for shift in range(edge, h - edge):
        # If B scrolled up by `shift` pixels relative to A:
        # The bottom (h-shift) rows of A should match the top (h-shift) rows of B
        a_slice = img_a[shift:, :]    # bottom part of A
        b_slice = img_b[:h - shift, :]  # top part of B

        diff = cv2.absdiff(a_slice, b_slice)
        mean_diff = np.mean(diff)
        similarity = 100.0 - (mean_diff / 255.0 * 100.0)

        shifts.append(shift)
        scores.append(similarity)

    # Find best
    best_idx = np.argmax(scores)
    best_shift = shifts[best_idx]
    best_score = scores[best_idx]

    print(f"Best shift: {best_shift}px (similarity: {best_score:.2f}%)")

    # Also show top 5
    top_indices = np.argsort(scores)[-5:][::-1]
    print("\nTop 5 shifts:")
    for i in top_indices:
        print(f"  shift={shifts[i]:3d}px  similarity={scores[i]:.2f}%")

    # Save plot as image (no matplotlib needed)
    plot_h, plot_w = 400, 800
    plot = np.ones((plot_h, plot_w, 3), dtype=np.uint8) * 255

    # Scale data to plot dimensions
    margin = 40
    pw = plot_w - 2 * margin
    ph = plot_h - 2 * margin

    min_score = min(scores)
    max_score = max(scores)
    score_range = max_score - min_score if max_score != min_score else 1

    # Draw axes
    cv2.line(plot, (margin, margin), (margin, plot_h - margin), (0, 0, 0), 1)
    cv2.line(plot, (margin, plot_h - margin), (plot_w - margin, plot_h - margin), (0, 0, 0), 1)

    # Plot the curve
    points = []
    for i, (s, sc) in enumerate(zip(shifts, scores)):
        x = margin + int(i / len(shifts) * pw)
        y = plot_h - margin - int((sc - min_score) / score_range * ph)
        points.append((x, y))

    for i in range(len(points) - 1):
        cv2.line(plot, points[i], points[i + 1], (200, 100, 0), 1)

    # Mark best point
    bx, by = points[best_idx]
    cv2.circle(plot, (bx, by), 5, (0, 0, 255), -1)
    cv2.putText(plot, f"shift={best_shift}px ({best_score:.1f}%)",
                (bx + 8, by - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)

    # Axis labels
    cv2.putText(plot, "Shift (px)", (plot_w // 2 - 30, plot_h - 5),
                cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 0), 1)
    cv2.putText(plot, f"{shifts[0]}", (margin - 5, plot_h - margin + 15),
                cv2.FONT_HERSHEY_SIMPLEX, 0.3, (0, 0, 0), 1)
    cv2.putText(plot, f"{shifts[-1]}", (plot_w - margin - 15, plot_h - margin + 15),
                cv2.FONT_HERSHEY_SIMPLEX, 0.3, (0, 0, 0), 1)
    cv2.putText(plot, f"{max_score:.1f}%", (2, margin + 5),
                cv2.FONT_HERSHEY_SIMPLEX, 0.3, (0, 0, 0), 1)
    cv2.putText(plot, f"{min_score:.1f}%", (2, plot_h - margin),
                cv2.FONT_HERSHEY_SIMPLEX, 0.3, (0, 0, 0), 1)

    cv2.imwrite("overlap_plot.png", plot)
    print("\nPlot saved to overlap_plot.png")

    # Save best overlap visualization: A and B side by side with overlap highlighted
    best_a = img_a[best_shift:, :]
    best_b = img_b[:h - best_shift, :]

    # Stack: original A | original B | overlap from A | overlap from B | diff
    diff_img = cv2.absdiff(best_a, best_b)

    # Build a comparison image
    pad = 10
    out_w = w * 2 + pad
    overlap_h = h - best_shift
    new_content_h = best_shift

    # Full output: show both frames, then the overlap regions, then the new content
    out_h = h + pad + overlap_h + pad + new_content_h + pad + 20
    out = np.ones((out_h, out_w, 3), dtype=np.uint8) * 200

    # Row 1: both full frames
    out[:h, :w] = cv2.cvtColor(img_a, cv2.COLOR_GRAY2BGR)
    out[:h, w + pad:w + pad + w] = cv2.cvtColor(img_b, cv2.COLOR_GRAY2BGR)

    # Label
    cv2.putText(out, "Frame A", (5, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
    cv2.putText(out, "Frame B", (w + pad + 5, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)

    # Draw overlap region boxes on the full frames
    # On A: the overlap is the bottom (h-shift) rows
    cv2.rectangle(out, (0, best_shift), (w - 1, h - 1), (0, 255, 0), 2)
    # On B: the overlap is the top (h-shift) rows
    cv2.rectangle(out, (w + pad, 0), (w + pad + w - 1, overlap_h - 1), (0, 255, 0), 2)

    # Row 2: overlap from A vs overlap from B
    y_off = h + pad
    out[y_off:y_off + overlap_h, :w] = cv2.cvtColor(best_a, cv2.COLOR_GRAY2BGR)
    out[y_off:y_off + overlap_h, w + pad:w + pad + w] = cv2.cvtColor(best_b, cv2.COLOR_GRAY2BGR)
    cv2.putText(out, "Overlap from A", (5, y_off + 12),
                cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1)
    cv2.putText(out, "Overlap from B", (w + pad + 5, y_off + 12),
                cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1)

    # Row 3: new content from B (the bottom `shift` rows that are new)
    y_off2 = y_off + overlap_h + pad
    new_strip = img_b[h - best_shift:, :]
    out[y_off2:y_off2 + new_content_h, :w] = cv2.cvtColor(new_strip, cv2.COLOR_GRAY2BGR)
    cv2.putText(out, f"New content in B ({new_content_h}px)", (5, y_off2 + 12),
                cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)

    cv2.imwrite("overlap_best.png", out)
    print(f"Best overlap visualization saved to overlap_best.png")
    print(f"\nNew content is {new_content_h}px tall (bottom of B)")


if __name__ == "__main__":
    main()
