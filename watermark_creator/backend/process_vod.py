"""
process_vod.py  –  Pre-process a video into A/B watermarked HLS chunks.

Usage:
    python process_vod.py <path_to_video> [--name custom_name]

Output layout:
    backend/static/chunks/<video_name>/A/index*.ts   ← clean (watermark-bit = 0)
    backend/static/chunks/<video_name>/B/index*.ts   ← forensic (watermark-bit = 1)

The watermark (Version B) uses a dual-polarity global pattern:
  • Columns 1 & 3 receive a +8% white overlay  (brightness up)
  • Columns 2 & 4 receive an +8% black overlay  (brightness down)
Net luminance change per frame = 0 → visually imperceptible.
The column-mean difference is large enough (~20 ADU) for reliable extraction.

Chunk length is exactly 2 s via forced keyframes (fps-independent).
The backend manifest server embeds:  SYNC(8) + PLATFORM(8) + USER(32) bits
by selecting A or B chunks per segment index.
"""

import subprocess
import os
import sys
import shutil
import argparse
from pathlib import Path


# ---------------------------------------------------------------------------
# Dual-polarity watermark filter (invisible, forensically detectable)
# ---------------------------------------------------------------------------
# Columns 1 & 3 → slightly brighter   (bit-1 regions)
# Columns 2 & 4 → slightly darker     (bit-0 / reference regions)
# The *difference* between the two groups is what the extractor reads.
# 8 % opacity sits well below the human JND for video with compression noise.
WATERMARK_FILTER = (
    "[0:v]split=2[in_a][in_b];"
    "[in_a]copy[out_a];"
    "[in_b]"
    "drawbox=x=0:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
    "drawbox=x=iw/2:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
    "drawbox=x=iw/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill,"
    "drawbox=x=iw*3/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill[out_b]"
)

# Force a keyframe every 2 s regardless of source frame-rate.
# This is more reliable than -g N (which is frame-count based and fps-dependent).
FORCE_KEYFRAMES = "expr:gte(t,n_forced*2)"

CHUNK_DURATION = 2   # seconds – must match SEGMENT_DURATION in main.py


def process_video(input_path: str, custom_name: str | None = None):
    input_path = os.path.abspath(input_path)
    if not os.path.exists(input_path):
        print(f"[ERROR] File not found: '{input_path}'")
        return

    backend_dir = Path(__file__).resolve().parent
    static_dir  = backend_dir / "static"

    # Derive a URL-safe folder name
    raw_name   = custom_name or os.path.splitext(os.path.basename(input_path))[0]
    video_name = raw_name.replace(" ", "_").lower()

    base_dir = static_dir / "chunks" / video_name
    dir_a    = base_dir / "A"
    dir_b    = base_dir / "B"

    print(f"\n{'='*55}")
    print(f"  Processing VOD  :  {video_name}")
    print(f"  Source file     :  {input_path}")
    print(f"  Output dir      :  {base_dir}")
    print(f"{'='*55}\n")

    for folder in [dir_a, dir_b]:
        if folder.exists():
            print(f"[INFO] Cleaning existing folder: {folder}")
            shutil.rmtree(folder)
        folder.mkdir(parents=True, exist_ok=True)

    ffmpeg_cmd = [
        "ffmpeg", "-y",
        "-i", input_path,

        "-filter_complex", WATERMARK_FILTER,

        # ── Version A  (clean, watermark-bit = 0) ─────────────────────────
        "-map", "[out_a]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-force_key_frames", FORCE_KEYFRAMES,
        "-c:a", "aac", "-b:a", "128k",
        "-hls_time",      str(CHUNK_DURATION),
        "-hls_list_size", "0",               # keep ALL segments (VOD)
        "-hls_segment_filename", str(dir_a / "seg%04d.ts"),
        "-f", "hls", str(dir_a / "index.m3u8"),

        # ── Version B  (watermarked, watermark-bit = 1) ───────────────────
        "-map", "[out_b]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-force_key_frames", FORCE_KEYFRAMES,
        "-c:a", "aac", "-b:a", "128k",
        "-hls_time",      str(CHUNK_DURATION),
        "-hls_list_size", "0",
        "-hls_segment_filename", str(dir_b / "seg%04d.ts"),
        "-f", "hls", str(dir_b / "index.m3u8"),
    ]

    try:
        subprocess.run(ffmpeg_cmd, check=True)

        seg_count = len(list(dir_a.glob("*.ts")))
        print(f"\n{'='*55}")
        print(f"  ✅  SUCCESS")
        print(f"  Video ID    : {video_name}")
        print(f"  Segments    : {seg_count}  ({seg_count * CHUNK_DURATION}s total)")
        print(f"  Min runtime : {seg_count * CHUNK_DURATION}s  "
              f"(need ≥96s to encode the full 48-bit fingerprint)")
        print(f"\n  Stream URL template:")
        print(f"  /stream/{video_name}/{{platform}}/{{user_id}}/manifest.m3u8")
        print(f"{'='*55}\n")

    except subprocess.CalledProcessError as e:
        print(f"\n[ERROR] FFmpeg exited with code {e.returncode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Pre-process a video into A/B HLS chunks for forensic watermarking."
    )
    parser.add_argument("input", help="Path to the source video file.")
    parser.add_argument(
        "--name",
        default=None,
        help="Custom video ID / folder name (default: derived from filename).",
    )
    args = parser.parse_args()
    process_video(args.input, args.name)
