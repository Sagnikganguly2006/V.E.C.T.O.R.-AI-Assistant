import vector_platform as vp
import io
import json
import os
import re
import time
import ctypes
import subprocess
import threading
try:
    import pyautogui
except Exception:
    pyautogui = None
import pyperclip
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFont, ImageChops, ImageStat
from google import genai
from google.genai import types

load_dotenv()

VK_ESCAPE = 0x1B
user32 = ctypes.windll.user32 if vp.IS_WINDOWS else None


def _load_model_list(env_key: str, default_csv: str) -> list:
    raw = os.getenv(env_key, default_csv)
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or [m.strip() for m in default_csv.split(",") if m.strip()]


# ==========================================
# UNIVERSAL AUTONOMOUS VISION-ACTION AGENT
# ==========================================
class VectorAgent:
    """
    Universal Autonomous Vision-Action Agent (See -> Decide -> Act -> Verify).
    Features active-window focus protection, repeated-action loop guard,
    SSL warning guard, and strict two-word voice 'Stop Vector' / Escape / top-left corner interruption.
    """

    def __init__(self, senses_module, controls_module):
        self.senses = senses_module
        self.controls = controls_module
        self.api_key = os.getenv("GEMINI_API_KEY")
        self.client = (
            genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=45000),
            )
            if self.api_key
            else None
        )
        self.models = _load_model_list(
            "VECTOR_AGENT_MODELS",
            "gemini-3.1-flash-lite,gemma-4-31b-it,gemma-4-26b-a4b-it",
        )
        self._saved_state = None
        self._stop_requested = False
        self._stop_proc = None
        if pyautogui is not None:
            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.06

    def request_stop(self):
        self._stop_requested = True

    def _get_foreground_window_title(self) -> str:
        """Returns the live title of whichever Windows application currently has focus."""
        try:
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return ""
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value.strip()
        except Exception:
            return ""

    def _is_wrong_chat_window(self, active_title: str, goal: str, target_app: str) -> bool:
        """Prevents the agent from accidentally typing commands into Gemini or V.E.C.T.O.R.'s own console."""
        low_title = (active_title or "").lower()
        low_goal = f"{goal} {target_app}".lower()
        if not low_title:
            return False
        if ("gemini" in low_title or "chatgpt" in low_title) and ("gemini" not in low_goal and "chatgpt" not in low_goal):
            return True
        if ("v.e.c.t.o.r" in low_title or "vector mainframe" in low_title) and "vector" not in low_goal:
            return True
        return False

    def _start_voice_stop_listener(self):
        """Listens strictly for two-word stop phrases so background room speech never causes false stops."""
        self._stop_requested = False
        self._stop_voice_stop_listener()
        if not vp.IS_WINDOWS:
            return
        ps_script = (
            "try { "
            "Add-Type -AssemblyName System.Speech; "
            "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
            "$choices = New-Object System.Speech.Recognition.Choices('stop vector','vector stop','abort vector','cancel task','halt vector'); "
            "$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices); "
            "$rec.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb))); "
            "$rec.InitialSilenceTimeout = [TimeSpan]::FromSeconds(0); "
            "$rec.BabbleTimeout = [TimeSpan]::FromSeconds(0); "
            "$rec.SetInputToDefaultAudioDevice(); "
            "while ($true) { "
            "  $res = $rec.Recognize(); "
            "  if ($res -and $res.Confidence -ge 0.68) { "
            "    Write-Output ('STOP:' + $res.Text); "
            "    [Console]::Out.Flush(); "
            "    break "
            "  } "
            "} "
            "} catch {}"
        )
        try:
            self._stop_proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", ps_script],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )

            def _watch():
                proc = self._stop_proc
                if not proc or not proc.stdout:
                    return
                for line in proc.stdout:
                    if line.strip().startswith("STOP:"):
                        self._stop_requested = True
                        break

            threading.Thread(target=_watch, daemon=True).start()
        except Exception:
            self._stop_proc = None

    def _stop_voice_stop_listener(self):
        proc = self._stop_proc
        self._stop_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _is_emergency_stop_triggered(self) -> str:
        """Checks voice 'Stop Vector', Escape key, or top-left mouse failsafe corner (0, 0)."""
        if self._stop_requested:
            return "Voice stop received: halted immediately."
        try:
            if vp.is_escape_pressed():
                return "Emergency stop: Escape key pressed."
            pos = pyautogui.position()
            if pos.x <= 4 and pos.y <= 4:
                return "Emergency stop: Mouse moved to top-left failsafe corner."
        except Exception:
            pass
        return ""

    def _capture_annotated_screen(self):
        raw_img = pyautogui.screenshot()
        width, height = raw_img.size

        annotated = raw_img.copy().convert("RGBA")
        overlay = Image.new("RGBA", annotated.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        try:
            font = ImageFont.load_default()
        except Exception:
            font = None

        for norm in range(100, 1000, 100):
            px = int((norm / 1000.0) * width)
            py = int((norm / 1000.0) * height)
            is_major = norm in (250, 500, 750)
            line_color = (255, 95, 70, 85) if is_major else (180, 200, 220, 45)
            draw.line([(px, 0), (px, height)], fill=line_color, width=1)
            draw.line([(0, py), (width, py)], fill=line_color, width=1)

            draw.rectangle([px + 2, 2, px + 34, 15], fill=(15, 20, 30, 175))
            draw.text((px + 4, 3), str(norm), fill=(255, 220, 120, 235), font=font)

            draw.rectangle([2, py + 2, 34, py + 15], fill=(15, 20, 30, 175))
            draw.text((4, py + 3), str(norm), fill=(255, 220, 120, 235), font=font)

        try:
            cx, cy = pyautogui.position()
            draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline=(46, 220, 120, 230), width=2)
        except Exception:
            pass

        composited = Image.alpha_composite(annotated, overlay).convert("RGB")
        return composited, raw_img, width, height

    def _encode_screen_for_model(self, composited_pil: Image.Image, model_name: str) -> bytes:
        is_gemma = "gemma" in model_name.lower()
        max_width = 1024 if is_gemma else 1920
        quality = 70 if is_gemma else 82

        img = composited_pil
        if img.width > max_width:
            scale = max_width / float(img.width)
            img = img.resize((max_width, int(img.height * scale)), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    def _screen_changed(self, prev_img: Image.Image, curr_img: Image.Image) -> bool:
        if prev_img is None or curr_img is None:
            return True
        try:
            small_prev = prev_img.resize((320, 180)).convert("L")
            small_curr = curr_img.resize((320, 180)).convert("L")
            diff = ImageChops.difference(small_prev, small_curr)
            stat = ImageStat.Stat(diff)
            return stat.mean[0] > 0.65
        except Exception:
            return True

    def _norm_to_pixel(self, norm_val: int, max_dim: int) -> int:
        clamped = max(0, min(1000, int(norm_val)))
        return int(round((clamped / 1000.0) * (max_dim - 1)))

    def _parse_json_decision(self, raw_text: str) -> dict:
        text = (raw_text or "").strip()
        fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
        if fenced:
            text = fenced.group(1)
        else:
            brace = re.search(r"(\{[\s\S]*\})", text)
            if brace:
                text = brace.group(1)
        return json.loads(text)

    def _action_signature(self, step: dict) -> str:
        act = (step.get("action") or "").lower().strip()
        if act in {"click", "double_click", "right_click"}:
            rx = int(step.get("x", 0)) // 25
            ry = int(step.get("y", 0)) // 25
            return f"{act}:{rx},{ry}"
        if act == "drag":
            return f"drag:{int(step.get('x1', 0)) // 25},{int(step.get('y1', 0)) // 25}->{int(step.get('x2', 0)) // 25},{int(step.get('y2', 0)) // 25}"
        if act == "type":
            txt = str(step.get("text") or "").strip().lower()[:30]
            return f"type:{txt}"
        if act == "hotkey":
            return f"hotkey:{str(step.get('keys') or '').strip().lower()}"
        if act == "press_key":
            return f"key:{str(step.get('key') or '').strip().lower()}"
        return act

    def _decide_next_step(
        self,
        goal: str,
        active_window: str,
        composited_pil: Image.Image,
        history: list,
        screen_unchanged_warning: bool,
    ) -> dict:
        unchanged_note = (
            "WARNING: The previous action produced almost NO visual change on screen. "
            "Do NOT repeat the same action—try dragging onto the canvas, using a keyboard shortcut, or returning status='need_user'.\n"
            if screen_unchanged_warning
            else ""
        )

        system_prompt = (
            "You are V.E.C.T.O.R.'s Universal GUI Vision-Action Controller.\n"
            "You see the user's live Windows screen overlaid with a 0..1000 coordinate grid (x=0 left to 1000 right, y=0 top to 1000 bottom) and a green circle at the current cursor.\n"
            "Complete the user's GOAL step by step by returning ONLY a single valid JSON object.\n\n"
            "SUPPORTED ACTIONS (pick ONE per turn):\n"
            '1. {"status": "acting", "thought": "why", "action": "click", "x": 500, "y": 300}\n'
            '2. {"status": "acting", "thought": "why", "action": "double_click", "x": 500, "y": 300}\n'
            '3. {"status": "acting", "thought": "why", "action": "right_click", "x": 500, "y": 300}\n'
            '4. {"status": "acting", "thought": "why", "action": "drag", "x1": 200, "y1": 300, "x2": 600, "y2": 450}\n'
            '5. {"status": "acting", "thought": "why", "action": "type", "text": "hello world", "press_enter": true, "x": 500, "y": 300}\n'
            '6. {"status": "acting", "thought": "why", "action": "hotkey", "keys": "ctrl+s"}\n'
            '7. {"status": "acting", "thought": "why", "action": "press_key", "key": "enter"}\n'
            '8. {"status": "acting", "thought": "why", "action": "scroll", "clicks": -400, "x": 500, "y": 500}\n'
            '9. {"status": "acting", "thought": "why", "action": "wait", "seconds": 1.5}\n'
            '10. {"status": "done", "thought": "summary of what was accomplished"}\n'
            '11. {"status": "need_user", "question": "clear question to ask the Boss", "thought": "what is done so far and why pausing"}\n\n'
            "SAFETY & ACCURACY RULES:\n"
            "- Always check ACTIVE WINDOW TITLE first. If the wrong app or a chat website like Gemini/ChatGPT is open instead of the target app, immediately return status='need_user'—NEVER type task instructions into an AI chat box.\n"
            "- NEVER bypass browser SSL/Privacy warnings ('Your connection is not private', 'Privacy error', 'Advanced -> Proceed unsafe'). Return status='need_user' so the Boss can verify the URL.\n"
            "- If a web editor shows a browser zoom warning, use hotkey 'ctrl+0' to reset zoom immediately.\n"
            "- On circuit or design editors (like CircuitLab or Cirkit Designer), if clicking a sidebar icon does not place a component, use 'drag' from the sidebar icon onto the canvas.\n"
            "- Do NOT repeat the exact same click or type more than twice; if a control isn't responding, try another method or return status='need_user'.\n"
            "- Preserve exact numbers and component values from GOAL (never alter values like 100 ohm to 1k ohm).\n"
            "- Always check whether GOAL is already visibly satisfied on screen; if so, return status='done'.\n"
            "- Output ONLY raw JSON. No markdown prose outside the JSON."
        )

        last_err = None
        for model_name in self.models:
            try:
                is_gemma = "gemma" in model_name.lower()
                recent_history = history[-5:] if is_gemma else history[-10:]
                history_text = "\n".join(recent_history) if recent_history else "None yet (this is step 1)."
                image_bytes = self._encode_screen_for_model(composited_pil, model_name)

                user_prompt = (
                    f"GOAL: {goal}\n"
                    f"ACTIVE WINDOW TITLE: {active_window or 'Unknown'}\n\n"
                    f"RECENT ACTION HISTORY:\n{history_text}\n\n"
                    f"{unchanged_note}"
                    "Analyze the current screenshot and return the next single JSON step."
                )

                response = self.client.models.generate_content(
                    model=model_name,
                    contents=[
                        types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                        user_prompt,
                    ],
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.1,
                    ),
                )
                return self._parse_json_decision(response.text)
            except Exception as e:
                last_err = e
                if self.senses:
                    self.senses.speak(f"{model_name} busy/limit hit, switching to next agent model...")
                continue

        raise RuntimeError(f"All desktop agent models failed: {last_err}")

    def _perform_action(self, step: dict, width: int, height: int) -> str:
        act = (step.get("action") or "").lower().strip()

        if act in {"click", "double_click", "right_click"}:
            px = self._norm_to_pixel(step.get("x", 500), width)
            py = self._norm_to_pixel(step.get("y", 500), height)
            btn = "right" if act == "right_click" else "left"
            clicks = 2 if act == "double_click" else 1
            pyautogui.click(x=px, y=py, button=btn, clicks=clicks)
            return f"{act} at ({px}, {py}) [norm {step.get('x')},{step.get('y')}]"

        if act == "drag":
            x1 = self._norm_to_pixel(step.get("x1", 300), width)
            y1 = self._norm_to_pixel(step.get("y1", 300), height)
            x2 = self._norm_to_pixel(step.get("x2", 500), width)
            y2 = self._norm_to_pixel(step.get("y2", 500), height)
            pyautogui.moveTo(x1, y1, duration=0.15)
            pyautogui.dragTo(x2, y2, duration=0.35, button="left")
            return f"drag from ({x1}, {y1}) to ({x2}, {y2})"

        if act == "type":
            if "x" in step and "y" in step and step["x"] is not None and step["y"] is not None:
                px = self._norm_to_pixel(step["x"], width)
                py = self._norm_to_pixel(step["y"], height)
                pyautogui.click(x=px, y=py)
                time.sleep(0.15)
            text = str(step.get("text") or "")
            if text:
                pyperclip.copy(text)
                time.sleep(0.08)
                pyautogui.hotkey("ctrl", "v")
            if step.get("press_enter"):
                time.sleep(0.08)
                pyautogui.press("enter")
            return f"typed '{text[:40]}' (enter={bool(step.get('press_enter'))})"

        if act == "hotkey":
            keys = str(step.get("keys") or "")
            key_list = [k.strip().lower() for k in keys.replace("+", ",").split(",") if k.strip()]
            if key_list:
                pyautogui.hotkey(*key_list)
            return f"hotkey '{keys}'"

        if act == "press_key":
            key = str(step.get("key") or "enter").strip().lower()
            pyautogui.press(key)
            return f"press_key '{key}'"

        if act == "scroll":
            if "x" in step and "y" in step and step["x"] is not None and step["y"] is not None:
                px = self._norm_to_pixel(step["x"], width)
                py = self._norm_to_pixel(step["y"], height)
                pyautogui.moveTo(px, py)
            clicks = int(step.get("clicks", -400))
            pyautogui.scroll(clicks)
            return f"scroll {clicks}"

        if act == "wait":
            sec = max(0.3, min(float(step.get("seconds", 1.0)), 6.0))
            time.sleep(sec)
            return f"waited {sec}s"

        return f"no-op ({act})"

    def run_task(
        self,
        goal: str = "",
        app_or_window: str = "",
        max_steps: int = 12,
        continue_previous: bool = False,
        user_guidance: str = "",
    ) -> str:
        if not self.client:
            return "Vision-Action Agent offline: GEMINI_API_KEY missing in .env."

        history = []
        clean_goal = (goal or "").strip()
        target_app = (app_or_window or "").strip()

        if continue_previous and self._saved_state:
            clean_goal = self._saved_state.get("goal", "") or clean_goal
            target_app = target_app or self._saved_state.get("app_or_window", "")
            history = list(self._saved_state.get("history", []))
            if user_guidance and user_guidance.strip():
                history.append(f"Boss guidance: {user_guidance.strip()}")
        elif not clean_goal:
            return "No goal specified for do_computer_task."

        steps_cap = max(1, min(int(max_steps or 12), 25))
        if self.senses:
            verb = "Resuming" if continue_previous else "Engaging"
            self.senses.speak(f"{verb} Vision-Action loop (say 'Stop Vector' or press Esc anytime)...")

        if target_app and self.controls:
            focus_res = self.controls.manage_window("focus", target=target_app)
            if focus_res.startswith("No open window matched") and not continue_previous:
                self.controls.launch_app(target_app)
                time.sleep(1.5)
            else:
                time.sleep(0.4)

        self._start_voice_stop_listener()
        prev_raw_img = None
        unchanged_streak = 0
        recent_sigs = []

        try:
            for step_num in range(1, steps_cap + 1):
                stop_reason = self._is_emergency_stop_triggered()
                if stop_reason:
                    self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                    return f"{stop_reason} Halted at step {step_num}."

                active_title = self._get_foreground_window_title()
                if self._is_wrong_chat_window(active_title, clean_goal, target_app):
                    if target_app and self.controls:
                        self.controls.manage_window("focus", target=target_app)
                        time.sleep(0.35)
                        active_title = self._get_foreground_window_title()
                    if self._is_wrong_chat_window(active_title, clean_goal, target_app):
                        self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                        return (
                            f"PAUSED_NEED_USER (step {step_num}): Active window drifted to '{active_title}', which is not the target app.\n"
                            "QUESTION FOR BOSS: Please bring the target app/tab to the front (or tell me which window name to focus), then I will continue."
                        )

                if "privacy error" in active_title.lower():
                    self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                    return (
                        f"PAUSED_NEED_USER (step {step_num}): Browser is showing a Privacy/SSL warning ('{active_title}').\n"
                        "QUESTION FOR BOSS: This website failed security verification—please verify the exact URL before I continue."
                    )

                composited_pil, raw_img, width, height = self._capture_annotated_screen()
                screen_unchanged = False
                if prev_raw_img is not None:
                    if not self._screen_changed(prev_raw_img, raw_img):
                        unchanged_streak += 1
                        screen_unchanged = True
                    else:
                        unchanged_streak = 0

                if unchanged_streak >= 3:
                    self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                    return (
                        f"PAUSED_NEED_USER: The screen did not respond to 3 consecutive actions. "
                        f"Ask the Boss how they want to proceed or if they want to adjust the window, then resume with continue_previous=True. "
                        f"Recent steps: {' | '.join(history[-3:])}"
                    )

                try:
                    decision = self._decide_next_step(clean_goal, active_title, composited_pil, history, screen_unchanged)
                except Exception as e:
                    self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                    return f"Vision-Action Agent error at step {step_num}: {e}"

                stop_reason = self._is_emergency_stop_triggered()
                if stop_reason:
                    self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                    return f"{stop_reason} Halted before step {step_num} action."

                status = (decision.get("status") or "").lower().strip()
                thought = str(decision.get("thought") or "").strip()

                if status == "done":
                    self._saved_state = None
                    if self.senses:
                        self.senses.speak("Task verified complete on screen.")
                    return f"Completed in {step_num - 1} step(s): {thought}"

                if status == "need_user":
                    question = str(decision.get("question") or thought or "How should I proceed here?").strip()
                    history.append(f"Paused at step {step_num} to ask Boss: {question}")
                    self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                    return (
                        f"PAUSED_NEED_USER (step {step_num}): {thought}\n"
                        f"QUESTION FOR BOSS: {question}\n"
                        "Ask the Boss this question now. Once they answer, call do_computer_task(continue_previous=True, user_guidance='<Boss answer>') to continue seamlessly."
                    )

                sig = self._action_signature(decision)
                recent_sigs.append(sig)
                if len(recent_sigs) >= 3 and recent_sigs[-1] == recent_sigs[-2] == recent_sigs[-3]:
                    self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
                    return (
                        f"PAUSED_NEED_USER (step {step_num}): Repeated the same action ({sig}) 3 times without advancing.\n"
                        "QUESTION FOR BOSS: This control is not responding as expected—how would you like me to proceed?"
                    )

                action_desc = self._perform_action(decision, width, height)
                step_log = f"Step {step_num}: {action_desc} ({thought})"
                history.append(step_log)
                if self.senses:
                    self.senses.speak(f"[{step_num}/{steps_cap}] {thought or action_desc}")

                prev_raw_img = raw_img
                time.sleep(0.55)

            self._saved_state = {"goal": clean_goal, "app_or_window": target_app, "history": history}
            return (
                f"PAUSED_STEP_LIMIT: Completed {steps_cap} steps for '{clean_goal}'. "
                f"Progress: {' | '.join(history[-4:])}. "
                "Ask the Boss if they want you to continue (using continue_previous=True) or make any changes."
            )
        finally:
            self._stop_voice_stop_listener()