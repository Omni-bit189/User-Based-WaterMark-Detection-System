# User-Based Forensic Watermark Detection System

An end-to-end, multi-tenant forensic watermarking system designed to protect video streams (VOD and Live) against piracy. The system invisibly embeds unique user and platform identifiers into the video stream in real-time, allowing administrators to mathematically extract the exact identity of a user who leaked or screen-recorded the content.

## Architecture

This project consists of two main components:

### 1. Watermark Creator (The Streaming Platform)
A full-stack application that streams uniquely watermarked content to users.
- **Frontend:** Built with Flutter. A simple interface where users log in and view an HLS video stream.
- **Backend:** Built with FastAPI and PostgreSQL. Handles user authentication and dynamic HLS manifest generation.
- **Video Engine:** Uses `FFmpeg` (`live_proxy.py`) to ingest a live stream and transcode it into two parallel HLS streams (Version A and Version B).
  - **Version A:** The unmodified video chunks.
  - **Version B:** Video chunks with an invisible **Dual-Polarity Global Watermark** applied.
- **Payload Routing:** When a user requests the stream, the backend converts their `(Platform ID, User ID)` into a robust 48-bit binary payload. It dynamically constructs a custom `.m3u8` playlist for that specific user, seamlessly interleaving `A` and `B` chunks to embed their binary payload over time.

### 2. Forensic Extractor (`forensic_tool`)
An OpenCV-based Python script used by administrators to analyze pirated screen recordings and extract the embedded identity.
- **Auto-Cropping:** Automatically isolates the video player bounds, ignoring desktop backgrounds, UI elements, and scaling artifacts.
- **Signal Processing:** Analyzes the global dual-polarity difference between columns to detect the invisible watermark, regardless of the underlying video content.
- **Run-Length Decoding:** Eliminates "Clock Drift" caused by video buffering, network stuttering, or frame drops in the pirated recording, ensuring perfect bit synchronization.
- **Extraction:** Reconstructs the 48-bit payload, verifies the Sync Word, and outputs the exact `Platform ID` and `User ID` responsible for the leak.

## Invisible Dual-Polarity Watermarking
Unlike traditional visible watermarks or fragile steganography, this system uses a spatial differential signal:
- The video is divided into 4 vertical columns.
- Version B adds a subtle 8% brightness bump to Columns 1 & 3, and an 8% darkness bump to Columns 2 & 4.
- This creates a mathematical difference that is completely invisible to the human eye but extremely robust against video compression, screen recording, and varying lighting conditions (e.g., day/night cycles in the video content).

## Setup & Running

### Prerequisites
- Python 3.9+
- Flutter SDK
- FFmpeg (installed and added to system PATH)
- PostgreSQL
- Streamlink (for live stream testing)

### Backend Setup
1. Navigate to `watermark_creator/backend`.
2. Install dependencies: `pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and fill in your PostgreSQL database credentials.
4. Run the live proxy to generate the A/B video chunks:
   ```bash
   python live_proxy.py
   ```
5. In a separate terminal, start the FastAPI server:
   ```bash
   uvicorn main:app --reload
   ```

### Frontend Setup
1. Navigate to `watermark_creator/`.
2. Run the Flutter app:
   ```bash
   flutter run -d chrome
   ```

### Forensic Extraction
1. Record a 2-minute video of the Flutter app streaming the content (simulate a pirated screen recording).
2. Run the extractor:
   ```bash
   python forensic_tool/extractor.py "path_to_recording.mp4"
   ```

## Disclaimer
This project is for educational and research purposes (GDSC Project).
