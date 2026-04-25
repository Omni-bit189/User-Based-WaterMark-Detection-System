import subprocess
import os
import shutil

LIVE_CHUNKS_A = "static/live_chunks/A"
LIVE_CHUNKS_B = "static/live_chunks/B"

# Clean up old chunks
for folder in [LIVE_CHUNKS_A, LIVE_CHUNKS_B]:
    if os.path.exists(folder):
        shutil.rmtree(folder)
    os.makedirs(folder, exist_ok=True)

# YouTube Live URL (or any other 24/7 stream) - set via environment variable
YOUTUBE_URL = os.environ.get("STREAM_URL", "https://www.youtube.com/watch?v=jfKfPfyJRdk")

print(f"Starting Live Proxy for {YOUTUBE_URL}...")

# 1. Use streamlink to get the underlying HLS url for the stream
try:
    stream_url = subprocess.check_output(
        ["streamlink", "--stream-url", YOUTUBE_URL, "720p,480p,best"]
    ).decode("utf-8").strip()
except Exception as e:
    print(f"Error fetching stream: {e}")
    exit(1)

print(f"Found stream URL. Starting FFmpeg A/B Real-time Encode...")
print("This will process the live video continuously. Press Ctrl+C to stop.")

# 2. Run FFmpeg to split into A and B versions
ffmpeg_cmd = [
    "ffmpeg",
    "-re", "-i", stream_url,
    
    # Version B gets a dual-polarity global watermark:
    # 1. 8% Brightness bump on Columns 1 and 3
    # 2. 8% Darkness bump on Columns 2 and 4
    # This guarantees the mathematical difference ALWAYS increases,
    # and is completely invisible to the human eye.
    "-filter_complex", 
    "[0:v]split=2[in_a][in_b];"
    "[in_a]copy[out_a];"
    "[in_b]drawbox=x=0:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
    "drawbox=x=iw/2:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
    "drawbox=x=iw/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill,"
    "drawbox=x=iw*3/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill[out_b]",
    
    # Version A output
    "-map", "[out_a]", "-map", "0:a?",
    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-g", "60", # Force keyframe every 2s for precise chunking
    "-c:a", "copy",
    "-hls_time", "2", 
    "-hls_list_size", "5", # Keep only last 5 chunks
    "-hls_flags", "delete_segments+append_list",
    "-f", "hls", f"{LIVE_CHUNKS_A}/live.m3u8",
    
    # Version B output
    "-map", "[out_b]", "-map", "0:a?",
    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-g", "60",
    "-c:a", "copy",
    "-hls_time", "2", 
    "-hls_list_size", "5", 
    "-hls_flags", "delete_segments+append_list",
    "-f", "hls", f"{LIVE_CHUNKS_B}/live.m3u8"
]

subprocess.run(ffmpeg_cmd)
