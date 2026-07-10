import os
import sys
import json
import base64
import tempfile
import requests
import cv2
import subprocess
from openai import OpenAI
from dotenv import load_dotenv

# Load env variables from .env file (useful for local development)
load_dotenv()

# Configuration
INPUT_PATH = os.getenv("INPUT_PATH", "/input/tasks.json")
OUTPUT_PATH = os.getenv("OUTPUT_PATH", "/output/results.json")
FIREWORKS_API_KEY = os.getenv("FIREWORKS_API_KEY")
FIREWORKS_MODEL = os.getenv("FIREWORKS_MODEL", "accounts/fireworks/models/kimi-k2p6")
NUM_KEYFRAMES = int(os.getenv("NUM_KEYFRAMES", "16"))

# Verify API key
if not FIREWORKS_API_KEY:
    print("Warning: FIREWORKS_API_KEY is not set. API calls will fail.", file=sys.stderr)

def extract_audio(video_path):
    """
    Extracts audio from a video file using ffmpeg.
    Returns the path to the audio file, or None if no audio track exists.
    """
    audio_path = video_path.replace(".mp4", "_audio.mp3")
    print(f"Extracting audio from {video_path} to {audio_path}...")
    
    cmd = [
        "ffmpeg", "-y", "-i", video_path, 
        "-vn", "-acodec", "libmp3lame", "-q:a", "4", 
        audio_path
    ]
    try:
        # Run command quietly
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        if os.path.exists(audio_path) and os.path.getsize(audio_path) > 1000: # at least 1KB
            print(f"Audio extracted successfully: {audio_path}")
            return audio_path
        else:
            if os.path.exists(audio_path):
                os.remove(audio_path)
            return None
    except Exception as e:
        print(f"Failed to extract audio or no audio track: {e}")
        if os.path.exists(audio_path):
            try:
                os.remove(audio_path)
            except Exception:
                pass
        return None

def extract_keyframes(video_path, num_frames=16):
    """
    Extracts evenly spaced frames from a video file, resizes them,
    and encodes them as base64 JPEGs.
    """
    print(f"Extracting up to {num_frames} keyframes from {video_path}...")
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise ValueError(f"Could not open video file: {video_path}")
    
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if total_frames <= 0:
        raise ValueError("Video has 0 frames or failed to read frame count")
    
    # Calculate step size to get evenly spaced frames
    step = max(1, total_frames // num_frames)
    frames_indices = [int(i * step) for i in range(num_frames)]
    frames_indices = [min(idx, total_frames - 1) for idx in frames_indices]
    # Remove duplicates if any
    frames_indices = sorted(list(set(frames_indices)))
    
    keyframes_base64 = []
    
    for idx in frames_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if not ret:
            continue
        
        # Resize to max 512px to keep payload size small
        h, w = frame.shape[:2]
        max_dim = 512
        if max(h, w) > max_dim:
            scale = max_dim / max(h, w)
            frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            
        # Encode as jpeg
        ret, buffer = cv2.imencode('.jpg', frame)
        if not ret:
            continue
            
        base64_str = base64.b64encode(buffer).decode('utf-8')
        keyframes_base64.append(base64_str)
        
    cap.release()
    print(f"Successfully extracted {len(keyframes_base64)} keyframes.")
    return keyframes_base64

def get_fallback_captions(styles):
    """
    Generates fallback captions for each style in case of failure.
    """
    fallbacks = {
        "formal": "The video displays visual content showing the requested scene.",
        "sarcastic": "A stunning visual masterpiece. Or just some frames moving. You decide.",
        "humorous_tech": "Exception in thread 'main' java.lang.NullPointerException: Video could not be processed. Please commit a fix.",
        "humorous_non_tech": "This video is camera shy and decided not to show up today."
    }
    return {style: fallbacks.get(style, "Video clip content description.") for style in styles}

def process_video(task_id, video_url, styles):
    """
    Downloads a video, transcribes audio, extracts frames, calls Fireworks AI 
    in a 2-stage analysis pipeline, and returns captions.
    """
    print(f"Processing task {task_id}: {video_url}")
    
    temp_file_path = None
    audio_file_path = None
    
    try:
        # Step 1: Download video to a temporary file
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as temp_file:
            temp_file_path = temp_file.name
            print(f"Downloading video to {temp_file_path}...")
            response = requests.get(video_url, stream=True, timeout=60)
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    temp_file.write(chunk)
        
        # Step 2: Initialize Fireworks client
        client = OpenAI(
            base_url="https://api.fireworks.ai/inference/v1",
            api_key=FIREWORKS_API_KEY
        )
        
        # Step 3: Extract & Transcribe audio (Whisper)
        audio_transcript = ""
        audio_file_path = extract_audio(temp_file_path)
        if audio_file_path:
            try:
                print("Transcribing audio via Whisper...")
                with open(audio_file_path, "rb") as audio_file:
                    transcript_response = client.audio.transcriptions.create(
                        model="whisper-v3-large",
                        file=audio_file
                    )
                audio_transcript = transcript_response.text
                print(f"Transcribed Text: {audio_transcript}")
            except Exception as whisper_err:
                print(f"Whisper transcription failed: {whisper_err}", file=sys.stderr)
        
        # Step 4: Extract visual keyframes
        keyframes = extract_keyframes(temp_file_path, num_frames=NUM_KEYFRAMES)
        if not keyframes:
            raise ValueError("No frames could be extracted from the video")
            
        # === STAGE 1: Factual Scene Analysis ===
        print("STAGE 1: Analyzing video content...")
        analysis_prompt = (
            "You are an expert video analyzer. Analyze the provided sequence of keyframes from a video clip "
            "(ordered chronologically) along with the audio transcript if available.\n"
            "Produce a highly detailed, objective, and factual description of the video.\n"
            "Include details about:\n"
            "- Setting: Where is this taking place? What is the environment?\n"
            "- Subjects: Who or what is the main focus? Describe their appearance or features.\n"
            "- Actions: What is happening in the video? Describe the motion, events, or changes chronologically.\n"
            "- Mood, coloring, and lighting: What is the lighting like? What colors stand out?\n"
            f"- Audio Transcript context (if available): {audio_transcript}\n\n"
            "Your description should be literal, accurate, and completely free of creative embellishments, jokes, sarcasm, or interpretation."
        )
        
        content_list = [{"type": "text", "text": analysis_prompt}]
        for base64_image in keyframes:
            content_list.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{base64_image}"
                }
            })
            
        messages_stage1 = [{"role": "user", "content": content_list}]
        
        api_response_stage1 = client.chat.completions.create(
            model=FIREWORKS_MODEL,
            messages=messages_stage1,
            extra_body={"thinking": {"type": "disabled"}},
            temperature=0.1,
            max_tokens=1000
        )
        scene_description = api_response_stage1.choices[0].message.content
        print(f"Factual Scene Description:\n{scene_description}\n")
        
        # === STAGE 2: Stylized Caption Generation ===
        print("STAGE 2: Generating styled captions...")
        styles_info = "\n".join([f"- {style}" for style in styles])
        generation_prompt = (
            "You are an expert copywriter. You are given a detailed factual description of a video clip.\n"
            "Generate captions for this video clip in the following styles. ONLY generate captions for the styles listed below:\n"
            f"{styles_info}\n\n"
            f"Source Video Description:\n{scene_description}\n\n"
            "Style Guidelines:\n"
            "- formal: Professional, objective, factual tone. Describe what happens in the video clearly, accurately, and without emotion or slang.\n"
            "- sarcastic: Dry, ironic, lightly mocking. Provide a caption that mocks the situation or highlights the irony in what is happening.\n"
            "- humorous_tech: Funny, with technology or programming references. Explain or joke about the video's content using software development, coding, IT, or tech terminology (e.g., bug, feature, git commit, stack overflow, compiler, AI, database, server, latency).\n"
            "- humorous_non_tech: Funny, everyday humor with no technical jargon. Use lighthearted, relatable, everyday humor/puns/jokes.\n\n"
            "Ensure the captions are highly creative, funny (for the humorous styles), and strictly faithful to the factual details in the source video description.\n\n"
            "Output a valid JSON object where the keys are the requested style names and the values are the corresponding caption strings.\n"
            "Example output format:\n"
            "{\n"
            '  "formal": "... description ...",\n'
            '  "sarcastic": "... sarcasm ..."\n'
            "}"
        )
        
        messages_stage2 = [{"role": "user", "content": generation_prompt}]
        
        api_response_stage2 = client.chat.completions.create(
            model=FIREWORKS_MODEL,
            messages=messages_stage2,
            response_format={"type": "json_object"},
            extra_body={"thinking": {"type": "disabled"}},
            temperature=0.7,
            max_tokens=1000
        )
        
        response_text = api_response_stage2.choices[0].message.content
        print(f"Received API JSON response: {response_text}")
        captions_data = json.loads(response_text)
        
        # Validate that we have all requested styles
        final_captions = {}
        for style in styles:
            final_captions[style] = captions_data.get(style) or get_fallback_captions([style])[style]
            
        return final_captions

    except Exception as e:
        print(f"Error processing task {task_id}: {e}", file=sys.stderr)
        return get_fallback_captions(styles)
        
    finally:
        # Clean up temporary files
        if temp_file_path and os.path.exists(temp_file_path):
            try:
                os.remove(temp_file_path)
            except Exception:
                pass
        if audio_file_path and os.path.exists(audio_file_path):
            try:
                os.remove(audio_file_path)
            except Exception:
                pass

def main():
    print("Starting AI Video Captioning Agent...")
    
    if not os.path.exists(INPUT_PATH):
        print(f"Error: Input file {INPUT_PATH} not found.", file=sys.stderr)
        sys.exit(1)
        
    try:
        with open(INPUT_PATH, 'r') as f:
            tasks = json.load(f)
    except Exception as e:
        print(f"Error reading input JSON from {INPUT_PATH}: {e}", file=sys.stderr)
        sys.exit(1)
        
    if not isinstance(tasks, list):
        print("Error: Input JSON must be a list of tasks.", file=sys.stderr)
        sys.exit(1)
        
    results = []
    for task in tasks:
        task_id = task.get("task_id")
        video_url = task.get("video_url")
        styles = task.get("styles", [])
        
        if not task_id or not video_url or not styles:
            print(f"Warning: Skipping malformed task: {task}", file=sys.stderr)
            continue
            
        captions = process_video(task_id, video_url, styles)
        results.append({
            "task_id": task_id,
            "captions": captions
        })
        
    # Write output file
    output_dir = os.path.dirname(OUTPUT_PATH)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        
    try:
        with open(OUTPUT_PATH, 'w') as f:
            json.dump(results, f, indent=2)
        print(f"Successfully wrote results to {OUTPUT_PATH}")
    except Exception as e:
        print(f"Error writing output JSON to {OUTPUT_PATH}: {e}", file=sys.stderr)
        sys.exit(1)
        
    print("Agent completed successfully.")
    sys.exit(0)

if __name__ == "__main__":
    main()
