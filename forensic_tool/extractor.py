import cv2
import sys
import numpy as np

def find_video_bounding_box(filepath):
    cap = cv2.VideoCapture(filepath)
    
    # Skip the first 150 frames (5 seconds) to allow any Flutter UI animations 
    # (fade-ins, scaling) to finish. We ONLY want to detect the moving video!
    for _ in range(150):
        ret, prev = cap.read()
        if not ret: 
            cap.release()
            return None
            
    ret, prev = cap.read()
    if not ret: 
        cap.release()
        return None
        
    prev_gray = cv2.cvtColor(prev, cv2.COLOR_BGR2GRAY)
    motion_mask = np.zeros_like(prev_gray)
    
    # Sample 60 frames to find the motion (the video player)
    for _ in range(60):
        ret, frame = cap.read()
        if not ret: break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        diff = cv2.absdiff(gray, prev_gray)
        _, thresh = cv2.threshold(diff, 10, 255, cv2.THRESH_BINARY)
        motion_mask = cv2.bitwise_or(motion_mask, thresh)
        prev_gray = gray
        
    cap.release()
    
    coords = cv2.findNonZero(motion_mask)
    if coords is not None:
        x, y, w, h = cv2.boundingRect(coords)
        return max(0, x+2), max(0, y+2), w-4, h-4
    
    return 0, 0, prev.shape[1], prev.shape[0]

def analyze_video(filepath):
    print(f"Loading pirated video: {filepath}")
    
    print("Auto-detecting video player boundaries to ignore desktop background...")
    bbox = find_video_bounding_box(filepath)
    if not bbox:
        print("Error: Could not read video.")
        return
        
    x, y, w, h = bbox
    print(f"Video Player perfectly isolated at X:{x} Y:{y} (Size: {w}x{h})")

    cap = cv2.VideoCapture(filepath)
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps == 0 or fps is None:
        fps = 30.0

    chunk_duration = 2.0
    frames_per_chunk = int(fps * chunk_duration)
    
    print(f"Video loaded. FPS: {fps:.2f}, Frames per chunk: {frames_per_chunk}")
    print("Scanning frames for invisible Dual-Polarity global watermarks...")
    
    all_diffs = []
    
    while True:
        ret, frame = cap.read()
        if not ret:
            break
            
        cropped_frame = frame[y:y+h, x:x+w]
        gray = cv2.cvtColor(cropped_frame, cv2.COLOR_BGR2GRAY)
        
        col_width = w // 4
        col1 = gray[:, 0:col_width]
        col2 = gray[:, col_width:col_width*2]
        col3 = gray[:, col_width*2:col_width*3]
        col4 = gray[:, col_width*3:w]
        
        # Version B adds white to Col 1 & 3, and black to Col 2 & 4
        watermarked_mean = (col1.mean() + col3.mean()) / 2
        reference_mean = (col2.mean() + col4.mean()) / 2
        
        diff = watermarked_mean - reference_mean
        all_diffs.append(diff)

    cap.release()
    print(f"Processed {len(all_diffs)} frames.")
    
    # Dual-polarity guarantees an extremely stable spike in the difference.
    baseline = np.median(all_diffs)
    threshold = baseline + 8.0
    print(f"Dynamic Calibration -> Baseline: {baseline:.2f}, Threshold: {threshold:.2f}")

    print("Applying Run-Length Decoding to eliminate Clock Drift...")
    
    if len(all_diffs) == 0:
        return
        
    extracted_bits = []
    current_state = '1' if all_diffs[0] > threshold else '0'
    run_length = 0
    
    for diff in all_diffs:
        state = '1' if diff > threshold else '0'
        if state == current_state:
            run_length += 1
        else:
            num_chunks = round(run_length / frames_per_chunk)
            if num_chunks > 0:
                extracted_bits.append(current_state * num_chunks)
            current_state = state
            run_length = 1
            
    num_chunks = round(run_length / frames_per_chunk)
    if num_chunks > 0:
        extracted_bits.append(current_state * num_chunks)
        
    binary_string = "".join(extracted_bits)
    print(f"\nExtraction Complete!\nRaw Binary Sequence: {binary_string}")
    
    sync_word = "11110000"
    start_idx = binary_string.find(sync_word)
    
    if start_idx == -1:
        print("\n[!] Error: Sync word not found. The clip may be too short, or not watermarked.")
        return
        
    if len(binary_string) < start_idx + 48:
        print(f"\n[!] Error: Found sync word, but clip is too short to contain the full 48-bit payload.")
        print(f"Need 48 bits, found {len(binary_string) - start_idx} bits.")
        return
        
    payload = binary_string[start_idx : start_idx + 48]
    
    platform_bin = payload[8:16]
    user_bin = payload[16:48]
    
    platform_id = int(platform_bin, 2)
    user_id = int(user_bin, 2)
    
    print("\n" + "="*50)
    print("🚨 FORENSIC MATCH FOUND 🚨")
    print("="*50)
    print(f"Sync Word   : {sync_word}")
    print(f"Platform ID : {platform_id} (Binary: {platform_bin})")
    print(f"User ID     : {user_id} (Binary: {user_bin})")
    print("="*50)
    print(f"Action: Trigger webhook to ban User {user_id} on Platform {platform_id}.")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python extractor.py <path_to_pirated_video.mp4>")
    else:
        analyze_video(sys.argv[1])
