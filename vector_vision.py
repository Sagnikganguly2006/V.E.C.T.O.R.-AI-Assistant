import os
import io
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
        """Takes a fast snapshot of your primary monitor in memory."""
        if self.senses:
            self.senses.speak("Scanning active monitor...")

        try:
            screenshot = ImageGrab.grab()
            img_byte_arr = io.BytesIO()
            screenshot.save(img_byte_arr, format="JPEG", quality=75)
            return img_byte_arr.getvalue()
        except Exception as e:
            print(f"[Optic Sensor Error]: {e}")
            return None

    def analyze_screen(self, question):
        """Captures the screen and analyzes it with Gemini 3.5 Flash-Lite."""
        if not self.client:
            return "My vision system is offline. Please check GEMINI_API_KEY in .env."

        image_bytes = self.capture_screen()
        if not image_bytes:
            return "I am unable to access my optical sensors at this time."

        if self.senses:
            self.senses.speak("Processing visual data...")

        try:
            response = self.client.models.generate_content(
                model=self.vision_model,
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                    question,
                ],
            )
            return response.text or "No visual details returned."
        except Exception as e:
            print(f"[Vision Error - {self.vision_model}]: {e}")
            return "I encountered an error while trying to process the visual data."