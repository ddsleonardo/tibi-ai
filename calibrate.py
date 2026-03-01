"""
Calibration tool: select the Server Log region from a video frame.
Saves the region coordinates to calibration.json for use by extract_log.py.

Usage:
    python calibrate.py <video_path> [--frame N]

Steps:
    1. Extracts a frame and saves it as frame_preview.png
    2. Open the image in any viewer (e.g. Paint) and note the coordinates
    3. Enter the top-left corner (x, y) and bottom-right corner (x2, y2)
"""

import argparse
import json
import sys
from pathlib import Path

import cv2


def extract_frame(video_path: str, frame_number: int = 0) -> "cv2.Mat":
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Error: cannot open video '{video_path}'")
        sys.exit(1)

    cap.set(cv2.CAP_PROP_POS_FRAMES, frame_number)
    ret, frame = cap.read()
    cap.release()

    if not ret:
        print(f"Error: cannot read frame {frame_number}")
        sys.exit(1)

    return frame


def main():
    parser = argparse.ArgumentParser(description="Calibrate game regions from a video frame")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--frame", type=int, default=0, help="Frame number to use (default: 0)")
    parser.add_argument("--output", default="calibration.json", help="Output calibration file")
    args = parser.parse_args()

    frame = extract_frame(args.video, args.frame)
    h, w = frame.shape[:2]

    preview_path = "frame_preview.png"
    cv2.imwrite(preview_path, frame)
    print(f"Frame saved to {preview_path} ({w}x{h})")
    print(f"Open it in an image viewer and note the Server Log region coordinates.")
    print(f"Tip: In Windows Paint, hover over corners to see pixel coordinates in the status bar.\n")

    print("Enter the Server Log region coordinates:")
    x1 = int(input("  Top-left X: "))
    y1 = int(input("  Top-left Y: "))
    x2 = int(input("  Bottom-right X: "))
    y2 = int(input("  Bottom-right Y: "))

    region = {"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1}

    if region["w"] <= 0 or region["h"] <= 0:
        print("Error: invalid region (width or height <= 0)")
        sys.exit(1)

    # Save a preview of the cropped region
    crop = frame[y1:y2, x1:x2]
    crop_path = "region_preview.png"
    cv2.imwrite(crop_path, crop)
    print(f"\nRegion preview saved to {crop_path} — check it looks correct.")
    print(f"Region: {region}")

    output_path = Path(args.output)
    with open(output_path, "w") as f:
        json.dump({"server_log": region}, f, indent=2)

    print(f"Calibration saved to {output_path}")


if __name__ == "__main__":
    main()
