"""
extractor.py  –  Forensic watermark extractor for A/B watermarked video.

Usage:
    python extractor.py <path_to_pirated_video.mp4>

What it does:
  1. Auto-detects the video-player bounding box (ignores desktop chrome, OBS borders, etc.)
  2. Reads every frame and splits it into 4 vertical columns.
  3. Computes the dual-polarity column-mean difference per frame:
       diff = mean(col1, col3) − mean(col2, col4)
     In Version B chunks this is consistently elevated (~+20 ADU).
     In Version A chunks it hovers near zero.
  4. Applies run-length decoding to recover the raw bit stream.
  5. Searches for the 8-bit sync word "11110000", then reads:
       bits  0- 7 : sync word           (discarded after alignment)
       bits  8-15 : platform ID         (8-bit unsigned)
       bits 16-47 : user ID             (32-bit unsigned → hex unique_id)
  6. Prints the forensic match and simulates a ban webhook.
"""

import cv2
import sys
import numpy as np
from typing import Optional

# ---------------------------------------------------------------------------
# Platform ID → name map  (must mirror PLATFORMS in live_proxy.py / main.py)
# ---------------------------------------------------------------------------
PLATFORM_MAP = {
    0: "Generic / Unknown",
    1: "YouTube",
    2: "Twitch",
    3: "Kick",
    4: "Facebook",
    5: "AfreecaTV",
    6: "Dailymotion",
}

SYNC_WORD       = "11110000"
PAYLOAD_BITS    = 48          # sync(8) + platform(8) + user(32)
CHUNK_SECONDS   = 2.0         # must match process_vod / live_proxy / main.py

# Detection parameters
SKIP_FRAMES     = 150         # skip first 5 s of UI animations
SAMPLE_FRAMES   = 60          # frames used to build the motion mask
MOTION_THRESH   = 10          # pixel-diff threshold for motion detection (ADU)
WATERMARK_THRESH_DELTA = 8.0  # ADU above baseline → bit = 1


# ---------------------------------------------------------------------------
# Step 1 – Bounding-box detection
# ---------------------------------------------------------------------------

def find_video_bounding_box(filepath: str) -> Optional[tuple[int, int, int, int]]:
    """
    Skip the first SKIP_FRAMES frames (UI animations), then sample SAMPLE_FRAMES
    frames to build a motion mask.  The bounding box of the motion region is the
    actual video player area, ignoring static desktop backgrounds / OBS borders.
    Returns (x, y, w, h) or None on failure.
    """
    cap = cv2.VideoCapture(filepath)
    if not cap.isOpened():
        return None

    # Skip opening frames
    for _ in range(SKIP_FRAMES):
        ret, _ = cap.read()
        if not ret:
            cap.release()
            return None

    ret, prev = cap.read()
    if not ret:
        cap.release()
        return None

    prev_gray    = cv2.cvtColor(prev, cv2.COLOR_BGR2GRAY)
    motion_mask  = np.zeros_like(prev_gray)

    for _ in range(SAMPLE_FRAMES):
        ret, frame = cap.read()
        if not ret:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        diff = cv2.absdiff(gray, prev_gray)
        _, thresh = cv2.threshold(diff, MOTION_THRESH, 255, cv2.THRESH_BINARY)
        motion_mask = cv2.bitwise_or(motion_mask, thresh)
        prev_gray = gray

    cap.release()

    coords = cv2.findNonZero(motion_mask)
    if coords is not None:
        x, y, w, h = cv2.boundingRect(coords)
        # Inset 2 px on each side to exclude edge artefacts
        return max(0, x + 2), max(0, y + 2), max(1, w - 4), max(1, h - 4)

    # Fall back to full frame
    return 0, 0, prev.shape[1], prev.shape[0]


# ---------------------------------------------------------------------------
# Step 2 – Frame-level column-mean difference
# ---------------------------------------------------------------------------

def extract_frame_diffs(filepath: str, bbox: tuple[int, int, int, int]) -> list[float]:
    """
    For every frame, compute:
        diff = mean(col1, col3) − mean(col2, col4)
    Version B chunks → diff is elevated (dual-polarity watermark).
    Version A chunks → diff is near baseline noise.
    """
    x, y, w, h = bbox
    cap = cv2.VideoCapture(filepath)
    diffs: list[float] = []
    col_w = max(1, w // 4)

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        crop = frame[y : y + h, x : x + w]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

        col1 = gray[:, 0          : col_w]
        col2 = gray[:, col_w      : col_w * 2]
        col3 = gray[:, col_w * 2  : col_w * 3]
        col4 = gray[:, col_w * 3  : w]

        watermarked = (col1.mean() + col3.mean()) / 2.0
        reference   = (col2.mean() + col4.mean()) / 2.0
        diffs.append(watermarked - reference)

    cap.release()
    return diffs


# ---------------------------------------------------------------------------
# Step 3 – Run-length decoding
# ---------------------------------------------------------------------------

def decode_bits(diffs: list[float], frames_per_chunk: int, threshold: float) -> str:
    """
    Convert per-frame diff values to a bit string using run-length decoding.
    A run of N frames in state S maps to round(N / frames_per_chunk) bits of S.
    """
    if not diffs:
        return ""

    bits_out: list[str] = []
    current_state = "1" if diffs[0] > threshold else "0"
    run_length    = 0

    for diff in diffs:
        state = "1" if diff > threshold else "0"
        if state == current_state:
            run_length += 1
        else:
            n_chunks = round(run_length / frames_per_chunk)
            if n_chunks > 0:
                bits_out.append(current_state * n_chunks)
            current_state = state
            run_length    = 1

    # Flush final run
    n_chunks = round(run_length / frames_per_chunk)
    if n_chunks > 0:
        bits_out.append(current_state * n_chunks)

    return "".join(bits_out)


# ---------------------------------------------------------------------------
# Step 4 – Payload extraction
# ---------------------------------------------------------------------------

def extract_payload(binary_string: str) -> Optional[dict]:
    """
    Find the sync word and return {platform_id, user_id_int, user_id_hex}.
    Returns None if the sync word is not found or the clip is too short.
    """
    start = binary_string.find(SYNC_WORD)

    if start == -1:
        return None

    if len(binary_string) < start + PAYLOAD_BITS:
        return None

    payload      = binary_string[start : start + PAYLOAD_BITS]
    platform_bin = payload[8:16]
    user_bin     = payload[16:48]

    platform_id  = int(platform_bin, 2)
    user_id_int  = int(user_bin,     2)
    user_id_hex  = format(user_id_int, "08x")   # 8 hex chars = 32 bits

    return {
        "payload":      payload,
        "platform_bin": platform_bin,
        "user_bin":     user_bin,
        "platform_id":  platform_id,
        "user_id_int":  user_id_int,
        "user_id_hex":  user_id_hex,
    }


# ---------------------------------------------------------------------------
# Step 5 – Webhook stub (replace with real HTTP call)
# ---------------------------------------------------------------------------

def trigger_ban_webhook(platform_id: int, user_id_hex: str) -> None:
    """
    Placeholder for a real webhook / API call.
    In production, POST to your platform's moderation API with the user ID.
    """
    platform_name = PLATFORM_MAP.get(platform_id, f"Platform-{platform_id}")
    print(f"\n[WEBHOOK] Triggering ban for user '{user_id_hex}' on {platform_name} …")
    print(f"[WEBHOOK] POST https://api.yourplatform.com/ban")
    print(f"[WEBHOOK] Body: {{ \"platform_id\": {platform_id}, \"unique_id\": \"{user_id_hex}\" }}")
    print(f"[WEBHOOK] (Replace this stub with a real requests.post() call)")


# ---------------------------------------------------------------------------
# Main analysis pipeline
# ---------------------------------------------------------------------------

def analyze_video(filepath: str) -> None:
    print(f"\n{'='*55}")
    print(f"  Forensic Watermark Extractor")
    print(f"  Target : {filepath}")
    print(f"{'='*55}\n")

    # ── Bounding box ────────────────────────────────────────────────────────
    print("[1/4] Auto-detecting video-player boundaries …")
    bbox = find_video_bounding_box(filepath)
    if not bbox:
        print("[ERROR] Could not read the video file.")
        return
    x, y, w, h = bbox
    print(f"      Player isolated at X:{x} Y:{y}  Size:{w}×{h}\n")

    # ── Get FPS ─────────────────────────────────────────────────────────────
    cap = cv2.VideoCapture(filepath)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.release()
    frames_per_chunk = max(1, int(fps * CHUNK_SECONDS))
    print(f"[2/4] FPS: {fps:.2f}  →  {frames_per_chunk} frames/chunk\n")

    # ── Per-frame diffs ──────────────────────────────────────────────────────
    print("[3/4] Scanning frames for dual-polarity watermark signal …")
    diffs = extract_frame_diffs(filepath, bbox)
    print(f"      Processed {len(diffs)} frames.\n")

    if not diffs:
        print("[ERROR] No frames could be read.")
        return

    # ── Threshold calibration ────────────────────────────────────────────────
    baseline  = float(np.median(diffs))
    threshold = baseline + WATERMARK_THRESH_DELTA
    print(f"      Baseline : {baseline:.3f} ADU")
    print(f"      Threshold: {threshold:.3f} ADU  (baseline + {WATERMARK_THRESH_DELTA})\n")

    # ── Run-length decode ────────────────────────────────────────────────────
    print("[4/4] Run-length decoding …")
    binary_string = decode_bits(diffs, frames_per_chunk, threshold)
    print(f"      Raw bit string ({len(binary_string)} bits): {binary_string[:80]}"
          f"{'…' if len(binary_string) > 80 else ''}\n")

    # ── Payload extraction ────────────────────────────────────────────────────
    result = extract_payload(binary_string)

    if result is None:
        if SYNC_WORD not in binary_string:
            print("[!] FAILED: Sync word '11110000' not found.")
            print("    The clip may be too short, not watermarked, or heavily re-encoded.")
        else:
            bits_after = len(binary_string) - binary_string.find(SYNC_WORD)
            print(f"[!] FAILED: Sync word found but only {bits_after}/{PAYLOAD_BITS} bits present.")
            print("    Record a longer segment (≥96 s recommended).")
        return

    # ── Report ────────────────────────────────────────────────────────────────
    platform_name = PLATFORM_MAP.get(result["platform_id"],
                                      f"Unknown ({result['platform_id']})")

    print("=" * 55)
    print("  🚨  FORENSIC MATCH FOUND  🚨")
    print("=" * 55)
    print(f"  Sync word    : {SYNC_WORD}")
    print(f"  Platform     : {platform_name}  (ID {result['platform_id']},"
          f"  binary {result['platform_bin']})")
    print(f"  User ID (hex): {result['user_id_hex']}  "
          f"(matches `unique_id` column in users table)")
    print(f"  User ID (int): {result['user_id_int']}")
    print(f"  Full payload : {result['payload']}")
    print("=" * 55)
    print(f"\n  SQL lookup:  SELECT * FROM users WHERE unique_id LIKE "
          f"'{result['user_id_hex']}%';")

    trigger_ban_webhook(result["platform_id"], result["user_id_hex"])


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python extractor.py <path_to_pirated_video.mp4>")
        sys.exit(1)
    analyze_video(sys.argv[1])
