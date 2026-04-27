from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import Response
from pydantic import BaseModel
import psycopg2
from psycopg2.extras import RealDictCursor
import hashlib
import os
import glob
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

app = FastAPI()

# --- Static Files & Paths ---
BACKEND_DIR = Path(__file__).resolve().parent
STATIC_DIR = BACKEND_DIR / "static"
CHUNKS_A_DIR = STATIC_DIR / "chunks" / "A"
CHUNKS_B_DIR = STATIC_DIR / "chunks" / "B"
LIVE_CHUNKS_A_DIR = STATIC_DIR / "live_chunks" / "A"
LIVE_CHUNKS_B_DIR = STATIC_DIR / "live_chunks" / "B"

# Create directories if they don't exist
CHUNKS_A_DIR.mkdir(parents=True, exist_ok=True)
CHUNKS_B_DIR.mkdir(parents=True, exist_ok=True)
LIVE_CHUNKS_A_DIR.mkdir(parents=True, exist_ok=True)
LIVE_CHUNKS_B_DIR.mkdir(parents=True, exist_ok=True)

# Mount static files so .ts chunks are downloadable at /static/chunks/A/segment_0.ts etc.
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Enable CORS for the Flutter app
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Adjust this in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Database connection details (loaded from environment variables)
# Create a .env file or set these in your system environment.
# See .env.example for the required variables.
DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_PORT = os.environ.get("DB_PORT", "5432")
DB_USER = os.environ.get("DB_USER", "postgres")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
DB_NAME = os.environ.get("DB_NAME", "watermark_db")

def get_db_connection():
    try:
        conn = psycopg2.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASSWORD,
            dbname=DB_NAME
        )
        return conn
    except Exception as e:
        print(f"Error connecting to the database: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database connection failed"
        )

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()

def generate_unique_id(password: str) -> str:
    return hash_password(password)[:12]



class LoginRequest(BaseModel):
    username: str
    password: str

class SignupRequest(BaseModel):
    username: str
    password: str

@app.post("/signup")
def signup(request: SignupRequest):
    conn = get_db_connection()
    try:
        unique_id = generate_unique_id(request.password)
        hashed_pw = hash_password(request.password)

        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Check if username already exists
            cur.execute("SELECT id FROM users WHERE username = %s", (request.username,))
            if cur.fetchone():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Username already exists"
                )

            # Check if this unique_id already exists (same password used by another user)
            cur.execute("SELECT id FROM users WHERE unique_id = %s", (unique_id,))
            if cur.fetchone():
                # Append a suffix to make it unique
                import time
                suffix = hex(int(time.time()) % 0xFFFF)[2:].zfill(4)  # always 4 chars
                unique_id = unique_id[:8] + suffix                     # always 12 chars

            cur.execute(
                "INSERT INTO users (username, password, unique_id) VALUES (%s, %s, %s) RETURNING id, username, unique_id",
                (request.username, hashed_pw, unique_id)
            )
            user = cur.fetchone()
            conn.commit()

            return {
                "message": "Account created successfully",
                "user": {
                    "id": user["id"],
                    "username": user["username"],
                    "unique_id": user["unique_id"]
                }
            }
    except Exception as e:
        conn.rollback()
        if isinstance(e, HTTPException):
            raise e
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
    finally:
        conn.close()

@app.post("/login")
def login(request: LoginRequest):
    conn = get_db_connection()
    try:
        unique_id = generate_unique_id(request.password)
        hashed_pw = hash_password(request.password)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Use hash matching for security as implemented in signup
            cur.execute(
                "SELECT id, username, unique_id FROM users WHERE username = %s AND password = %s",
                (request.username, hashed_pw)
            )
            user = cur.fetchone()
            
            if user:
                return {
                    "message": "Login successful",
                    "user": {
                        "id": user["id"],
                        "username": user["username"],
                        "unique_id": user["unique_id"]
                    }
                }
            else:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid username or password"
                )
    except Exception as e:
        if isinstance(e, HTTPException):
            raise e
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
    finally:
        conn.close()

@app.get("/")
def read_root():
    return {"message": "Watermark Creator API is running"}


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
    try:
        user_bits     = bin(int(user_hex_32, 16))[2:].zfill(32)
    except ValueError:
        user_bits     = "0".zfill(32)    # 32 bits, zero-padded
    return sync_bits + platform_bits + user_bits                # 48 bits total


def hex_to_binary(hex_string: str) -> str:
    """Convert hex string to zero-padded binary (4 bits per hex char)."""
    return bin(int(hex_string, 16))[2:].zfill(len(hex_string) * 4)


# ── VOD streaming endpoint ─────────────────────────────────────────────────

@app.get("/stream/{video_id}/{platform}/{user_id}/manifest.m3u8")
@app.get("/api/v1/stream")
def get_manifest(user_id: str, video_id: str = "demo_leak", platform: str = "youtube", platform_id: int = 1, video_asset_id: str = None):
    if video_asset_id:
        video_id = video_asset_id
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



@app.get("/api/v1/live_stream")
def get_live_manifest(user_id: str, platform_id: int = 1, platform: str = "youtube"):
    # Determine which platform folder to look in based on live_proxy.py changes
    live_dir_a = STATIC_DIR / "live_chunks" / platform / "A"
    live_dir_b = STATIC_DIR / "live_chunks" / platform / "B"
    master_playlist_path = live_dir_a / "live.m3u8"
    
    # Fallback to older global live_chunks directory if platform specific doesn't exist
    if not master_playlist_path.exists():
        master_playlist_path = LIVE_CHUNKS_A_DIR / "live.m3u8"
        if not master_playlist_path.exists():
            raise HTTPException(
                status_code=404,
                detail=f"Live proxy is not running for platform '{platform}'. Run 'python live_proxy.py' first."
            )
        prefix_a = "/static/live_chunks/A"
        prefix_b = "/static/live_chunks/B"
    else:
        prefix_a = f"/static/live_chunks/{platform}/A"
        prefix_b = f"/static/live_chunks/{platform}/B"

    resolved_platform_id = PLATFORM_IDS.get(platform.lower(), platform_id)
    binary_pattern = build_watermark_pattern(resolved_platform_id, user_id)
    
    with open(master_playlist_path, "r") as f:
        lines = f.readlines()
        
    custom_lines = []
    current_sequence = 0
    
    for line in lines:
        line = line.strip()
        if not line:
            continue
            
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            current_sequence = int(line.split(":")[1])
            custom_lines.append(line)
        elif line.endswith(".ts"):
            # Use the global media sequence number to lock in the watermark bit!
            bit = int(binary_pattern[current_sequence % len(binary_pattern)])
            
            if bit == 0:
                custom_lines.append(f"{prefix_a}/{line}")
            else:
                custom_lines.append(f"{prefix_b}/{line}")
            
            current_sequence += 1
        else:
            custom_lines.append(line)

    manifest_content = "\n".join(custom_lines) + "\n"

    return Response(
        content=manifest_content,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-cache"}
    )

# ── Debug endpoint ─────────────────────────────────────────────────────────

@app.get("/stream/{video_id}/{platform}/{user_id}/info")
@app.get("/api/v1/stream/info")
def get_stream_info(user_id: str, video_id: str = "demo_leak", platform: str = "youtube", platform_id: int = 1, video_asset_id: str = None):
    if video_asset_id:
        video_id = video_asset_id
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
