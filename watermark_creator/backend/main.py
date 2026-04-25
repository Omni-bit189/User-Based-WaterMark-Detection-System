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


def generate_payload(platform_id: int, user_id: int) -> str:
    """
    Generate a highly efficient 48-bit composite payload:
    - 8 bits: Sync Word (11110000)
    - 8 bits: Platform ID (0-255)
    - 32 bits: User ID (over 4.2 billion)
    """
    sync_word = "11110000"
    platform_bin = format(platform_id, '08b')
    user_bin = format(user_id, '032b')
    return sync_word + platform_bin + user_bin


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
                suffix = hex(int(time.time()) % 0xFFFF)[2:]
                unique_id = unique_id[:8] + suffix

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

# Default segment duration in seconds (adjust to match your actual chunks)
SEGMENT_DURATION = 6.0

class IngestRequest(BaseModel):
    video_name: str
    # In a real app, this would accept a file upload or cloud URL

@app.post("/api/v1/ingest")
def ingest_video(request: IngestRequest):
    """
    Phase A: The Ingest Endpoint.
    Simulates receiving a master video and generating A/B chunks.
    """
    import uuid
    video_asset_id = str(uuid.uuid4())[:8]
    
    # In reality, you'd run FFmpeg here to split the video into A/B chunks
    # and save them to /static/assets/{video_asset_id}/chunks/A and B.
    # For now, we return a simulated success.
    
    return {
        "message": "Video successfully ingested and processed.",
        "video_asset_id": video_asset_id,
        "video_name": request.video_name
    }


@app.get("/api/v1/stream")
def get_manifest(platform_id: int, video_asset_id: str, user_id: int):
    """
    Phase B: The Delivery Endpoint.
    Dynamically generate an HLS .m3u8 playlist using the 48-bit composite payload.
    """
    # 1. Try to find asset-specific folders (created by process_vod.py)
    asset_a_dir = STATIC_DIR / "chunks" / video_asset_id / "A"
    asset_b_dir = STATIC_DIR / "chunks" / video_asset_id / "B"

    a_files = sorted(glob.glob(str(asset_a_dir / "*.ts")))
    b_files = sorted(glob.glob(str(asset_b_dir / "*.ts")))

    if not a_files or not b_files:
        # 2. Fallback to global demo folders (if the specific asset folder doesn't exist)
        a_files = sorted(glob.glob(str(CHUNKS_A_DIR / "*.ts")))
        b_files = sorted(glob.glob(str(CHUNKS_B_DIR / "*.ts")))
        
        url_prefix_a = "/static/chunks/A"
        url_prefix_b = "/static/chunks/B"
    else:
        url_prefix_a = f"/static/chunks/{video_asset_id}/A"
        url_prefix_b = f"/static/chunks/{video_asset_id}/B"

    if not a_files or not b_files:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No video segments found for asset '{video_asset_id}'. Use process_vod.bat to chunk your video first."
        )

    total_segments = min(len(a_files), len(b_files))

    # Construct the 48-bit Forensic Payload
    binary_pattern = generate_payload(platform_id, user_id)

    # Build the M3U8 playlist
    playlist_lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{int(SEGMENT_DURATION)}",
        "#EXT-X-MEDIA-SEQUENCE:0",
    ]

    for i in range(total_segments):
        # Wrap the binary pattern if there are more segments than bits
        bit = int(binary_pattern[i % len(binary_pattern)])

        if bit == 0:
            filename = os.path.basename(a_files[i])
            playlist_lines.append(f"#EXTINF:{SEGMENT_DURATION:.6f},")
            playlist_lines.append(f"{url_prefix_a}/{filename}")
        else:
            filename = os.path.basename(b_files[i])
            playlist_lines.append(f"#EXTINF:{SEGMENT_DURATION:.6f},")
            playlist_lines.append(f"{url_prefix_b}/{filename}")

    playlist_lines.append("#EXT-X-ENDLIST")
    manifest_content = "\n".join(playlist_lines) + "\n"

    return Response(
        content=manifest_content,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-cache"}
    )

@app.get("/api/v1/live_stream")
def get_live_manifest(platform_id: int, user_id: int):
    """
    Dynamically serves a Live YouTube stream proxy.
    Reads the real-time live.m3u8 generated by FFmpeg and maps it to A/B chunks.
    """
    master_playlist_path = LIVE_CHUNKS_A_DIR / "live.m3u8"
    if not master_playlist_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Live proxy is not running. Run 'python live_proxy.py' first."
        )

    binary_pattern = generate_payload(platform_id, user_id)
    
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
            # This ensures that as the live stream progresses, chunk #42 is ALWAYS
            # the same version for this user, maintaining the continuous payload.
            bit = int(binary_pattern[current_sequence % len(binary_pattern)])
            
            if bit == 0:
                custom_lines.append(f"/static/live_chunks/A/{line}")
            else:
                custom_lines.append(f"/static/live_chunks/B/{line}")
            
            current_sequence += 1
        else:
            custom_lines.append(line)

    manifest_content = "\n".join(custom_lines) + "\n"

    return Response(
        content=manifest_content,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-cache"}
    )


@app.get("/api/v1/stream/info")
def get_stream_info(platform_id: int, video_asset_id: str, user_id: int):
    """Returns detailed info about A/B watermark pattern for debugging."""
    a_files = sorted(glob.glob(str(CHUNKS_A_DIR / "*.ts")))
    b_files = sorted(glob.glob(str(CHUNKS_B_DIR / "*.ts")))
    total_segments = min(len(a_files), len(b_files))

    try:
        binary_pattern = generate_payload(platform_id, user_id)
    except ValueError:
        binary_pattern = "0"

    segment_map = []
    for i in range(total_segments):
        bit = int(binary_pattern[i % len(binary_pattern)])
        version = "B" if bit else "A"
        segment_map.append({
            "segment": i,
            "bit": bit,
            "version": version,
            "file": os.path.basename((b_files if bit else a_files)[i]),
        })

    return {
        "platform_id": platform_id,
        "video_asset_id": video_asset_id,
        "user_id": user_id,
        "binary_pattern": binary_pattern,
        "pattern_length": len(binary_pattern),
        "total_segments": total_segments,
        "a_segments": len(a_files),
        "b_segments": len(b_files),
        "segment_map": segment_map,
        "manifest_url": f"/api/v1/stream?platform_id={platform_id}&video_asset_id={video_asset_id}&user_id={user_id}",
    }
