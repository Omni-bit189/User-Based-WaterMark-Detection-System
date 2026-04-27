# ============================================================
# Phase 2: Dynamic HLS Manifest Server (A/B Watermarking)
# ============================================================
# Forensic fingerprint layout per stream  (48 bits total):
#
#   Bits  0- 7 : Sync word  "11110000"  ← alignment preamble for extractor
#   Bits  8-15 : Platform ID            ← 8-bit unsigned integer
#   Bits 16-47 : User ID                ← first 32 bits of unique_id (hex)
#
# Each bit maps to one 2-second HLS segment:
#   bit = 0  →  /static/chunks/<video_id>/A/<file>.ts  (clean)
#   bit = 1  →  /static/chunks/<video_id>/B/<file>.ts  (dual-polarity watermark)
# ============================================================

SEGMENT_DURATION = 2.0      # seconds – must match process_vod.py & extractor.py

SYNC_WORD = "11110000"      # 8-bit preamble; extractor aligns on this

# Platform IDs (must mirror PLATFORM_MAP in extractor.py and live_proxy.py)
PLATFORM_IDS: dict[str, int] = {
    "youtube":     1,
    "twitch":      2,
    "kick":        3,
    "facebook":    4,
    "afreeca":     5,
    "dailymotion": 6,
    "generic":     0,
}


def build_watermark_pattern(platform_id: int, user_hex_id: str) -> str:
    """
    Return a 48-bit binary string:
        SYNC(8)  +  PLATFORM(8)  +  USER(32)

    The user_hex_id is the 12-char unique_id from the database.
    We use the first 8 hex chars (32 bits) as the user portion.
    The string is zero-padded so every user produces exactly 48 bits.
    """
    sync_bits     = SYNC_WORD                                   # 8 bits
    platform_bits = format(platform_id & 0xFF, "08b")           # 8 bits
    user_hex_32   = user_hex_id[:8].zfill(8)                   # first 8 hex chars
    user_bits     = bin(int(user_hex_32, 16))[2:].zfill(32)    # 32 bits, zero-padded
    return sync_bits + platform_bits + user_bits                # 48 bits total


def hex_to_binary(hex_string: str) -> str:
    """Convert hex string to zero-padded binary (4 bits per hex char)."""
    return bin(int(hex_string, 16))[2:].zfill(len(hex_string) * 4)


# ── VOD streaming endpoint ─────────────────────────────────────────────────

@app.get("/stream/{video_id}/{platform}/{user_id}/manifest.m3u8")
def get_manifest(video_id: str, platform: str, user_id: str):
    """
    Generate a per-user HLS manifest for a pre-processed VOD asset.

    Args:
        video_id : folder name created by process_vod.py (e.g. "big_buck_bunny")
        platform : platform key (youtube / twitch / kick / facebook / generic)
        user_id  : the user's unique_id (12-char hex) from the database
    """
    # Resolve chunk directories
    chunks_dir = STATIC_DIR / "chunks" / video_id
    dir_a = chunks_dir / "A"
    dir_b = chunks_dir / "B"

    a_files = sorted(glob.glob(str(dir_a / "*.ts")))
    b_files = sorted(glob.glob(str(dir_b / "*.ts")))

    if not a_files or not b_files:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No segments found for video '{video_id}'. "
                "Run: python process_vod.py <path/to/video.mp4> --name {video_id}"
            ),
        )

    total_segments = min(len(a_files), len(b_files))

    # Validate platform; fall back to generic (ID=0) if unknown
    platform_id = PLATFORM_IDS.get(platform.lower(), 0)

    # Build the 48-bit forensic fingerprint
    watermark_bits = build_watermark_pattern(platform_id, user_id)

    # Construct HLS playlist
    playlist_lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{int(SEGMENT_DURATION)}",
        "#EXT-X-MEDIA-SEQUENCE:0",
    ]

    for i in range(total_segments):
        # Wrap the 48-bit pattern if the video is longer than 48 chunks (96 s)
        bit      = int(watermark_bits[i % len(watermark_bits)])
        folder   = "B" if bit else "A"
        filename = os.path.basename((b_files if bit else a_files)[i])
        playlist_lines.append(f"#EXTINF:{SEGMENT_DURATION:.6f},")
        playlist_lines.append(f"/static/chunks/{video_id}/{folder}/{filename}")

    playlist_lines.append("#EXT-X-ENDLIST")
    manifest = "\n".join(playlist_lines) + "\n"

    return Response(
        content=manifest,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-cache"},
    )


# ── List available VOD assets ──────────────────────────────────────────────

@app.get("/videos")
def list_videos():
    """Return all video assets that have been processed and are ready to stream."""
    chunks_root = STATIC_DIR / "chunks"
    if not chunks_root.exists():
        return {"videos": []}

    videos = []
    for video_dir in sorted(chunks_root.iterdir()):
        if not video_dir.is_dir():
            continue
        a_dir = video_dir / "A"
        b_dir = video_dir / "B"
        a_count = len(list(a_dir.glob("*.ts"))) if a_dir.exists() else 0
        b_count = len(list(b_dir.glob("*.ts"))) if b_dir.exists() else 0
        if a_count > 0 and b_count > 0:
            seg_count = min(a_count, b_count)
            videos.append({
                "video_id":          video_dir.name,
                "segments":          seg_count,
                "duration_seconds":  seg_count * SEGMENT_DURATION,
                "fingerprint_ready": seg_count >= 48,   # need ≥96 s for full 48-bit ID
                "stream_url":        f"/stream/{video_dir.name}/{{platform}}/{{user_id}}/manifest.m3u8",
            })

    return {"videos": videos}


# ── Debug endpoint ─────────────────────────────────────────────────────────

@app.get("/stream/{video_id}/{platform}/{user_id}/info")
def get_stream_info(video_id: str, platform: str, user_id: str):
    """Show the A/B pattern that will be generated for a given user + platform."""
    chunks_dir = STATIC_DIR / "chunks" / video_id
    a_files = sorted(glob.glob(str(chunks_dir / "A" / "*.ts")))
    b_files = sorted(glob.glob(str(chunks_dir / "B" / "*.ts")))
    total   = min(len(a_files), len(b_files))

    platform_id    = PLATFORM_IDS.get(platform.lower(), 0)
    watermark_bits = build_watermark_pattern(platform_id, user_id)

    segment_map = []
    for i in range(total):
        bit     = int(watermark_bits[i % len(watermark_bits)])
        version = "B" if bit else "A"
        files   = b_files if bit else a_files
        segment_map.append({
            "segment": i,
            "bit":     bit,
            "version": version,
            "file":    os.path.basename(files[i]) if i < len(files) else "?",
        })

    return {
        "video_id":       video_id,
        "platform":       platform,
        "platform_id":    platform_id,
        "user_id":        user_id,
        "watermark_bits": watermark_bits,
        "breakdown": {
            "sync":     watermark_bits[0:8],
            "platform": watermark_bits[8:16],
            "user":     watermark_bits[16:48],
        },
        "total_segments": total,
        "segment_map":    segment_map,
        "manifest_url":   f"/stream/{video_id}/{platform}/{user_id}/manifest.m3u8",
    }
