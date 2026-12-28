import vector_platform as vp
from concurrent.futures import ThreadPoolExecutor
import ctypes
import hashlib
import io
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from dotenv import load_dotenv
from PIL import Image
from google import genai
from google.genai import types

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

load_dotenv()

VK_ESCAPE = 0x1B
user32 = ctypes.windll.user32 if vp.IS_WINDOWS else None


def _load_model_list(env_key: str, default_csv: str) -> list:
    raw = os.getenv(env_key, default_csv)
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or [m.strip() for m in default_csv.split(",") if m.strip()]


# ==========================================
# UNIVERSAL WEB & BROWSER AUTOMATION ENGINE
# ==========================================
class VectorBrowser:
    """
    Universal browser controller powered by Playwright on a dedicated single thread.
    Prefers installed Google Chrome -> Microsoft Edge -> Playwright Chromium.
    Supports any website or circuit simulator, direct Falstad ?cct= netlist loading
    with auto scope-index repair and 1-step speed control, GWT/custom menu DOM
    extraction, SSL warning guard, and strict two-word voice stop.
    """

    def __init__(self, senses_module, controls_module=None, agent_module=None):
        self.senses = senses_module
        self.controls = controls_module
        self.agent = agent_module
        self.profile_dir = os.path.join(
            os.environ.get("LocalAppData", os.path.expanduser("~")),
            "VECTOR_Browser_Profile",
        )
        os.makedirs(self.profile_dir, exist_ok=True)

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
            "VECTOR_BROWSER_MODELS",
            "gemini-3.1-flash-lite,gemma-4-31b-it,gemma-4-26b-a4b-it",
        )

        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vector_pw")
        self._pw = None
        self._context = None
        self._page = None
        self._saved_state = None
        self._last_falstad_netlist = ""
        self._last_falstad_hash = ""
        self._stop_requested = False
        self._stop_proc = None

    def request_stop(self):
        self._stop_requested = True

    def _normalize_url(self, raw_url: str) -> str:
        """Cleans explicit URLs and fixes known domain typos without forcing any specific site."""
        u = (raw_url or "").strip()
        if not u:
            return ""

        low = u.lower()
        if "circuitdesigner.com" in low:
            return "https://app.cirkitdesigner.com/project"

        bare_shortcuts = {
            "falstad": "https://www.falstad.com/circuit/circuitjs.html",
            "circuitjs": "https://www.falstad.com/circuit/circuitjs.html",
            "wokwi": "https://wokwi.com",
            "circuitlab": "https://www.circuitlab.com/editor/",
            "easyeda": "https://easyeda.com/editor",
            "tinkercad": "https://www.tinkercad.com/circuits",
            "cirkit designer": "https://app.cirkitdesigner.com/project",
            "google slides": "https://slides.google.com",
            "google docs": "https://docs.google.com",
        }
        if low in bare_shortcuts:
            return bare_shortcuts[low]

        if not u.startswith(("http://", "https://")):
            u = f"https://{u}"
        return u

    def _sanitize_falstad_netlist(self, raw_netlist: str) -> str:
        """Catches duplicate input-probe scope errors so output scopes always plot the real output probe."""
        lines = [ln.strip() for ln in raw_netlist.splitlines() if ln.strip()]
        if not lines or not lines[0].startswith("$"):
            return raw_netlist

        comp_lines = []
        scope_line_positions = []
        for i, ln in enumerate(lines[1:], start=1):
            tok = ln.split()[0]
            if tok in {"o", "38", "h"}:
                if tok == "o":
                    scope_line_positions.append(i)
            else:
                comp_lines.append(ln)

        if not scope_line_positions or not comp_lines:
            return "\n".join(lines)

        source_nodes = {}
        probe_nodes = {}
        for idx, cl in enumerate(comp_lines):
            parts = cl.split()
            if len(parts) >= 5 and parts[0] == "v":
                source_nodes[idx] = {(parts[1], parts[2]), (parts[3], parts[4])}
            elif len(parts) >= 3 and parts[0] == "O":
                probe_nodes[idx] = (parts[1], parts[2])

        scoped_targets = []
        for li in scope_line_positions:
            parts = lines[li].split()
            if len(parts) >= 2 and parts[1].isdigit():
                scoped_targets.append((li, int(parts[1]), parts))

        scoped_set = {t for _, t, _ in scoped_targets}
        scoped_source_coords = set()
        for _, t, _ in scoped_targets:
            if t in source_nodes:
                scoped_source_coords.update(source_nodes[t])

        unscoped_probes = [p_idx for p_idx in probe_nodes if p_idx not in scoped_set]
        for li, t, parts in scoped_targets:
            if t in probe_nodes and probe_nodes[t] in scoped_source_coords and unscoped_probes:
                new_target = unscoped_probes.pop(0)
                parts[1] = str(new_target)
                lines[li] = " ".join(parts)
                scoped_set.add(new_target)

        return "\n".join(lines)

    def _format_indexed_netlist(self, netlist: str) -> str:
        """Annotates Falstad lines with exact 0-based component indices so follow-up edits never miscount."""
        out = []
        comp_idx = 0
        for ln in [l.strip() for l in netlist.splitlines() if l.strip()]:
            tok = ln.split()[0]
            if tok == "$":
                out.append(f"[header] {ln}")
            elif tok in {"o", "38", "h"}:
                out.append(f"[meta]   {ln}")
            else:
                out.append(f"[{comp_idx}]      {ln}")
                comp_idx += 1
        return "\n".join(out)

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

    def _is_stop_triggered(self) -> str:
        if self._stop_requested:
            return "Voice stop received: browser automation halted."
        try:
            if vp.is_escape_pressed():
                return "Emergency stop: Escape key pressed."
        except Exception:
            pass
        return ""

    # --- Browser Session & Tab Lifecycle (Installed Chrome -> Edge -> Bundled Chromium) ---
    def _ensure_page_on_thread(self):
        if sync_playwright is None:
            return None
        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                self._page = None

        if self._pw is None:
            self._pw = sync_playwright().start()

        if self._context is None:
            base_kwargs = {
                "user_data_dir": self.profile_dir,
                "headless": False,
                "viewport": None,
                "args": ["--start-maximized"],
            }
            launch_errors = []
            for channel_opt in ("chrome", "msedge", None):
                try:
                    kwargs = dict(base_kwargs)
                    if channel_opt:
                        kwargs["channel"] = channel_opt
                    self._context = self._pw.chromium.launch_persistent_context(**kwargs)
                    if self.senses:
                        label = channel_opt.upper() if channel_opt else "Chromium"
                        self.senses.speak(f"Connected Playwright browser via {label}.")
                    break
                except Exception as err:
                    launch_errors.append(f"{channel_opt or 'bundled'}: {err}")
                    self._context = None

            if self._context is None:
                raise RuntimeError("Could not launch Chrome, Edge, or Chromium: " + " | ".join(launch_errors))

        pages = self._context.pages
        self._page = pages[0] if pages else self._context.new_page()
        return self._page

    def _close_on_thread(self):
        try:
            if self._context:
                self._context.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._page = None
        self._context = None
        self._pw = None

    def close_session(self):
        self._stop_voice_stop_listener()
        try:
            self._executor.submit(self._close_on_thread).result(timeout=4)
        except Exception:
            pass

    # --- Interactive Web Element & DOM Inspector (Includes GWT Menus like Falstad) ---
    def _extract_dom_snapshot(self, page) -> str:
        js = """
        () => {
            const selectors = [
                'a', 'button', 'input', 'textarea', 'select',
                '[role="button"]', '[role="menuitem"]', '[role="tab"]', '[contenteditable="true"]',
                '.gwt-MenuItem', '.gwt-Button', '.gwt-PushButton', '.gwt-ToggleButton',
                'td[role="menuitem"]', '[onclick]'
            ].join(', ');
            const nodes = Array.from(document.querySelectorAll(selectors));
            const out = [];
            const seen = new Set();
            let idx = 1;
            for (const el of nodes) {
                if (idx > 75) break;
                const rect = el.getBoundingClientRect();
                if (rect.width <= 2 || rect.height <= 2) continue;
                if (rect.bottom < 0 || rect.right < 0) continue;
                const style = window.getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') continue;

                const tag = el.tagName.toLowerCase();
                const role = el.getAttribute('role') || (el.className && String(el.className).includes('gwt-MenuItem') ? 'menuitem' : '');
                const label = (
                    el.getAttribute('aria-label') ||
                    el.getAttribute('placeholder') ||
                    el.innerText ||
                    el.value ||
                    ''
                ).replace(/\\s+/g, ' ').trim().slice(0, 60);

                if (!label && tag !== 'input' && tag !== 'textarea') continue;
                const cx = Math.round(rect.left + rect.width / 2);
                const cy = Math.round(rect.top + rect.height / 2);
                const key = `${label}@${cx},${cy}`;
                if (seen.has(key)) continue;
                seen.add(key);
                out.push(`[${idx}] <${tag}${role ? ' role=' + role : ''}> "${label}" @ (${cx},${cy})`);
                idx++;
            }
            return out.join('\\n');
        }
        """
        try:
            return page.evaluate(js) or "No standard HTML controls detected (page may be a canvas app)."
        except Exception as e:
            return f"DOM inspection skipped: {e}"

    def _parse_json(self, raw_text: str) -> dict:
        text = (raw_text or "").strip()
        fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
        if fenced:
            text = fenced.group(1)
        else:
            brace = re.search(r"(\{[\s\S]*\})", text)
            if brace:
                text = brace.group(1)
        return json.loads(text)

    def _compress_shot_for_model(self, shot_bytes: bytes, model_name: str) -> bytes:
        if "gemma" not in model_name.lower():
            return shot_bytes
        try:
            with Image.open(io.BytesIO(shot_bytes)) as im:
                rgb = im.convert("RGB")
                if rgb.width > 1024:
                    scale = 1024 / float(rgb.width)
                    rgb = rgb.resize((1024, int(rgb.height * scale)), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=68)
                return buf.getvalue()
        except Exception:
            return shot_bytes

    def _action_signature(self, decision: dict) -> str:
        act = (decision.get("action") or "").lower().strip()
        if act == "click_xy":
            rx = int(decision.get("x", 0)) // 10
            ry = int(decision.get("y", 0)) // 10
            return f"click_xy:{rx * 10},{ry * 10}"
        if act == "drag_xy":
            return f"drag_xy:{int(decision.get('x1', 0)) // 20},{int(decision.get('y1', 0)) // 20}->{int(decision.get('x2', 0)) // 20},{int(decision.get('y2', 0)) // 20}"
        if act == "click_text":
            return f"click_text:{str(decision.get('text') or '').strip().lower()[:30]}"
        if act == "type":
            return f"type:{str(decision.get('text') or '').strip().lower()[:30]}"
        if act == "goto":
            return f"goto:{str(decision.get('url') or '').strip().lower()[:60]}"
        if act == "load_falstad":
            nl = str(decision.get("netlist") or "").replace("\\n", "\n").strip()
            digest = hashlib.md5(nl.encode("utf-8")).hexdigest()[:10]
            return f"load_falstad:{digest}"
        return act

    def _query_vision_with_fallback(
        self,
        shot_bytes: bytes,
        goal: str,
        current_url: str,
        page_title: str,
        dom_text: str,
        history: list,
        system_prompt: str,
    ) -> dict:
        last_err = None
        dom_lines = dom_text.splitlines()
        falstad_ctx = ""
        if "falstad.com" in (current_url or "").lower() and self._last_falstad_netlist:
            falstad_ctx = (
                "\nLAST LOADED FALSTAD NETLIST (exact 0-based component indices shown in brackets; "
                "do NOT include bracket prefixes when calling load_falstad):\n"
                f"{self._format_indexed_netlist(self._last_falstad_netlist)}\n"
            )

        for model_name in self.models:
            try:
                is_gemma = "gemma" in model_name.lower()
                trimmed_dom = "\n".join(dom_lines[:45]) if is_gemma else dom_text
                recent_hist = history[-5:] if is_gemma else history[-10:]
                hist_str = "\n".join(recent_hist) if recent_hist else "None yet."
                payload_img = self._compress_shot_for_model(shot_bytes, model_name)

                prompt = (
                    f"GOAL: {goal}\n"
                    f"CURRENT URL: {current_url}\n"
                    f"PAGE TITLE: {page_title}\n"
                    f"{falstad_ctx}\n"
                    f"INTERACTIVE PAGE ELEMENTS (exact viewport pixel x,y):\n{trimmed_dom}\n\n"
                    f"RECENT STEPS:\n{hist_str}\n\n"
                    "Return the next single JSON action."
                )

                resp = self.client.models.generate_content(
                    model=model_name,
                    contents=[
                        types.Part.from_bytes(data=payload_img, mime_type="image/jpeg"),
                        prompt,
                    ],
                    config=types.GenerateContentConfig(system_instruction=system_prompt, temperature=0.1),
                )
                return self._parse_json(resp.text)
            except Exception as e:
                last_err = e
                if self.senses:
                    self.senses.speak(f"{model_name} slow/limit hit, switching to next browser model...")
                continue

        raise RuntimeError(f"All browser vision models failed: {last_err}")

    def run_browser_task(
        self,
        goal: str = "",
        url: str = "",
        max_steps: int = 12,
        continue_previous: bool = False,
        user_guidance: str = "",
    ) -> str:
        clean_url = self._normalize_url(url)
        if sync_playwright is None:
            if clean_url and not continue_previous and self.controls:
                self.controls.open_browser(url=clean_url)
                time.sleep(2.5)
            if self.agent:
                return self.agent.run_task(
                    goal=goal,
                    app_or_window="",
                    max_steps=max_steps,
                    continue_previous=continue_previous,
                    user_guidance=user_guidance,
                )
            return "Playwright is not installed. Run: pip install playwright && playwright install chromium"

        future = self._executor.submit(
            self._run_browser_task_on_thread,
            goal,
            clean_url,
            max_steps,
            continue_previous,
            user_guidance,
        )
        return future.result()

    def _run_browser_task_on_thread(
        self,
        goal: str = "",
        url: str = "",
        max_steps: int = 12,
        continue_previous: bool = False,
        user_guidance: str = "",
    ) -> str:
        history = []
        clean_goal = (goal or "").strip()
        clean_url = self._normalize_url(url)

        if continue_previous and self._saved_state:
            saved_goal = self._saved_state.get("goal", "")
            if clean_goal and clean_goal.lower() != saved_goal.lower():
                # Follow-up request on the same open browser tab: use the NEW goal immediately
                history = [f"Continuing on the same open browser tab with new request: {clean_goal}"]
                if user_guidance and user_guidance.strip():
                    history.append(f"Boss details: {user_guidance.strip()}")
            else:
                clean_goal = saved_goal or clean_goal
                history = list(self._saved_state.get("history", []))
                if user_guidance and user_guidance.strip():
                    history.append(f"Boss answered mid-task question: {user_guidance.strip()}")
                    clean_goal = f"{clean_goal} (Boss update: {user_guidance.strip()})"
        elif not clean_goal:
            return "No browser task goal provided."

        if not self.client:
            return "Browser automation offline: GEMINI_API_KEY missing in .env."

        page = self._ensure_page_on_thread()
        if clean_url and not continue_previous:
            self._last_falstad_netlist = ""
            self._last_falstad_hash = ""
            if self.senses:
                self.senses.speak(f"Navigating to {clean_url} (say 'Stop Vector' or press Esc anytime)...")
            try:
                page.goto(clean_url, wait_until="domcontentloaded", timeout=30000)
                time.sleep(1.5)
            except Exception as nav_err:
                self._saved_state = {"goal": clean_goal, "history": history}
                return (
                    f"PAUSED_NEED_USER: Could not load '{clean_url}' cleanly ({nav_err}). "
                    "Ask the Boss to confirm the exact website URL before continuing."
                )

        steps_cap = max(1, min(int(max_steps or 12), 25))
        self._start_voice_stop_listener()
        recent_sigs = []

        system_prompt = (
            "You are V.E.C.T.O.R.'s Universal Browser & Web App Controller.\n"
            "You receive the current webpage URL, title, a list of interactive DOM elements with exact viewport (x, y) pixel coordinates, AND a screenshot of the browser tab.\n"
            "Complete the user's GOAL step by step by returning ONLY a single valid JSON object:\n"
            '1. {"status": "acting", "thought": "why", "action": "goto", "url": "https://..."}\n'
            '2. {"status": "acting", "thought": "why", "action": "reload"}\n'
            '3. {"status": "acting", "thought": "why", "action": "load_falstad", "netlist": "$ 1 0.000005 10.2 50 5 43 5e-11\\nv 144 304 144 192 0 1 1000 1 0 0 0.5\\ng 144 304 144 336 0\\nr 144 192 256 192 0 1000\\na 256 208 384 208 0 15 -15 1000000\\ng 256 224 256 304 0\\nw 256 192 256 112 0\\nr 256 112 384 112 0 10000\\nw 384 112 384 208 0\\nO 384 208 464 208 2\\no 0 4 0 8706 2 0.1 0 1\\no 8 4 0 8706 15 0.1 1 1"}\n'
            '4. {"status": "acting", "thought": "why", "action": "click_text", "text": "Import From Text..."}\n'
            '5. {"status": "acting", "thought": "why", "action": "click_xy", "x": 640, "y": 380, "double": false}\n'
            '6. {"status": "acting", "thought": "why", "action": "drag_xy", "x1": 200, "y1": 300, "x2": 550, "y2": 420}\n'
            '7. {"status": "acting", "thought": "why", "action": "type", "text": "hello", "press_enter": true, "x": 500, "y": 300}\n'
            '8. {"status": "acting", "thought": "why", "action": "hotkey", "keys": "Control+s"}\n'
            '9. {"status": "acting", "thought": "why", "action": "scroll", "dy": 400}\n'
            '10. {"status": "acting", "thought": "why", "action": "wait", "seconds": 1.5}\n'
            '11. {"status": "done", "thought": "summary of completed browser work"}\n'
            '12. {"status": "need_user", "question": "clear question to ask the Boss", "thought": "what is done so far and why pausing"}\n\n'
            "FALSTAD CIRCUITJS CLEAN-LAYOUT & FULL COMPONENT RULES (CRITICAL):\n"
            "- Whenever you are on Falstad CircuitJS (falstad.com/circuit/circuitjs.html) and need to build, edit, fix scopes, OR change simulation speed, ALWAYS use action='load_falstad' with the updated netlist! NEVER try to drag Falstad's tiny right-side speed slider with drag_xy.\n"
            "- SIMULATION SPEED CONTROL: The 3rd number on the '$' header ('$ 1 <timestep> <simSpeed> 50 5 43 5e-11') controls Simulation Speed (default ~10.2). To slow down the simulation, lower it (e.g. 10.2 -> 3.5 or 2.0) in load_falstad; to speed up, raise it (e.g. 20.0).\n"
            "- For ESP32 or Arduino microcontroller circuits, use Wokwi (https://wokwi.com) instead of Falstad.\n"
            "- COLOR MEANING IN FALSTAD: Bright GREEN = positive voltage, GRAY = 0V, bright RED = NEGATIVE voltage (normal for AC & inverting amps, NOT an error!). Only fix wiring if Falstad shows a text error ('Singular matrix!' / 'Bad connection') or visibly disconnected pins.\n"
            "- LAYOUT SPACING: Build a clear schematic on a 16px grid (e.g., x from 144 to 544, y from 112 to 384). Keep signal flow left-to-right, supplies on top, ground on bottom, using horizontal/vertical wires.\n"
            "- READABLE WAVEFORM TIMING:\n"
            "  * Header: $ 1 <timestep_sec> <simSpeed> 50 5 43 5e-11\n"
            "  * For 1kHz AC circuits: timestep 0.000005, scope speed 4.\n"
            "  * For 5kHz-20kHz AC circuits: timestep 0.000001, scope speed 4 (or 8). NEVER use speed 64 for kHz signals.\n"
            "  * For 50Hz-200Hz AC circuits: timestep 0.000005, scope speed 64.\n"
            "- COMPLETE COMPONENT SYNTAX (0-based index starts at 0 for the first component after the $ header):\n"
            "  * AC Voltage Source: v x1 y1 x2 y2 0 1 <FREQ_HZ> <MAX_V> 0 0 0.5  (FREQUENCY comes BEFORE VOLTAGE; put ground 'g' at bottom terminal x1,y1)\n"
            "  * DC Voltage Source: v x1 y1 x2 y2 0 0 40 <VOLTS> 0 0 0.5\n"
            "  * Square Wave Source: v x1 y1 x2 y2 0 2 <FREQ_HZ> <MAX_V> 0 0 0.5\n"
            "  * Resistor: r x1 y1 x2 y2 0 <OHMS>\n"
            "  * Inductor: l x1 y1 x2 y2 0 <HENRIES> 0 0\n"
            "  * Capacitor: c x1 y1 x2 y2 0 <FARADS> 0 0.001\n"
            "  * Wire: w x1 y1 x2 y2 0  |  Ground: g x1 y1 x2 y2 0  |  Output Probe: O x1 y1 x2 y2 2\n"
            "  * Standard Diode: d x1 y1 x2 y2 2 default  (anode at x1,y1; cathode at x2,y2)\n"
            "  * Zener Diode: z x1 y1 x2 y2 1 0.805904783 <ZENER_V>  (e.g. 5.1; anode at x1,y1; cathode at x2,y2)\n"
            "  * LED: 162 x1 y1 x2 y2 2 default-led 1 0 0  (red=1 0 0, green=0 1 0, blue=0 0 1; anode at x1,y1; cathode at x2,y2)\n"
            "  * Ideal Op-Amp (EXACT PIN RULE): a x1 y1 x2 y2 <flags> <maxOut> <minOut> 1000000  (e.g. a 256 208 384 208 0 15 -15 1000000; THERE IS NO PIN AT (x1,y1)! With flags=0: '-' inverting input is on TOP at (x1, y1-16) and '+' non-inverting input is on BOTTOM at (x1, y1+16). With flags=1 (SWAP): '+' is on TOP and '-' is on BOTTOM. Output is at (x2, y2). Always use flags=0 for inverting amps so '-' is on top!)\n"
            "  * BJT Transistor: t x1 y1 x2 y2 <flags> <type> 0 0 <beta>  (type: 1=NPN, -1=PNP; beta=100; x2=x1+48, y2=y1; flags=0 on NPN: Base at (x1,y1), Collector at (x2,y2-16), Emitter at (x2,y2+16))\n"
            "  * MOSFET: f x1 y1 x2 y2 <flags> <Vth> <beta>  (flags: 32=N-channel Vth=1.5, 33=P-channel Vth=-1.5; beta=0.02; x2=x1+48, y2=y1; Gate at (x1,y1), Drain at (x2,y2-16), Source at (x2,y2+16))\n"
            "  * Transformer: T x1 y1 x2 y2 0 <L_primary_H> <ratio> 0 0 0.999  (ratio=Ns/Np; L_primary_H=4; primary at (x1,y1)&(x1,y2); secondary at (x2,y1)&(x2,y2))\n"
            "  * SPST Switch: s x1 y1 x2 y2 0 <pos> false  (pos: 0=closed, 1=open; 'true' for momentary push button)\n"
            "  * SPDT Switch: S x1 y1 x2 y2 0 <pos> false 0 2  (common at (x1,y1), throws at (x2,y2-16) and (x2,y2+16))\n"
            "- SIDE-BY-SIDE READABLE SCOPES:\n"
            "  * Format: o <INDEX> <SPEED> 0 8706 <MAX_V> <MAX_I> <SLOT> 1  (8706 = clean voltage trace; 8707 = voltage + current with Max labels)\n"
            "  * Always give each scope a DIFFERENT <SLOT> (0, 1, 2) so graphs sit cleanly side-by-side along the bottom.\n"
            "  * Do NOT add a redundant 'O' probe on the input source—plot the 'v' source directly at index 0, and place only ONE 'O' probe at the output node so indices match cleanly.\n"
            "  * Set <MAX_V> higher than the expected output peak (e.g. 15 for a 10V output).\n"
            "- LIVE RIGHT-SIDE SLIDERS:\n"
            "  * Format: 38 <INDEX> F0 0 <MIN> <MAX> <Label> 0 (use \\s for spaces, e.g. '38 1 F0 0 10 500 Resistance 0').\n"
            "- COMPLETION RULE: After load_falstad loads cleanly and the screenshot shows your requested circuit and moving waveforms with NO error banner, immediately return status='done'. NEVER reload the exact same netlist.\n\n"
            "GENERAL BROWSER RULES:\n"
            "- If the Boss asks to refresh the page, call action='reload' ONCE (check RECENT STEPS so you do not reload again).\n"
            "- Use 'click_text' with an exact label from INTERACTIVE PAGE ELEMENTS whenever possible.\n"
            "- NEVER bypass an SSL warning ('Your connection is not private', 'Privacy error'). Immediately return status='need_user'.\n"
            "- Output ONLY raw JSON."
        )

        try:
            for step_num in range(1, steps_cap + 1):
                stop_reason = self._is_stop_triggered()
                if stop_reason:
                    self._saved_state = {"goal": clean_goal, "history": history}
                    return f"{stop_reason} Halted at step {step_num}."

                try:
                    page.bring_to_front()
                    curr_url = page.url or ""
                    curr_title = page.title() or ""
                    if curr_url.startswith("chrome-error://") or "privacy error" in curr_title.lower():
                        self._saved_state = {"goal": clean_goal, "history": history}
                        return (
                            f"PAUSED_NEED_USER (step {step_num}): The browser hit a connection or security warning on '{curr_url}'.\n"
                            "QUESTION FOR BOSS: This page failed to load securely—would you like me to open a different URL?"
                        )

                    dom_text = self._extract_dom_snapshot(page)
                    shot_bytes = page.screenshot(type="jpeg", quality=75)
                    decision = self._query_vision_with_fallback(
                        shot_bytes,
                        clean_goal,
                        curr_url,
                        curr_title,
                        dom_text,
                        history,
                        system_prompt,
                    )
                except Exception as e:
                    self._saved_state = {"goal": clean_goal, "history": history}
                    return f"Browser agent stopped at step {step_num}: {e}"

                stop_reason = self._is_stop_triggered()
                if stop_reason:
                    self._saved_state = {"goal": clean_goal, "history": history}
                    return f"{stop_reason} Halted before step {step_num} action."

                status = (decision.get("status") or "").lower().strip()
                thought = str(decision.get("thought") or "").strip()
                act = (decision.get("action") or "").lower().strip()

                if status == "done":
                    self._saved_state = None
                    if self.senses:
                        self.senses.speak("Browser task verified complete.")
                    return f"Completed browser task in {step_num - 1} step(s): {thought}"

                if status == "need_user":
                    question = str(decision.get("question") or thought or "How would you like to proceed on this page?").strip()
                    history.append(f"Paused at step {step_num} to ask Boss: {question}")
                    self._saved_state = {"goal": clean_goal, "history": history}
                    return (
                        f"PAUSED_NEED_USER (step {step_num}): {thought}\n"
                        f"QUESTION FOR BOSS: {question}\n"
                        "Ask the Boss this question now. Once they answer, call automate_browser_task(continue_previous=True, user_guidance='<Boss answer>') to continue seamlessly on the same tab."
                    )

                sig = self._action_signature(decision)
                recent_sigs.append(sig)
                if len(recent_sigs) >= 3 and recent_sigs[-1] == recent_sigs[-2] == recent_sigs[-3]:
                    self._saved_state = {"goal": clean_goal, "history": history}
                    return (
                        f"PAUSED_NEED_USER (step {step_num}): Repeated the same browser action ({sig}) 3 times without progress.\n"
                        "QUESTION FOR BOSS: This page element isn't responding—how would you like me to proceed?"
                    )

                if self.senses:
                    self.senses.speak(f"[Web {step_num}/{steps_cap}] {thought or act}")

                try:
                    if act == "load_falstad" and decision.get("netlist"):
                        raw_netlist = str(decision["netlist"]).replace("\\n", "\n").strip()
                        raw_netlist = self._sanitize_falstad_netlist(raw_netlist)
                        nl_hash = hashlib.md5(raw_netlist.encode("utf-8")).hexdigest()[:10]
                        if nl_hash == self._last_falstad_hash:
                            history.append(
                                f"Step {step_num} WARNING: Skipped reloading identical Falstad netlist ({nl_hash}). "
                                "Remember red wires in Falstad mean negative voltage (normal). If the circuit and waveforms look valid, return status='done'; otherwise modify the specific line needed."
                            )
                            time.sleep(0.3)
                            continue

                        self._last_falstad_netlist = raw_netlist
                        self._last_falstad_hash = nl_hash
                        if self.senses:
                            self.senses.speak(f"Loading Falstad netlist ({nl_hash}):\n{raw_netlist}")
                        encoded_cct = urllib.parse.quote(raw_netlist + "\n", safe="")
                        falstad_url = f"https://www.falstad.com/circuit/circuitjs.html?cct={encoded_cct}"
                        page.goto(falstad_url, wait_until="load", timeout=30000)
                        try:
                            page.wait_for_selector("canvas", timeout=8000)
                        except Exception:
                            pass
                        time.sleep(1.5)
                    elif act == "reload":
                        self._last_falstad_hash = ""
                        page.reload(wait_until="load", timeout=30000)
                        time.sleep(1.5)
                    elif act == "goto" and decision.get("url"):
                        target_u = self._normalize_url(str(decision["url"]))
                        page.goto(target_u, wait_until="domcontentloaded", timeout=30000)
                    elif act == "click_text" and decision.get("text"):
                        label = str(decision["text"]).strip()
                        loc = page.get_by_text(label, exact=False).locator("visible=true").first
                        loc.click(timeout=4000)
                    elif act == "click_xy":
                        x = int(decision.get("x", 500))
                        y = int(decision.get("y", 350))
                        if decision.get("double"):
                            page.mouse.dblclick(x, y)
                        else:
                            page.mouse.click(x, y)
                    elif act == "drag_xy":
                        x1, y1 = int(decision.get("x1", 200)), int(decision.get("y1", 300))
                        x2, y2 = int(decision.get("x2", 500)), int(decision.get("y2", 400))
                        page.mouse.move(x1, y1)
                        page.mouse.down()
                        page.mouse.move(x2, y2, steps=12)
                        page.mouse.up()
                    elif act == "type":
                        if decision.get("x") is not None and decision.get("y") is not None:
                            page.mouse.click(int(decision["x"]), int(decision["y"]))
                            time.sleep(0.15)
                        txt = str(decision.get("text") or "")
                        if txt:
                            page.keyboard.insert_text(txt)
                        if decision.get("press_enter"):
                            page.keyboard.press("Enter")
                    elif act == "hotkey" and decision.get("keys"):
                        page.keyboard.press(str(decision["keys"]))
                    elif act == "scroll":
                        page.mouse.wheel(0, int(decision.get("dy", 400)))
                    elif act == "wait":
                        time.sleep(max(0.3, min(float(decision.get("seconds", 1.2)), 6.0)))
                except Exception as act_err:
                    history.append(f"Step {step_num} ({act} -> {sig}) warning: {act_err}")
                    time.sleep(0.4)
                    continue

                history.append(f"Step {step_num}: {sig} ({thought})")
                time.sleep(0.6)

            self._saved_state = {"goal": clean_goal, "history": history}
            return (
                f"PAUSED_STEP_LIMIT: Completed {steps_cap} browser steps for '{clean_goal}'. "
                f"Recent progress: {' | '.join(history[-4:])}. "
                "Ask the Boss if they want you to continue (using continue_previous=True) or adjust anything."
            )
        finally:
            self._stop_voice_stop_listener()