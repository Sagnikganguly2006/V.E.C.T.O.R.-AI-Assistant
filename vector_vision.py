import os
import io
import re
import json
from dotenv import load_dotenv
from PIL import ImageGrab
from google import genai
from google.genai import types

load_dotenv()


class VectorVision:
    def __init__(self, senses_module):
        self.senses = senses_module
        self.api_key = os.getenv("GEMINI_API_KEY")
        self.client = (
            genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=15000),
            )
            if self.api_key
            else None
        )
        self.vision_model = "gemini-3.5-flash-lite"

    def capture_screen(self):
        """Takes a fast snapshot of your primary monitor in memory and returns (bytes, width, height)."""
        if self.senses:
            self.senses.speak("Scanning active monitor...")

        try:
            screenshot = ImageGrab.grab()
            width, height = screenshot.size
            img_byte_arr = io.BytesIO()
            screenshot.save(img_byte_arr, format="JPEG", quality=80)
            return img_byte_arr.getvalue(), width, height
        except Exception as e:
            print(f"[Optic Sensor Error]: {e}")
            return None, 0, 0

    def _convert_normalized_points(self, raw_text, width, height):
        """Converts Gemini's [y, x] 0-1000 normalized points into exact screen pixel (x, y) coordinates."""
        if not raw_text or width <= 0 or height <= 0:
            return raw_text

        match = re.search(r'"point"\s*:\s*\[\s*(\d+)\s*,\s*(\d+)\s*\]', raw_text)
        if not match:
            return raw_text

        norm_y = int(match.group(1))
        norm_x = int(match.group(2))
        pixel_x = round((norm_x / 1000.0) * width)
        pixel_y = round((norm_y / 1000.0) * height)
        return f"Target located at exact screen pixel coordinates: x={pixel_x}, y={pixel_y} (screen resolution {width}x{height})."

    def analyze_screen(self, question):
        """Captures the screen and analyzes it with Gemini 3.5 Flash-Lite."""
        if not self.client:
            return "My vision system is offline. Please check GEMINI_API_KEY in .env."

        image_bytes, width, height = self.capture_screen()
        if not image_bytes:
            return "I am unable to access my optical sensors at this time."

        if self.senses:
            self.senses.speak("Processing visual data...")

        prompt = (
            f"{question}\n"
            f"(Note: If returning a coordinate point, also describe the exact UI label and state.)"
        )

        try:
            response = self.client.models.generate_content(
                model=self.vision_model,
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                    prompt,
                ],
            )
            raw_reply = response.text or "No visual details returned."
            return self._convert_normalized_points(raw_reply, width, height)
        except Exception as e:
            print(f"[Vision Error - {self.vision_model}]: {e}")
            return "I encountered an error while trying to process the visual data."