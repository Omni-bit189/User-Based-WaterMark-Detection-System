"""
live_proxy.py  –  Multi-platform live stream proxy with A/B watermarking.

Usage:
    python live_proxy.py <URL> [--platform PLATFORM] [--quality QUALITY]

Supported platforms (auto-detected from URL if --platform is omitted):
    youtube   https://www.youtube.com/watch?v=...
    twitch    https://www.twitch.tv/CHANNEL
    kick      https://kick.com/CHANNEL
    facebook  https://www.facebook.com/.../videos/...
    afreeca   https://play.afreecatv.com/CHANNEL
    dailymot  https://www.dailymotion.com/video/...
    generic   Any direct .m3u8 / .mpd URL (no streamlink needed)

The script:
  1. Resolves the real HLS URL via streamlink (except for generic/direct URLs).
  2. Runs a single FFmpeg process that simultaneously produces:
       static/live_chunks/<platform>/A/live.m3u8  ← clean
       static/live_chunks/<platform>/B/live.m3u8  ← dual-polarity watermarked
  3. Each chunk is 2 s long, matching the extractor and manifest server.

Platform IDs (embedded in the forensic fingerprint):
    0 = generic   1 = youtube   2 = twitch   3 = kick
    4 = facebook  5 = afreeca   6 = dailymotion
"""

import subprocess
import os
import shutil
import argparse
import sys
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Platform registry
# ---------------------------------------------------------------------------
PLATFORMS = {
    "youtube": {
        "id": 1,
        "qualities": ["1080p", "720p", "480p", "360p", "best"],
        "streamlink": True,
        "url_hints": ["youtube.com", "youtu.be"],
    },
    "twitch": {
        "id": 2,
        "qualities": ["720p60", "720p", "480p", "360p", "best"],
        "streamlink": True,
        "url_hints": ["twitch.tv"],
    },
    "kick": {
        "id": 3,
        "qualities": ["720p", "480p", "360p", "best"],
        "streamlink": True,
        "url_hints": ["kick.com"],
    },
    "facebook": {
        "id": 4,
        "qualities": ["720p", "480p", "best"],
        "streamlink": True,
        "url_hints": ["facebook.com", "fb.watch", "fb.com"],
    },
    "afreeca": {
        "id": 5,
        "qualities": ["best"],
        "streamlink": True,
        "url_hints": ["afreecatv.com"],
    },
    "dailymotion": {
        "id": 6,
        "qualities": ["1080p", "720p", "480p", "best"],
        "streamlink": True,
        "url_hints": ["dailymotion.com"],
    },
    "generic": {
        "id": 0,
        "qualities": ["best"],
        "streamlink": False,   # Caller passes a direct .m3u8 URL
        "url_hints": [],
    },
}

OUTPUT_BASE = os.path.join("static", "live_chunks")

# Dual-polarity watermark: net luminance Δ = 0 → invisible.
# Col 1 & 3 get +8 % white; Col 2 & 4 get +8 % black.
# The column-mean difference seen by the extractor is ~20 ADU.
WATERMARK_FILTER = (
    "[0:v]split=2[in_a][in_b];"
    "[in_a]copy[out_a];"
    "[in_b]"
    "drawbox=x=0:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
    "drawbox=x=iw/2:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
    "drawbox=x=iw/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill,"
    "drawbox=x=iw*3/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill[out_b]"
)

CHUNK_DURATION = 2      # seconds – must match process_vod.py and main.py
LIVE_LIST_SIZE = 10     # rolling window of live chunks kept on disk


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def detect_platform(url: str) -> str:
    """Infer platform key from URL hints; falls back to 'generic'."""
    for name, info in PLATFORMS.items():
        for hint in info["url_hints"]:
            if hint in url:
                return name
    return "generic"


def resolve_stream_url(platform: str, url: str, quality_override: str | None) -> str:
    """
    Return the raw HLS/DASH URL for the stream.
    For 'generic' platforms (or URLs already ending in .m3u8) the URL is used as-is.
    Otherwise streamlink is used.
    """
    info = PLATFORMS[platform]

    if not info["streamlink"] or url.endswith(".m3u8") or url.endswith(".mpd"):
        print(f"[INFO] Using URL directly (no streamlink required).")
        return url

    qualities = [quality_override] if quality_override else info["qualities"]
    quality_str = ",".join(qualities)

    print(f"[INFO] Resolving stream URL via streamlink  (quality: {quality_str}) …")
    try:
        result = subprocess.check_output(
            ["streamlink", "--stream-url", url, quality_str],
            stderr=subprocess.PIPE,
        ).decode("utf-8").strip()

        if not result:
            raise ValueError("streamlink returned an empty URL.")
        return result

    except FileNotFoundError:
        print("[ERROR] streamlink is not installed.")
        print("        Install with:  pip install streamlink")
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        stderr = e.stderr.decode("utf-8", errors="replace") if e.stderr else ""
        print(f"[ERROR] streamlink failed:\n{stderr}")
        sys.exit(1)
    except ValueError as e:
        print(f"[ERROR] {e}")
        sys.exit(1)


def run_ffmpeg(stream_url: str, dir_a: str, dir_b: str) -> None:
    """Launch FFmpeg; blocks until the stream ends or Ctrl-C is pressed."""
    ffmpeg_cmd = [
        "ffmpeg", "-y",
        "-re",                          # real-time input rate (live simulation)
        "-i", stream_url,

        "-filter_complex", WATERMARK_FILTER,

        # ── Version A  (clean) ──────────────────────────────────────────────
        "-map", "[out_a]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-force_key_frames", "expr:gte(t,n_forced*2)",
        "-c:a", "aac", "-b:a", "128k",
        "-hls_time",      str(CHUNK_DURATION),
        "-hls_list_size", str(LIVE_LIST_SIZE),
        "-hls_flags",     "delete_segments+append_list",
        "-hls_segment_filename", os.path.join(dir_a, "seg%06d.ts"),
        "-f", "hls", os.path.join(dir_a, "live.m3u8"),

        # ── Version B  (watermarked) ─────────────────────────────────────────
        "-map", "[out_b]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-force_key_frames", "expr:gte(t,n_forced*2)",
        "-c:a", "aac", "-b:a", "128k",
        "-hls_time",      str(CHUNK_DURATION),
        "-hls_list_size", str(LIVE_LIST_SIZE),
        "-hls_flags",     "delete_segments+append_list",
        "-hls_segment_filename", os.path.join(dir_b, "seg%06d.ts"),
        "-f", "hls", os.path.join(dir_b, "live.m3u8"),
    ]

    print("\n[INFO] FFmpeg encoding started.  Press Ctrl-C to stop.\n")
    try:
        subprocess.run(ffmpeg_cmd, check=True)
    except KeyboardInterrupt:
        print("\n[INFO] Stopped by user.")
    except subprocess.CalledProcessError as e:
        print(f"\n[ERROR] FFmpeg exited with code {e.returncode}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Multi-platform live-stream proxy with invisible A/B watermarking.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(
            f"  {k:12s} (ID {v['id']})  e.g. {v['url_hints'][0] if v['url_hints'] else 'direct .m3u8 URL'}"
            for k, v in PLATFORMS.items()
        ),
    )
    parser.add_argument(
        "url",
        nargs="?",
        default=os.environ.get("STREAM_URL", "https://www.youtube.com/watch?v=jfKfPfyJRdk"),
        help="Stream URL (YouTube, Twitch, Kick, Facebook, AfreecaTV, Dailymotion, or direct HLS).",
    )
    parser.add_argument(
        "--platform",
        choices=list(PLATFORMS.keys()),
        default=None,
        help="Force a specific platform (auto-detected from URL if omitted).",
    )
    parser.add_argument(
        "--quality",
        default=None,
        help="Preferred quality (e.g. 720p, 1080p, best).  Uses platform default if omitted.",
    )
    args = parser.parse_args()

    # ── Platform detection ──────────────────────────────────────────────────
    platform = args.platform or detect_platform(args.url)
    info     = PLATFORMS[platform]

    print(f"\n{'='*55}")
    print(f"  Platform   : {platform.upper()}  (Platform ID = {info['id']})")
    print(f"  Source URL : {args.url}")
    print(f"{'='*55}\n")

    # ── Output directories ─────────────────────────────────────────────────
    dir_a = os.path.join(OUTPUT_BASE, platform, "A")
    dir_b = os.path.join(OUTPUT_BASE, platform, "B")

    for folder in [dir_a, dir_b]:
        if os.path.exists(folder):
            shutil.rmtree(folder)
        os.makedirs(folder, exist_ok=True)

    print(f"[INFO] Output A → {dir_a}")
    print(f"[INFO] Output B → {dir_b}\n")

    # ── Resolve the real HLS URL ────────────────────────────────────────────
    stream_url = resolve_stream_url(platform, args.url, args.quality)

    # ── Launch FFmpeg ───────────────────────────────────────────────────────
    run_ffmpeg(stream_url, dir_a, dir_b)


if __name__ == "__main__":
    main()
