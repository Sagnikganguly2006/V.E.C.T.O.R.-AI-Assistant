import vector_platform as vp
import io
import os
import re
try:
    import pyautogui
except Exception:
    pyautogui = None
from PIL import Image
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()


# ==========================================
# SCREEN VISION & PIXEL COORDINATE ANALYZER
# ==========================================
class VectorVision:
    def __init__(self, senses_module):
        self.senses = senses_module
        self.api_key = os.getenv("GEMINI_API_KEY")
        self.client = (
            genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=35000),
            )
            if self.api_key
            else None
        )

        raw_models = os.getenv("VECTOR_VISION_MODEL", "gemini-3.1-flash-lite")
        self.vision_models = [m.strip() for m in raw_models.split(",") if m.strip()]
        if "gemma-4-31b-it" not in self.vision_models:
            self.vision_models.append("gemma-4-31b-it")

    def _encode_for_model(self, raw_img: Image.Image, model_name: str) -> bytes:
        """Compresses screenshots lighter for Gemma 4 to stay under its 16K TPM limit."""
        is_gemma = "gemma" in model_name.lower()
        max_w = 1024 if is_gemma else 1600
        quality = 70 if is_gemma else 82

        img = raw_img.convert("RGB")
        if img.width > max_w:
            scale = max_w / float(img.width)
            img = img.resize((max_w, int(img.height * scale)), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    def _convert_normalized_points(self, text: str, width: int, height: int) -> str:
        """Converts any [y, x] 0-1000 points returned by the model into exact screen pixels (x, y)."""
        def _replace(match):
            ny = max(0, min(1000, int(match.group(1))))
            nx = max(0, min(1000, int(match.group(2))))
            px = int(round((nx / 1000.0) * (width - 1)))
            py = int(round((ny / 1000.0) * (height - 1)))
            return f"pixel coordinates (x={px}, y={py})"

        return re.sub(r"\[\s*(\d{1,4})\s*,\s*(\d{1,4})\s*\]", _replace, text)

    def analyze_screen(self, question: str) -> str:
        """Captures the active monitor, answers the question, and resolves exact pixel coordinates."""
        if not self.client:
            return "Vision system offline: GEMINI_API_KEY missing in .env."

        clean_q = (question or "Describe what is currently on the screen.").strip()
        if self.senses:
            self.senses.speak("Scanning active screen...")

        try:
            raw_img = pyautogui.screenshot()
            width, height = raw_img.size
        except Exception as e:
            if vp.IS_LINUX and vp.os.environ.get("XDG_SESSION_TYPE") == "wayland":
                return f"Failed to capture screenshot on Wayland ({e}). Switch login to GNOME on Xorg for screen vision."
            return f"Failed to capture screenshot: {e}"

        prompt = (
            f"User question about the current desktop screen (resolution {width}x{height}): {clean_q}\n\n"
            "Instructions:\n"
            "- Answer clearly and concisely.\n"
            "- If the user asks to find or click any button, icon, input box, or UI element, "
            "include its center position as [y, x] on a 0 to 1000 normalized scale (y=0 top, x=0 left)."
        )

        last_err = None
        for model_name in self.vision_models:
            try:
                img_bytes = self._encode_for_model(raw_img, model_name)
                resp = self.client.models.generate_content(
                    model=model_name,
                    contents=[
                        types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                        prompt,
                    ],
                    config=types.GenerateContentConfig(temperature=0.1),
                )
                raw_text = (resp.text or "").strip()
                if not raw_text:
                    continue
                return self._convert_normalized_points(raw_text, width, height)
            except Exception as e:
                last_err = e
                if self.senses:
                    self.senses.speak(f"{model_name} busy/limit hit. Switching vision backup...")
                continue

        return f"Screen analysis failed across all configured models: {last_err}"