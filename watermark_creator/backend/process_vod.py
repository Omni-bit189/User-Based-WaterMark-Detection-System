import subprocess
import os
import sys
import shutil
from pathlib import Path

def process_video(input_path):
    """
    Takes an input video, chunks it into 2-second segments, and creates two versions:
    - Version A: Original video chunks.
    - Version B: Chunks with the invisible forensic watermark.
    
    The chunks are stored in static/chunks/<video_name>/A/ and static/chunks/<video_name>/B/
    """
    # Get absolute path of input
    input_path = os.path.abspath(input_path)
    if not os.path.exists(input_path):
        print(f"Error: File '{input_path}' not found.")
        return

    # Get backend directory
    backend_dir = Path(__file__).resolve().parent
    static_dir = backend_dir / "static"
    
    # Get filename without extension for the folder name
    # We replace spaces with underscores to make it URL-friendly
    video_name = os.path.splitext(os.path.basename(input_path))[0].replace(" ", "_")
    
    # Define paths
    base_dir = static_dir / "chunks" / video_name
    dir_a = base_dir / "A"
    dir_b = base_dir / "B"
    
    # Create directories
    print(f"--- Processing VOD: {video_name} ---")
    for folder in [dir_a, dir_b]:
        if folder.exists():
            print(f"Cleaning up existing folder: {folder}")
            shutil.rmtree(folder)
        folder.mkdir(parents=True, exist_ok=True)
    
    print(f"Target directory: {base_dir}")
    print("Starting FFmpeg A/B Watermarking process...")
    
    # FFmpeg command
    # -g 60 ensures keyframes every 2s (at 30fps) for precise HLS chunking
    ffmpeg_cmd = [
        "ffmpeg",
        "-i", input_path,
        "-filter_complex", 
        "[0:v]split=2[in_a][in_b];"
        "[in_a]copy[out_a];"
        "[in_b]drawbox=x=0:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
        "drawbox=x=iw/2:y=0:w=iw/4:h=ih:color=white@0.08:t=fill,"
        "drawbox=x=iw/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill,"
        "drawbox=x=iw*3/4:y=0:w=iw/4:h=ih:color=black@0.08:t=fill[out_b]",
        
        # Version A output
        "-map", "[out_a]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-g", "60",
        "-c:a", "aac", "-b:a", "128k",
        "-hls_time", "2", 
        "-hls_list_size", "0", 
        "-f", "hls", str(dir_a / "index.m3u8"),
        
        # Version B output
        "-map", "[out_b]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-g", "60",
        "-c:a", "aac", "-b:a", "128k",
        "-hls_time", "2", 
        "-hls_list_size", "0", 
        "-f", "hls", str(dir_b / "index.m3u8")
    ]
    
    try:
        subprocess.run(ffmpeg_cmd, check=True)
        print(f"\nSUCCESS!")
        print(f"Video '{video_name}' is now chunked and watermarked.")
        print(f"You can stream it using the Asset ID: {video_name}")
    except subprocess.CalledProcessError as e:
        print(f"\nError: FFmpeg failed with exit code {e.returncode}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python process_vod.py <path_to_video>")
    else:
        process_video(sys.argv[1])
