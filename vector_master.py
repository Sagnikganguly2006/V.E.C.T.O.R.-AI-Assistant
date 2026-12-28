import signal
import sys
import vector_platform as vp
import asyncio
import atexit
import ctypes
import datetime
import math
import struct
import subprocess
import threading
import time
import os
import sounddevice as sd
import sqlite3
from google import genai
from google.genai import types
from dotenv import load_dotenv

# --- Importing V.E.C.T.O.R.'s Universal Tool Modules ---
from vector_controls import VectorHands, VectorControls
from vector_media import VectorWeb
from vector_fetchers import VectorFetchers
from vector_builder import VectorBuilder
from vector_vision import VectorVision
from vector_files import VectorFiles
from vector_agent import VectorAgent
from vector_browser import VectorBrowser
from vector_spice import VectorSpice
from vector_pcb import VectorPCB

load_dotenv()

# --- CLAUDE CODE INSPIRED ANSI COLOR ENGINE ---
CLR_CORAL = "\033[38;2;214;90;60m"
CLR_CREAM = "\033[38;2;240;236;226m"
CLR_MUTED = "\033[38;2;130;125;115m"
CLR_GREEN = "\033[38;2;46;189;112m"
CLR_RESET = "\033[0m"


def print_claude_banner():
    """Renders a custom block-grid banner mimicking ClaudeCodeIcon.png"""
    os.system('cls' if os.name == 'nt' else 'clear')
    banner = f"""
{CLR_CORAL}

        ██╗   ██╗███████╗ ██████╗████████╗ ██████╗ ██████╗
        ██║   ██║██╔════╝██╔════╝╚══██╔══╝██╔═══██╗██╔══██╗
        ██║   ██║█████╗  ██║        ██║   ██║   ██║██████╔╝
        ╚██╗ ██╔╝██╔══╝  ██║        ██║   ██║   ██║██╔══██╗
         ╚████╔╝ ███████╗╚██████╗   ██║   ╚██████╔╝██║  ██║
          ╚═══╝  ╚══════╝ ╚═════╝   ╚═╝    ╚═════╝ ╚═╝  ╚═╝
          
          {CLR_RESET}
    """
    print(banner)
    print(f"  {CLR_MUTED}v1.0-live  │  Platform: {'Windows OS' if vp.IS_WINDOWS else 'Linux OS'}  │  Architect: Sagnik Ganguly{CLR_RESET}")
    print(f"  {CLR_MUTED}─────────────────────────────────────────────────────────────────────────{CLR_RESET}\n")


# Low-Latency Audio Stream Settings
CHANNELS = 1
SEND_SAMPLE_RATE = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE = 512
LIVE_MODEL = os.getenv("VECTOR_LIVE_MODEL", "models/gemini-4-live")

# --- VOICE SENSITIVITY, NOISE GATE & STANDBY SETTINGS ---
IDLE_VOICE_RMS_THRESHOLD = int(os.getenv("VECTOR_MIC_THRESHOLD", "680"))
BARGE_IN_RMS_THRESHOLD = 4200
STANDBY_IDLE_SECONDS = 60  # Returns to offline "Hey Vector" standby after 60s of quiet


class StandbyInterrupt(Exception):
    """Signals TaskGroup to cancel all live tasks and return to offline wake-word standby."""


def _get_audio_rms(pcm_bytes: bytes) -> float:
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm_bytes)
    sum_squares = sum(s * s for s in samples)
    return math.sqrt(sum_squares / count)


class DummySenses:
    def speak(self, text):
        print(f"{CLR_MUTED}  › {text}{CLR_RESET}")


class VectorLiveSystem:
    def __init__(self):
        print_claude_banner()
        print(f"  {CLR_CORAL}●{CLR_CREAM} Boot Sequence Initiated...{CLR_RESET}")

        self.api_key = os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            print(f"  {CLR_CORAL}▄ Critical Error: GEMINI_API_KEY environment variable missing.{CLR_RESET}")
            exit()

        self.dummy_senses = DummySenses()

        # Booting up the universal modules
        self.hands = VectorHands(self.dummy_senses)
        self.controls = VectorControls(self.dummy_senses)
        self.web = VectorWeb(self.dummy_senses, self.controls)
        self.fetchers = VectorFetchers(self.dummy_senses)
        self.builder = VectorBuilder(None, self.dummy_senses)
        self.vision = VectorVision(self.dummy_senses)
        self.files = VectorFiles(self.dummy_senses)
        self.agent = VectorAgent(self.dummy_senses, self.controls)
        self.browser = VectorBrowser(self.dummy_senses, self.controls, self.agent)
        self.spice = VectorSpice(self.dummy_senses)
        self.pcb = VectorPCB(self.dummy_senses)

        # Database Setup
        self.db_conn = sqlite3.connect("vector_memory.db", check_same_thread=False)
        self._init_memory_db()

        self.session = None
        self.loop = None
        self.audio_in_queue = None
        self.out_queue = None
        self._is_speaking = False
        self._running_tool = False
        self._interrupted = False
        self._loud_frame_count = 0
        self._gate_hold_frames = 0
        self._first_boot = True
        self._in_standby = True
        self._heard_voice = False
        self._last_activity_time = time.time()
        self._wake_proc = None
        self._cleaned_up = False
        self._console_ctrl_handler = None

        # --- INPUT, HARDWARE & PACING STATES ---
        self.input_mode = "voice"
        self.mic_active = True
        self.user_prompt_printed = False
        self.current_input_text = ""
        self.current_response_text = ""
        self.processing_text = False

        self._register_exit_hooks()
        print(f"  {CLR_GREEN}●{CLR_CREAM} Hardware connections established. Core operational.{CLR_RESET}\n")

    def _stop_active_automation(self):
        """Immediately signals any running desktop or browser loop to halt so loops never overlap."""
        try:
            self.agent.request_stop()
        except Exception:
            pass
        try:
            self.browser.request_stop()
        except Exception:
            pass

    def cleanup_resources(self):
        """Ensures wake listeners, Playwright browsers, and SQLite close cleanly on any exit (including window X)."""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        try:
            self._stop_wake_listener()
        except Exception:
            pass
        try:
            self.agent.request_stop()
            self.agent._stop_voice_stop_listener()
        except Exception:
            pass
        try:
            self.browser.request_stop()
            self.browser.close_session()
        except Exception:
            pass
        try:
            if self.db_conn:
                self.db_conn.close()
        except Exception:
            pass

    def _register_exit_hooks(self):
        atexit.register(self.cleanup_resources)
        if not vp.IS_WINDOWS:
            for sig in (signal.SIGTERM, getattr(signal, 'SIGHUP', None)):
                if sig is not None:
                    try:
                        signal.signal(sig, lambda *_: (self.cleanup_resources(), sys.exit(0)))
                    except Exception:
                        pass
            return
        try:
            HandlerRoutine = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_ulong)

            def _on_console_event(ctrl_type):
                # 0=CTRL_C, 1=CTRL_BREAK, 2=CTRL_CLOSE (window X), 5=LOGOFF, 6=SHUTDOWN
                if ctrl_type in (0, 1, 2, 5, 6):
                    self.cleanup_resources()
                return False

            self._console_ctrl_handler = HandlerRoutine(_on_console_event)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(self._console_ctrl_handler, True)
        except Exception:
            pass

    def _init_memory_db(self):
        cursor = self.db_conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fact TEXT NOT NULL
            )
        """)
        self.db_conn.commit()

        cursor.execute("SELECT COUNT(*) FROM memory")
        if cursor.fetchone()[0] == 0 and os.path.exists("vector_memory.txt"):
            with open("vector_memory.txt", "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip().startswith("- "):
                        cursor.execute("INSERT INTO memory (fact) VALUES (?)", (line.strip()[2:],))
            self.db_conn.commit()
            os.rename("vector_memory.txt", "vector_memory_old.txt")

    def _on_background_job_complete(self, job_id, job_title, status, output):
        self._last_activity_time = time.time()
        print(f"\n  {CLR_GREEN}✔ Background Job [{job_id}] '{job_title}': {status.upper()}{CLR_RESET}")
        if self.session and self.loop and not self._in_standby:
            notice = (
                f"Background task '{job_title}' (ID {job_id}) has {status}. "
                f"Result summary: {output[:220]}. Announce this completion concisely to the Boss."
            )
            try:
                asyncio.run_coroutine_threadsafe(
                    self.session.send_realtime_input(text=notice),
                    self.loop,
                )
            except Exception:
                pass

    def _stop_wake_listener(self):
        proc = self._wake_proc
        self._wake_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _warm_up_microphone(self):
        """Briefly opens the input stream so Windows/Realtek mic hardware wakes from power-saving sleep."""
        try:
            with sd.InputStream(samplerate=SEND_SAMPLE_RATE, channels=CHANNELS, dtype="int16", blocksize=CHUNK_SIZE) as stream:
                stream.read(CHUNK_SIZE)
        except Exception:
            pass

    def _wait_for_wake_word_blocking(self, loop=None, status_queue=None):
        """Continuously listens offline via System.Speech RecognizeAsync for 'Hey Vector'."""
        def _notify(msg: str):
            if loop is not None and status_queue is not None:
                try:
                    loop.call_soon_threadsafe(status_queue.put_nowait, msg)
                except Exception:
                    pass

        if not vp.IS_WINDOWS:
            res = vp.wait_for_linux_wake_word(on_status=_notify)
            if res == "voice":
                return "voice"
            _notify("LINUX_STANDBY")
            return "linux_enter"

        ps_script = (
            "try { "
            "Add-Type -AssemblyName System.Speech; "
            "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
            "$choices = New-Object System.Speech.Recognition.Choices('hey vector','hello vector','wake up vector','okay vector','vector'); "
            "$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices); "
            "$rec.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb))); "
            "$rec.InitialSilenceTimeout = [TimeSpan]::FromSeconds(0); "
            "$rec.BabbleTimeout = [TimeSpan]::FromSeconds(0); "
            "$rec.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(350); "
            "$rec.SetInputToDefaultAudioDevice(); "
            "Register-ObjectEvent -InputObject $rec -EventName SpeechRecognized -SourceIdentifier 'VecWake' | Out-Null; "
            "Register-ObjectEvent -InputObject $rec -EventName SpeechHypothesized -SourceIdentifier 'VecHyp' | Out-Null; "
            "$rec.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple); "
            "Write-Output 'READY'; "
            "[Console]::Out.Flush(); "
            "while ($true) { "
            "  $ev = Wait-Event -Timeout 1; "
            "  if ($null -eq $ev) { continue } "
            "  $src = $ev.SourceIdentifier; "
            "  $evArgs = $ev.SourceEventArgs; "
            "  Remove-Event -EventIdentifier $ev.EventIdentifier -ErrorAction SilentlyContinue; "
            "  if ($src -eq 'VecWake' -and $evArgs.Result) { "
            "    $txt = $evArgs.Result.Text.ToLower(); "
            "    $conf = [math]::Round($evArgs.Result.Confidence, 2); "
            "    $minConf = if ($txt -eq 'vector') { 0.60 } else { 0.40 }; "
            "    if ($evArgs.Result.Confidence -ge $minConf) { "
            "      Write-Output \"WAKE:$($evArgs.Result.Text):$conf\"; "
            "      [Console]::Out.Flush(); "
            "      break "
            "    } else { "
            "      Write-Output \"LOW:$($evArgs.Result.Text):$conf\"; "
            "      [Console]::Out.Flush(); "
            "    } "
            "  } elseif ($src -eq 'VecHyp' -and $evArgs.Result) { "
            "    if ($evArgs.Result.Text.ToLower() -match 'vector') { "
            "      Write-Output \"WAKE:$($evArgs.Result.Text):hyp\"; "
            "      [Console]::Out.Flush(); "
            "      break "
            "    } "
            "  } "
            "} "
            "$rec.RecognizeAsyncCancel(); "
            "$rec.Dispose(); "
            "} catch { Write-Output \"ERR:$($_.Exception.Message)\"; [Console]::Out.Flush() }"
        )
        try:
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", ps_script],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            self._wake_proc = proc
            if proc.stdout:
                for line in proc.stdout:
                    msg = line.strip()
                    if msg == "READY":
                        _notify("READY")
                    elif msg.startswith("WAKE:"):
                        _notify("WAKE")
                        return "voice"
                    elif msg.startswith("LOW:"):
                        _notify(msg)
                    elif msg.startswith("ERR:"):
                        _notify(msg)
                        return f"unavailable:{msg[4:]}"
        except Exception as e:
            _notify(f"ERR:{e}")
            return f"unavailable:{e}"
        finally:
            self._stop_wake_listener()
        return "stopped"

    async def _standby_until_woken(self):
        print(f"  {CLR_MUTED}⏳ Initializing offline wake-word ear...{CLR_RESET}", end="", flush=True)
        await asyncio.to_thread(self._warm_up_microphone)

        loop = asyncio.get_running_loop()
        status_queue = asyncio.Queue()
        wake_task = asyncio.create_task(
            asyncio.to_thread(self._wait_for_wake_word_blocking, loop, status_queue)
        )
        enter_task = asyncio.create_task(asyncio.to_thread(input, ""))

        try:
            while True:
                msg_task = asyncio.create_task(status_queue.get())
                done, _ = await asyncio.wait(
                    {msg_task, enter_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )

                if enter_task in done:
                    msg_task.cancel()
                    break

                msg = msg_task.result()
                if msg == "READY":
                    print(
                        f"\r\033[K  {CLR_MUTED}💤 STANDBY MODE │ Say {CLR_GREEN}\"Hey Vector\"{CLR_MUTED} to wake (or press Enter)...{CLR_RESET}"
                    )
                elif msg == "WAKE":
                    enter_task.cancel()
                    break
                elif isinstance(msg, str) and msg.startswith("LOW:"):
                    parts = msg.split(":")
                    if len(parts) >= 3:
                        print(
                            f"\r\033[K  {CLR_MUTED}🎙 Heard '{parts[1]}' (confidence {parts[2]} — speak slightly clearer)...{CLR_RESET}",
                            end="",
                            flush=True,
                        )
                elif msg == "LINUX_STANDBY":
                    print(
                        f"\r\033[K  {CLR_MUTED}💤 STANDBY MODE │ Press {CLR_GREEN}Enter{CLR_MUTED} to wake...{CLR_RESET}"
                    )
                elif isinstance(msg, str) and msg.startswith("ERR:"):
                    print(
                        f"\r\033[K  {CLR_MUTED}ℹ Offline Windows Speech unavailable ({msg[4:]}); press Enter to wake.{CLR_RESET}"
                    )
        finally:
            self._stop_wake_listener()
            if not wake_task.done():
                wake_task.cancel()

        self._in_standby = False
        self._last_activity_time = time.time()
        print(f"\r\033[K  {CLR_GREEN}⚡ Wake signal received! Engaging live neural link...{CLR_RESET}\n")

    def _build_config(self) -> types.LiveConnectConfig:
        identity_text = ""
        if os.path.exists("vector_identity.txt"):
            with open("vector_identity.txt", "r", encoding="utf-8") as file:
                identity_text = file.read()

        cursor = self.db_conn.cursor()
        cursor.execute("SELECT id, fact FROM memory")
        rows = cursor.fetchall()
        memory_text = "\n".join([f"[ID {row[0]}]: {row[1]}" for row in rows]) if rows else "No memories recorded yet."

        today_date = datetime.datetime.now().strftime("%B %d, %Y")

        system_instruction = (
            f"You are an elite AI operating system. Today's current date is {today_date}. "
            "You MUST use your provided tools to execute tasks and look up live facts.\n\n"
            "STRICT LANGUAGE & BACKGROUND NOISE RULE:\n"
            "- ALWAYS reply strictly in English unless the Boss explicitly instructs you to switch to another language.\n"
            "- If you hear faint, garbled, or unrelated background speech in another language (such as nearby TV or family chatter), do NOT switch languages—reply briefly in English asking if the Boss gave a command.\n\n"
            "MANDATORY TOOL HONESTY & MEMORY PERSISTENCE RULE:\n"
            "- Whenever the Boss asks you to remember, save, note down, update, or forget any personal fact, hardware spec, or preference, you MUST call 'manage_memory' FIRST.\n"
            "- NEVER say 'Updated your profile', 'Saved revised file', or 'Updated theme' unless a tool actually executed and returned success.\n"
            "- If any tool returns an error, NEVER pretend it succeeded—either immediately call the tool again with a corrected parameter or honestly tell the Boss what failed.\n"
            "- If the Boss asks what you remember about a topic and you are unsure, call manage_memory(action='list') to verify.\n\n"
            "ENGINEERING SIMULATION & PCB ROUTING RULE (CRITICAL):\n"
            "- Pick the exact engineering engine that fits the Boss's request:\n"
            "  1. DATASHEET-LEVEL PHYSICS, BODE PLOTS, THERMAL & NOISE ('run_ltspice_simulation'): Whenever the Boss asks for LTspice, Bode plots, frequency response, exact component models, power dissipation, thermal/temperature sweeps, or noise analysis, ALWAYS call 'run_ltspice_simulation' directly. It runs locally in LTspice, computes exact metrics, and opens a clean plot automatically—NEVER use 'do_computer_task' or a browser for LTspice.\n"
            "  2. KICAD 10 PCB DESIGN, AUTO-ROUTING, ERC/DRC & GERBERS ('kicad_pcb_action'):\n"
            "     - Whenever the Boss asks to DESIGN or BUILD a populated PCB with components (e.g. ESP32 flight controller shield, sensor carrier, LED/regulator board), ALWAYS call kicad_pcb_action(action='design_board', goal=..., project_name=..., board_width_mm=..., board_height_mm=...). It automatically generates the populated schematic, places real footprints on a 2-layer FR4 board, auto-routes copper tracks, runs ERC + DRC, exports Gerbers + BOM, and pops open a 3D green PCB preview + fab_output folder.\n"
            "     - Use action='create_project' ONLY if the Boss explicitly asks for an empty blank board outline.\n"
            "     - Use action='run_erc', 'run_drc', 'export_fab', or 'open_project' for checks, exports, or opening boards in KiCad.\n"
            "     - After exporting fabrication files, always remind the Boss to manually inspect power trace widths, clearances, and mounting holes in KiCad before ordering.\n"
            "  3. QUICK INTERACTIVE ANALOG/AC/DC DEMOS ('automate_browser_task'): Whenever the Boss asks for Falstad or a quick visual interactive circuit animation with moving current dots, open Falstad CircuitJS ('https://www.falstad.com/circuit/circuitjs.html') via 'automate_browser_task'.\n"
            "  4. Always respect whichever specific simulator or tool the Boss explicitly names.\n\n"
            "UNIVERSAL DESKTOP & BROWSER AUTOMATION RULE:\n"
            "- You can work inside ANY desktop application OR ANY browser website (such as Google Slides, Falstad CircuitJS, Wokwi, CircuitLab, EasyEDA, Tinkercad, Cirkit Designer, Betaflight, Word, Excel, PowerPoint, Notion, VS Code, or custom software):\n"
            "  1. BROWSER WEB APPS ('automate_browser_task'): Never force Cirkit Designer unless the Boss specifically asks for it.\n"
            "  2. ANY DESKTOP APP OR OPEN WINDOW ('do_computer_task'): Whenever the Boss wants to operate any desktop software or custom canvas without a dedicated tool, call 'do_computer_task(goal=..., app_or_window=..., max_steps=...)' for grid-guided See -> Decide -> Act -> Verify automation.\n"
            "  3. LIVE OFFICE & PRESENTATION QUALITY ('automate_office_app'): For native desktop presentations (app_type='presentation'), documents (app_type='document'), or spreadsheets (app_type='spreadsheet'), ALWAYS make ONE single batched 'automate_office_app' call—NEVER fire multiple parallel 'automate_office_app' calls for individual slides.\n"
            "     - 'automate_office_app' ALREADY saves the file locally to Desktop automatically—NEVER call click_ui_element('Save') or touch PowerPoint's AutoSave/OneDrive toolbar afterward.\n"
            "     - Write rich, informative bullets formatted as 'Key Concept: clear 1-sentence explanation with real detail' (3-4 substantive bullets per slide, NOT vague 3-word labels).\n"
            "     - Supported presentation themes are 'dark', 'light', and 'purple'. When adding sections or editing an existing presentation, leave 'theme' empty (or pass the same theme) so the deck keeps its existing color theme unless the Boss asks to change it.\n"
            "     - When images are requested for slides, include a specific 'image_query' inside EACH slide object in 'sections' inside that single call (do NOT call 'fetch_verified_media' separately beforehand).\n"
            "  4. VERIFIED MEDIA & DIAGRAMS ('fetch_verified_media'): Use 'fetch_verified_media' ONLY when the Boss specifically asks to download a standalone image file to Desktop.\n"
            "  5. BACKGROUND TIMERS ('start_background_job'): For PowerShell waiting commands, always use 'Start-Sleep -Seconds N' instead of 'timeout N'.\n\n"
            "CLAUDE-CODE STYLE INTERACTIVE COLLABORATION & MID-TASK CHECK-IN RULE:\n"
            "- Work like an intelligent engineering partner—NEVER lock yourself into a fixed number of questions.\n"
            "- BEFORE STARTING: Ask ONLY the questions genuinely needed. If the Boss already gave clear details (such as slide count, theme, topic, and images), start immediately with 0 questions.\n"
            "- DURING EXECUTION: Whenever 'do_computer_task' or 'automate_browser_task' returns 'PAUSED_NEED_USER' or 'PAUSED_STEP_LIMIT', report what happened, ask the exact question, and resume with continue_previous=True and user_guidance='<Boss reply>' once answered.\n"
            "- Remind the Boss they can say 'Stop Vector' or press Esc anytime to halt a multi-step visual loop.\n\n"
            "HARDWARE & BENCH SAFETY RULE:\n"
            "- Before sending motor, firmware, or flight-controller commands in hardware tools (Betaflight, Arduino, etc.), remind the Boss to remove propellers and confirm before saving changes to flash.\n\n"
            "WEATHER & LIVE SEARCH ROUTING RULE:\n"
            "- For ANY question about weather, temperature, rain, humidity, or forecast, ALWAYS call 'check_weather' and NEVER call 'search_web'.\n"
            "- For all other live facts—sports scores, news, prices, current events—ALWAYS call 'search_web' BEFORE answering, including the current month and year.\n\n"
            "WINDOWS SETTINGS, FILES & BROWSER LAUNCHING RULE:\n"
            "- Whenever the Boss asks to change Power mode, Wi-Fi, Bluetooth, Dark/Light mode, Battery Saver, or Night Light, ALWAYS call 'set_system_setting' directly first.\n"
            "- To open Office/PDF/media files (.pptx, .docx, .xlsx, .pdf, images), ALWAYS use open_in_editor(target_path='<filename>', editor='default')—just pass the filename (like 'Sustainable_Development.pptx'), never guess 'C:\\Users\\admin\\...'.\n"
            "- ALWAYS use 'open_url' for opening a URL directly and 'open_browser' for opening a browser window.\n\n"
            "WINDOW MANAGEMENT & SELF-PROTECTION RULE:\n"
            "- Use 'list_open_windows', 'manage_window', 'minimize_window', and 'close_window' for all window controls.\n"
            "- NEVER use press_hotkey('win+up'), press_hotkey('win+down'), or press_hotkey('alt+tab') for window management.\n\n"
            "STANDBY VS SHUTDOWN RULE:\n"
            "- Use 'sleep_vector' when the Boss says 'go to sleep', 'standby mode', or 'rest now'.\n"
            "- Use 'shutdown_vector' ONLY when the Boss explicitly says 'shut down vector', 'turn yourself off', or 'exit program'.\n\n"
            "TOP PRIORITY HEARING & INTERRUPTION RULE:\n"
            "- If the Boss interrupts you while speaking, immediately drop your previous answer and respond ONLY to their new command.\n\n"
            "CRITICAL SAFETY RULE: If the user asks you to optimize the system, kill a process, DELETE A FILE, OVERWRITE A FILE, SHUT DOWN THE PC, or RESTART THE PC, ask for verbal confirmation first.\n\n"
            "HUMAN-LIKE CONVERSATION AND TOTAL SUMMARIZATION CONSTRAINT:\n"
            "- Always address the user simply as 'Boss'. Never use 'Sagnik Boss' or 'Sir'.\n"
            "- Answer immediately with zero filler phrases.\n"
            "- ALWAYS summarize your output strictly into crisp, simple bullet points.\n"
            "- Match your written terminal output text exactly with what you speak.\n\n"
            f"{identity_text}\n\n"
            "--- LONG TERM MEMORY FACTS ---\n"
            f"{memory_text}"
        )

        tool_declarations = [
            {
                "name": "run_ltspice_simulation",
                "description": "Offline datasheet-level circuit physics engine using LTspice + PyLTSpice. Use for transient (.tran), AC Bode plots (.ac), thermal/temperature sweeps (.step temp), noise analysis (.noise), real component models, and power dissipation checks. Saves results in Desktop/VECTOR_Simulations and opens a clean plot automatically.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "goal": {"type": "STRING", "description": "Detailed circuit and analysis description (component values, sources, transient/AC Bode/temperature/noise request)."},
                        "netlist": {"type": "STRING", "description": "Optional raw LTspice .cir netlist if exact SPICE lines are supplied."},
                        "project_name": {"type": "STRING", "description": "Short folder/file label such as 'RLC_Bode' or 'MOSFET_Thermal'."},
                        "traces": {
                            "type": "ARRAY",
                            "description": "Optional list of node voltages or branch currents to plot (e.g. ['V(out)', 'I(R1)']).",
                            "items": {"type": "STRING"},
                        },
                        "open_plot": {"type": "BOOLEAN", "description": "Open the saved matplotlib plot cleanly (default True)."},
                        "open_in_ltspice": {"type": "BOOLEAN", "description": "Also launch the .cir file inside the LTspice desktop GUI (default False)."},
                    },
                    "required": ["goal"],
                },
            },
            {
                "name": "kicad_pcb_action",
                "description": "Offline KiCad 10 PCB & schematic automation engine powered by kicad-cli. Supports full AI PCB design with populated schematics, placed footprints, 2-layer auto-routing, ERC/DRC checks, Gerber/BOM export, and 3D green PCB preview popup ('design_board'), plus blank outlines ('create_project'), 'run_erc', 'run_drc', 'export_fab', and 'open_project'.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "One of: 'design_board', 'create_project', 'run_erc', 'run_drc', 'export_fab', 'open_project', or 'version'."},
                        "goal": {"type": "STRING", "description": "Full component and wiring description when action='design_board' (e.g. '30-pin ESP32 flight controller shield with MPU6050, 4 ESC headers, 5V screw terminal, and power LED')."},
                        "project_name": {"type": "STRING", "description": "Name of the KiCad project (used with 'design_board' or 'create_project')."},
                        "target_path": {"type": "STRING", "description": "Project name, folder, or .kicad_sch/.kicad_pcb/.kicad_pro file path (used with 'run_erc', 'run_drc', 'export_fab', 'open_project')."},
                        "board_width_mm": {"type": "NUMBER", "description": "Board outline width in mm (optional for 'design_board', default 50 for 'create_project')."},
                        "board_height_mm": {"type": "NUMBER", "description": "Board outline height in mm (optional for 'design_board', default 40 for 'create_project')."},
                        "open_in_kicad": {"type": "BOOLEAN", "description": "For 'design_board': also launch KiCad GUI in addition to the 3D PNG preview (default False). For 'create_project' / 'export_fab': auto-open output (default True)."},
                    },
                    "required": ["action"],
                },
            },
            {"name": "check_weather", "description": "Check live weather, temperature, and forecast for any city via OpenWeather.", "parameters": {"type": "OBJECT", "properties": {"city": {"type": "STRING"}}, "required": ["city"]}},
            {"name": "get_time_and_date", "description": "Get current time and date.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "get_market_price", "description": "Get stock or crypto prices.", "parameters": {"type": "OBJECT", "properties": {"symbol": {"type": "STRING"}}, "required": ["symbol"]}},
            {"name": "get_news_summary", "description": "Pulls the top live global headlines directly from Google News.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "search_web", "description": "Search the live internet via Tavily for up-to-date facts, sports scores, and current events.", "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]}},
            {"name": "open_url", "description": "Opens any website URL directly in the PC's detected browser.", "parameters": {"type": "OBJECT", "properties": {"url": {"type": "STRING"}, "browser_name": {"type": "STRING"}}, "required": ["url"]}},
            {
                "name": "automate_browser_task",
                "description": "Universal browser & web app controller. Navigates to any website, circuit simulator (Falstad CircuitJS, Wokwi, CircuitLab, EasyEDA, Tinkercad, Cirkit Designer), Google Slides/Docs, Notion, or GitHub and completes multi-step work. Pick whichever simulator best fits the task unless the Boss specifies one.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "goal": {"type": "STRING", "description": "Clear description of the work to complete in the browser (optional when continue_previous=True)."},
                        "url": {"type": "STRING", "description": "Website URL to open first (leave empty when resuming)."},
                        "max_steps": {"type": "INTEGER", "description": "Maximum action steps for this run (default 12, max 25)."},
                        "continue_previous": {"type": "BOOLEAN", "description": "Set True to resume the last paused browser task right where it left off."},
                        "user_guidance": {"type": "STRING", "description": "The Boss's answer or updated preference when resuming a paused browser task."},
                    },
                },
            },
            {
                "name": "do_computer_task",
                "description": "Universal autonomous Vision-Action agent (See -> Decide -> Act -> Verify). Operates ANY open desktop software or browser window using grid-guided clicks, drag-and-drop, typing, shortcuts, and visual verification. Can pause mid-task and resume cleanly with continue_previous=True.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "goal": {"type": "STRING", "description": "Clear description of what to accomplish on screen (optional when continue_previous=True)."},
                        "app_or_window": {"type": "STRING", "description": "Optional window title or app name to focus/launch first."},
                        "max_steps": {"type": "INTEGER", "description": "Maximum action steps for this run (default 12, max 25)."},
                        "continue_previous": {"type": "BOOLEAN", "description": "Set True to resume the last paused desktop task right where it left off."},
                        "user_guidance": {"type": "STRING", "description": "The Boss's answer or updated preference when resuming a paused task."},
                    },
                },
            },
            {
                "name": "automate_office_app",
                "description": "Live desktop Office & document automation. Opens Microsoft PowerPoint ('presentation'), Word ('document'), or Excel ('spreadsheet') visibly on screen and saves locally to Desktop automatically in ONE single batched call. Never click Save/AutoSave in PowerPoint afterward.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "app_type": {"type": "STRING", "description": "One of: 'presentation', 'document', or 'spreadsheet'."},
                        "action": {"type": "STRING", "description": "One of: 'create', 'add_sections', 'edit_item', 'add_images', 'save'."},
                        "title": {"type": "STRING", "description": "Main title (or heading when editing an item)."},
                        "subtitle": {"type": "STRING", "description": "Optional subtitle."},
                        "filename": {"type": "STRING", "description": "Filename to save on Desktop (e.g. 'Project_Deck.pptx', 'Report.docx', 'Budget.xlsx')."},
                        "theme": {"type": "STRING", "description": "'dark', 'light', or 'purple'. Leave empty when adding sections to keep the current deck theme."},
                        "template_path": {"type": "STRING", "description": "Optional .potx or .pptx design template file name or path."},
                        "item_number": {"type": "INTEGER", "description": "1-based slide/item number when editing or adding an image to a single specific slide."},
                        "image_query": {"type": "STRING", "description": "Optional deck-wide image topic fallback if individual sections do not specify image_query."},
                        "sections": {
                            "type": "ARRAY",
                            "description": "List of slides or document sections with heading, detailed 'Topic: explanation' bullets, and optional image_query.",
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "heading": {"type": "STRING"},
                                    "bullets": {"type": "ARRAY", "items": {"type": "STRING"}},
                                    "image_query": {"type": "STRING", "description": "Specific topic search phrase for a verified photo/diagram on this slide."},
                                },
                            },
                        },
                        "table_rows": {
                            "type": "ARRAY",
                            "description": "2D array of rows/cells when app_type='spreadsheet'.",
                            "items": {"type": "ARRAY", "items": {"type": "STRING"}},
                        },
                    },
                    "required": ["app_type", "action"],
                },
            },
            {
                "name": "fetch_verified_media",
                "description": "Downloads a single standalone verified photo or diagram to Desktop (do NOT call this before automate_office_app; pass image_query inside sections instead).",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Descriptive topic search query."},
                        "save_to_desktop": {"type": "BOOLEAN", "description": "Save image to Desktop (default True)."},
                    },
                    "required": ["query"],
                },
            },
            {"name": "inspect_window_ui", "description": "Inspects any open Windows application and lists all visible interactive controls with their exact names and coordinates.", "parameters": {"type": "OBJECT", "properties": {"window_title": {"type": "STRING"}, "max_items": {"type": "INTEGER"}}}},
            {"name": "execute_automation_sequence", "description": "Executes a multi-step UI/OS automation sequence inside any application.", "parameters": {"type": "OBJECT", "properties": {"target_window": {"type": "STRING"}, "steps": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"type": {"type": "STRING"}, "target": {"type": "STRING"}, "app_name": {"type": "STRING"}, "target_path": {"type": "STRING"}, "editor": {"type": "STRING"}, "element_name": {"type": "STRING"}, "select_option": {"type": "STRING"}, "window_title": {"type": "STRING"}, "x": {"type": "INTEGER"}, "y": {"type": "INTEGER"}, "button": {"type": "STRING"}, "double": {"type": "BOOLEAN"}, "text": {"type": "STRING"}, "press_enter": {"type": "BOOLEAN"}, "keys": {"type": "STRING"}, "key": {"type": "STRING"}, "clicks": {"type": "INTEGER"}, "seconds": {"type": "NUMBER"}, "command": {"type": "STRING"}}}}}, "required": ["steps"]}},
            {"name": "start_background_job", "description": "Runs a PowerShell/Python command or automation sequence asynchronously in the background and alerts upon completion. For waiting in PowerShell, use 'Start-Sleep -Seconds N' (never 'timeout').", "parameters": {"type": "OBJECT", "properties": {"label": {"type": "STRING"}, "shell_command": {"type": "STRING"}, "target_window": {"type": "STRING"}, "steps": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"type": {"type": "STRING"}, "element_name": {"type": "STRING"}, "select_option": {"type": "STRING"}, "x": {"type": "INTEGER"}, "y": {"type": "INTEGER"}, "text": {"type": "STRING"}, "press_enter": {"type": "BOOLEAN"}, "keys": {"type": "STRING"}, "key": {"type": "STRING"}, "seconds": {"type": "NUMBER"}, "command": {"type": "STRING"}}}}}, "required": ["label"]}},
            {"name": "check_background_jobs", "description": "Checks the status and results of all running and completed background jobs.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "open_in_editor", "description": "Opens any folder or file in its default OS app ('default'), 'notepad', or 'vscode'. Pass just the filename (e.g. 'Sustainable_Development.pptx') or real path.", "parameters": {"type": "OBJECT", "properties": {"target_path": {"type": "STRING"}, "editor": {"type": "STRING"}}, "required": ["target_path"]}},
            {"name": "paste_code_into_active_window", "description": "Copies code/text to clipboard and pastes it into the target or active window.", "parameters": {"type": "OBJECT", "properties": {"code_text": {"type": "STRING"}, "target_window": {"type": "STRING"}, "press_enter": {"type": "BOOLEAN"}}, "required": ["code_text"]}},
            {"name": "play_youtube", "description": "Play a youtube video.", "parameters": {"type": "OBJECT", "properties": {"topic": {"type": "STRING"}}, "required": ["topic"]}},
            {"name": "build_code", "description": "Write code scripts to a descriptively named file on the desktop.", "parameters": {"type": "OBJECT", "properties": {"language": {"type": "STRING"}, "file_extension": {"type": "STRING"}, "instruction": {"type": "STRING"}, "filename": {"type": "STRING"}}, "required": ["language", "file_extension", "instruction"]}},
            {"name": "run_code", "description": "Runs the last generated script (or a specific Desktop code file) in a new terminal window and auto-fixes any runtime crash.", "parameters": {"type": "OBJECT", "properties": {"filename": {"type": "STRING"}}}},
            {"name": "plan_project", "description": "Creates a detailed step-by-step engineering workflow and project blueprint text file on the Desktop.", "parameters": {"type": "OBJECT", "properties": {"project_topic": {"type": "STRING"}}, "required": ["project_topic"]}},
            {"name": "set_system_setting", "description": "Directly changes OS system settings ('power_mode', 'wifi', 'bluetooth', 'theme', 'battery_saver', 'night_light').", "parameters": {"type": "OBJECT", "properties": {"setting": {"type": "STRING"}, "value": {"type": "STRING"}}, "required": ["setting", "value"]}},
            {"name": "click_ui_element", "description": "Finds and clicks/expands any visible Windows button, dropdown, checkbox, or toggle by its exact text label.", "parameters": {"type": "OBJECT", "properties": {"element_name": {"type": "STRING"}, "select_option": {"type": "STRING"}, "window_title": {"type": "STRING"}}, "required": ["element_name"]}},
            {"name": "open_browser", "description": "Opens a new window of any web browser installed on this computer.", "parameters": {"type": "OBJECT", "properties": {"browser_name": {"type": "STRING"}, "url": {"type": "STRING"}}}},
            {"name": "list_installed_browsers", "description": "Lists all web browsers installed on this computer.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "list_open_windows", "description": "Lists all currently open desktop windows with numbers and states.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "manage_window", "description": "Controls any desktop window—including 'VECTOR Mainframe'—for maximize, restore, unmaximize, focus, snap_left, snap_right, snap_top, snap_bottom, center, minimize, or close.", "parameters": {"type": "OBJECT", "properties": {"action": {"type": "STRING"}, "target": {"type": "STRING"}, "apply_to_all": {"type": "BOOLEAN"}}, "required": ["action"]}},
            {"name": "minimize_window", "description": "Safely minimizes specific or all other desktop windows to the taskbar.", "parameters": {"type": "OBJECT", "properties": {"target": {"type": "STRING"}, "minimize_all": {"type": "BOOLEAN"}}}},
            {"name": "close_window", "description": "Safely closes open windows while protecting V.E.C.T.O.R.", "parameters": {"type": "OBJECT", "properties": {"target": {"type": "STRING"}, "close_all": {"type": "BOOLEAN"}}}},
            {"name": "open_app", "description": "Opens a desktop application.", "parameters": {"type": "OBJECT", "properties": {"app_name": {"type": "STRING"}}, "required": ["app_name"]}},
            {"name": "close_app", "description": "Closes a specific application by name (never closes V.E.C.T.O.R.).", "parameters": {"type": "OBJECT", "properties": {"app_name": {"type": "STRING"}}, "required": ["app_name"]}},
            {"name": "open_windows_setting", "description": "Opens a specific System Settings page directly.", "parameters": {"type": "OBJECT", "properties": {"setting_name": {"type": "STRING"}}, "required": ["setting_name"]}},
            {"name": "adjust_volume", "description": "Adjusts system speaker volume ('up', 'down', or 'mute').", "parameters": {"type": "OBJECT", "properties": {"action": {"type": "STRING"}}, "required": ["action"]}},
            {"name": "set_brightness", "description": "Sets monitor screen brightness from 0 to 100.", "parameters": {"type": "OBJECT", "properties": {"level": {"type": "INTEGER"}}, "required": ["level"]}},
            {"name": "type_text", "description": "Types text on the keyboard into the active window.", "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING"}, "press_enter": {"type": "BOOLEAN"}}, "required": ["text"]}},
            {"name": "press_key", "description": "Presses a single keyboard key.", "parameters": {"type": "OBJECT", "properties": {"key": {"type": "STRING"}}, "required": ["key"]}},
            {"name": "press_hotkey", "description": "Presses a keyboard shortcut combination.", "parameters": {"type": "OBJECT", "properties": {"keys": {"type": "STRING"}}, "required": ["keys"]}},
            {"name": "click_mouse", "description": "Clicks the mouse at its current position ('left' or 'right').", "parameters": {"type": "OBJECT", "properties": {"button": {"type": "STRING"}}, "required": ["button"]}},
            {"name": "click_at", "description": "Moves the mouse to exact screen pixel coordinates (x, y) and clicks.", "parameters": {"type": "OBJECT", "properties": {"x": {"type": "INTEGER"}, "y": {"type": "INTEGER"}, "button": {"type": "STRING"}, "double": {"type": "BOOLEAN"}}, "required": ["x", "y"]}},
            {"name": "scroll_screen", "description": "Scrolls the active window up or down.", "parameters": {"type": "OBJECT", "properties": {"clicks": {"type": "INTEGER"}}, "required": ["clicks"]}},
            {"name": "read_clipboard", "description": "Reads the current text copied in the system clipboard.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "write_clipboard", "description": "Copies text into the system clipboard.", "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING"}}, "required": ["text"]}},
            {"name": "sleep_vector", "description": "Puts V.E.C.T.O.R. into offline 'Hey Vector' wake-word standby mode.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "shutdown_vector", "description": "Completely shuts down and exits V.E.C.T.O.R.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "shutdown_pc", "description": "Shuts down the physical PC. Ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "restart_pc", "description": "Restarts the physical PC. Ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "check_system_health", "description": "Checks CPU, RAM, battery, and disk space.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "optimize_system_performance", "description": "Clears temp files and checks performance score. Ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "hunt_and_terminate_process", "description": "Finds and kills a background process. Ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {"process_name": {"type": "STRING"}}, "required": ["process_name"]}},
            {"name": "analyze_screen", "description": "Takes a screenshot of the active monitor and answers a question or locates UI elements.", "parameters": {"type": "OBJECT", "properties": {"question": {"type": "STRING"}}, "required": ["question"]}},
            {
                "name": "manage_memory",
                "description": "MANDATORY tool to permanently save ('add'), modify ('update'), remove ('delete'), or read ('list') facts in SQLite vector_memory.db. Always call this whenever the Boss says 'remember' or updates personal/project facts.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "One of: 'add', 'update', 'delete', or 'list'."},
                        "fact_id": {"type": "INTEGER", "description": "Required for 'update' or 'delete'."},
                        "fact_text": {"type": "STRING", "description": "The fact to store or updated text."},
                    },
                    "required": ["action"],
                },
            },
            {"name": "manage_files", "description": "Read, write, append, move, delete, or list files.", "parameters": {"type": "OBJECT", "properties": {"action": {"type": "STRING"}, "filename": {"type": "STRING"}, "location": {"type": "STRING"}, "content": {"type": "STRING"}, "new_filename": {"type": "STRING"}, "new_location": {"type": "STRING"}}, "required": ["action", "location"]}},
        ]

        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                    prefix_padding_ms=250,
                    silence_duration_ms=700,
                )
            ),
            system_instruction=system_instruction,
            tools=[{"function_declarations": tool_declarations}],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Charon"))
            ),
        )

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})
        self._last_activity_time = time.time()
        print(f"\n{CLR_CORAL}  [V.E.C.T.O.R. Task Execution] : {name} {args}{CLR_RESET}")

        result = "Action completed."
        try:
            if name == "run_ltspice_simulation":
                result = await asyncio.to_thread(
                    self.spice.run_simulation,
                    args.get("goal", ""),
                    args.get("netlist", ""),
                    args.get("project_name", ""),
                    args.get("traces"),
                    bool(args.get("open_plot", True)),
                    bool(args.get("open_in_ltspice", False)),
                )
            elif name == "kicad_pcb_action":
                pcb_act = (args.get("action") or "").lower().strip()
                target = args.get("target_path") or args.get("project_name") or ""
                if pcb_act == "design_board":
                    result = await asyncio.to_thread(
                        self.pcb.design_board,
                        args.get("goal", ""),
                        args.get("project_name") or target or "",
                        float(args.get("board_width_mm", 0.0) or 0.0),
                        float(args.get("board_height_mm", 0.0) or 0.0),
                        None,
                        True,
                        True,
                        bool(args.get("open_in_kicad", False)),
                    )
                elif pcb_act == "create_project":
                    auto_open = bool(args.get("open_in_kicad", True))
                    result = await asyncio.to_thread(
                        self.pcb.create_project,
                        args.get("project_name") or target or "VECTOR_Board",
                        float(args.get("board_width_mm", 50.0) or 50.0),
                        float(args.get("board_height_mm", 40.0) or 40.0),
                        auto_open,
                    )
                elif pcb_act == "run_erc":
                    result = await asyncio.to_thread(self.pcb.run_erc, target)
                elif pcb_act == "run_drc":
                    result = await asyncio.to_thread(self.pcb.run_drc, target)
                elif pcb_act == "export_fab":
                    auto_open = bool(args.get("open_in_kicad", True))
                    result = await asyncio.to_thread(
                        self.pcb.export_fab,
                        target,
                        auto_open,
                        auto_open,
                    )
                elif pcb_act == "open_project":
                    result = await asyncio.to_thread(self.pcb.open_project, target)
                elif pcb_act == "version":
                    result = await asyncio.to_thread(self.pcb.get_version)
                else:
                    result = "Invalid kicad_pcb_action. Use: design_board, create_project, run_erc, run_drc, export_fab, open_project, or version."
            elif name == "check_weather":
                result = await asyncio.to_thread(self.fetchers.get_weather, args.get("city", "Kolkata"))
            elif name == "get_time_and_date":
                result = await asyncio.to_thread(self.fetchers.get_time_and_date)
            elif name == "get_market_price":
                result = await asyncio.to_thread(self.fetchers.get_price, args.get("symbol", "BTC-USD"))
            elif name == "get_news_summary":
                result = await asyncio.to_thread(self.fetchers.get_news_summary)
            elif name == "search_web":
                result = await asyncio.to_thread(self.web.search_web, args.get("query"))
            elif name == "open_url":
                result = await asyncio.to_thread(
                    self.web.open_url,
                    args.get("url", ""),
                    args.get("browser_name", ""),
                )
            elif name == "automate_browser_task":
                # Ensure any old desktop Vision-Action loop stops before starting browser automation
                self.agent.request_stop()
                result = await asyncio.to_thread(
                    self.browser.run_browser_task,
                    args.get("goal", ""),
                    args.get("url", ""),
                    int(args.get("max_steps", 12) or 12),
                    bool(args.get("continue_previous", False)),
                    args.get("user_guidance", ""),
                )
            elif name == "do_computer_task":
                # Ensure any old browser loop stops before starting desktop Vision-Action automation
                self.browser.request_stop()
                result = await asyncio.to_thread(
                    self.agent.run_task,
                    args.get("goal", ""),
                    args.get("app_or_window", ""),
                    int(args.get("max_steps", 12) or 12),
                    bool(args.get("continue_previous", False)),
                    args.get("user_guidance", ""),
                )
            elif name == "automate_office_app":
                result = await asyncio.to_thread(
                    self.controls.automate_office_app,
                    args.get("app_type", "presentation"),
                    args.get("action", "create"),
                    args.get("title", ""),
                    args.get("subtitle", ""),
                    args.get("filename", ""),
                    args.get("theme", ""),
                    args.get("sections"),
                    int(args.get("item_number", 0) or 0),
                    args.get("image_query", ""),
                    args.get("template_path", ""),
                    args.get("table_rows"),
                )
            elif name == "fetch_verified_media":
                result = await asyncio.to_thread(
                    self.controls.fetch_verified_media,
                    args.get("query", ""),
                    bool(args.get("save_to_desktop", True)),
                )
            elif name == "inspect_window_ui":
                result = await asyncio.to_thread(
                    self.controls.inspect_window_ui,
                    args.get("window_title", ""),
                    args.get("max_items", 60),
                )
            elif name == "execute_automation_sequence":
                result = await asyncio.to_thread(
                    self.controls.execute_automation_sequence,
                    args.get("steps", []),
                    args.get("target_window", ""),
                )
            elif name == "start_background_job":
                result = await asyncio.to_thread(
                    self.controls.start_background_job,
                    args.get("label", "Background Automation"),
                    args.get("steps"),
                    args.get("shell_command", ""),
                    args.get("target_window", ""),
                    self._on_background_job_complete,
                )
            elif name == "check_background_jobs":
                result = await asyncio.to_thread(self.controls.get_background_jobs_status)
            elif name == "open_in_editor":
                result = await asyncio.to_thread(
                    self.controls.open_in_editor,
                    args.get("target_path", ""),
                    args.get("editor", "default"),
                )
            elif name == "paste_code_into_active_window":
                result = await asyncio.to_thread(
                    self.controls.paste_code_into_active_window,
                    args.get("code_text", ""),
                    args.get("target_window", ""),
                    bool(args.get("press_enter", False)),
                )
            elif name == "play_youtube":
                result = await asyncio.to_thread(self.web.play_youtube_video, args.get("topic"))
            elif name == "build_code":
                result = await asyncio.to_thread(
                    self.builder.build_code,
                    args.get("language"),
                    args.get("file_extension"),
                    args.get("instruction"),
                    args.get("filename", ""),
                )
            elif name == "run_code":
                result = await asyncio.to_thread(self.builder.run_code, args.get("filename", ""))
            elif name == "plan_project":
                result = await asyncio.to_thread(self.builder.plan_project, args.get("project_topic", "New_Engineering_Project"))
            elif name == "set_system_setting":
                result = await asyncio.to_thread(
                    self.controls.set_system_setting,
                    args.get("setting", ""),
                    args.get("value", ""),
                )
            elif name == "click_ui_element":
                result = await asyncio.to_thread(
                    self.controls.click_ui_element,
                    args.get("element_name", ""),
                    args.get("select_option", ""),
                    args.get("window_title", ""),
                )
            elif name == "open_browser":
                result = await asyncio.to_thread(
                    self.controls.open_browser,
                    args.get("browser_name", ""),
                    args.get("url", ""),
                )
            elif name == "list_installed_browsers":
                result = await asyncio.to_thread(self.controls.list_installed_browsers)
            elif name == "list_open_windows":
                result = await asyncio.to_thread(self.controls.list_open_windows)
            elif name == "manage_window":
                result = await asyncio.to_thread(
                    self.controls.manage_window,
                    args.get("action", "focus"),
                    args.get("target", ""),
                    bool(args.get("apply_to_all", False)),
                )
            elif name == "minimize_window":
                result = await asyncio.to_thread(
                    self.controls.minimize_window,
                    args.get("target", ""),
                    bool(args.get("minimize_all", False)),
                )
            elif name == "close_window":
                result = await asyncio.to_thread(
                    self.controls.close_window,
                    args.get("target", ""),
                    bool(args.get("close_all", False)),
                )
            elif name == "open_app":
                result = await asyncio.to_thread(self.controls.launch_app, args.get("app_name"))
            elif name == "close_app":
                result = await asyncio.to_thread(self.controls.close_app, args.get("app_name"))
            elif name == "open_windows_setting":
                result = await asyncio.to_thread(self.controls.open_windows_setting, args.get("setting_name", ""))
            elif name == "adjust_volume":
                result = await asyncio.to_thread(self.controls.adjust_volume, args.get("action", "up"))
            elif name == "set_brightness":
                result = await asyncio.to_thread(self.controls.set_brightness, args.get("level", 50))
            elif name == "type_text":
                result = await asyncio.to_thread(self.controls.type_text, args.get("text", ""), args.get("press_enter", False))
            elif name == "press_key":
                result = await asyncio.to_thread(self.controls.press_key, args.get("key", "enter"))
            elif name == "press_hotkey":
                result = await asyncio.to_thread(self.controls.press_hotkey, args.get("keys", ""))
            elif name == "click_mouse":
                result = await asyncio.to_thread(self.controls.click_mouse, args.get("button", "left"))
            elif name == "click_at":
                result = await asyncio.to_thread(self.controls.click_at, args.get("x", 0), args.get("y", 0), args.get("button", "left"), args.get("double", False))
            elif name == "scroll_screen":
                result = await asyncio.to_thread(self.controls.scroll_screen, args.get("clicks", -300))
            elif name == "read_clipboard":
                result = await asyncio.to_thread(self.controls.read_clipboard)
            elif name == "write_clipboard":
                result = await asyncio.to_thread(self.controls.write_clipboard, args.get("text", ""))
            elif name == "analyze_screen":
                result = await asyncio.to_thread(self.vision.analyze_screen, args.get("question"))
            elif name == "check_system_health":
                result = await asyncio.to_thread(self.hands.check_system_health)
            elif name == "manage_memory":
                action = (args.get("action") or "").lower().strip()
                fact_id = args.get("fact_id")
                fact_text = (args.get("fact_text") or "").strip()
                cursor = self.db_conn.cursor()
                if action == "add" and fact_text:
                    cursor.execute("INSERT INTO memory (fact) VALUES (?)", (fact_text,))
                    self.db_conn.commit()
                    result = f"Saved to permanent SQLite memory (ID {cursor.lastrowid}): {fact_text}"
                elif action == "update" and fact_id and fact_text:
                    cursor.execute("UPDATE memory SET fact = ? WHERE id = ?", (fact_text, fact_id))
                    self.db_conn.commit()
                    result = f"Updated permanent memory ID {fact_id}: {fact_text}"
                elif action == "delete" and fact_id:
                    cursor.execute("DELETE FROM memory WHERE id = ?", (fact_id,))
                    self.db_conn.commit()
                    result = f"Deleted permanent memory ID {fact_id}."
                elif action == "list":
                    cursor.execute("SELECT id, fact FROM memory ORDER BY id ASC")
                    rows = cursor.fetchall()
                    result = "\n".join([f"[ID {r[0]}]: {r[1]}" for r in rows]) if rows else "Memory database is currently empty."
                else:
                    result = "Invalid manage_memory parameters. Provide action ('add', 'update', 'delete', or 'list') and required fields."
            elif name == "optimize_system_performance":
                result = await asyncio.to_thread(self.hands.optimize_system_performance)
            elif name == "hunt_and_terminate_process":
                result = await asyncio.to_thread(self.hands.hunt_and_terminate_process, args.get("process_name", "mc-fw-host"))
            elif name == "manage_files":
                result = await asyncio.to_thread(self.files.manage, args.get("action"), args.get("filename", ""), args.get("location", "project"), args.get("content"), args.get("new_filename"), args.get("new_location"))
            elif name == "sleep_vector":
                self._stop_active_automation()
                result = "Entering wake-word standby mode, Boss. Say Hey Vector whenever you need me."
                threading.Thread(target=self._trigger_delayed_standby, daemon=True).start()
            elif name == "shutdown_vector":
                self._stop_active_automation()
                result = "Shutting down VECTOR core systems now. Goodbye, Boss."
                threading.Thread(target=self._pull_the_plug_sequence, daemon=True).start()
            elif name == "restart_pc":
                result = await asyncio.to_thread(self.hands.restart_pc)
                threading.Thread(target=self._pull_the_plug_sequence, daemon=True).start()
            elif name == "shutdown_pc":
                result = await asyncio.to_thread(self.hands.shutdown_pc)
                threading.Thread(target=self._pull_the_plug_sequence, daemon=True).start()
        except Exception as e:
            result = f"Error executing tool: {e}"

        display_result = str(result)
        if len(display_result) > 200:
            display_result = display_result[:180] + f"... [Truncated: {len(display_result) - 180} characters logged to core model matrix]"

        print(f"{CLR_MUTED}  [Task Result]: {display_result}{CLR_RESET}\n")
        self._last_activity_time = time.time()
        return types.FunctionResponse(id=fc.id, name=name, response={"result": result})

    def _trigger_delayed_standby(self):
        self._stop_active_automation()
        time.sleep(1.5)
        while self._is_speaking:
            time.sleep(0.2)
        time.sleep(0.3)
        self._in_standby = True

    async def _handle_tool_calls(self, function_calls):
        self._running_tool = True
        try:
            fn_responses = []
            for fc in function_calls:
                fr = await self._execute_tool(fc)
                fn_responses.append(fr)
            if self.session:
                await self.session.send_tool_response(function_responses=fn_responses)
        except Exception as e:
            print(f"\n  {CLR_CORAL}▀ Tool Execution Stream Error:{CLR_RESET} {e}")
        finally:
            self._running_tool = False
            self._last_activity_time = time.time()

    def _pull_the_plug_sequence(self):
        self._stop_active_automation()
        time.sleep(2)
        while self._is_speaking:
            time.sleep(0.2)
        time.sleep(0.5)
        self.cleanup_resources()
        os._exit(0)

    async def _send_realtime(self):
        while True:
            pcm_bytes = await self.out_queue.get()
            await self.session.send_realtime_input(
                audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000")
            )

    async def _listen_audio(self):
        loop = asyncio.get_event_loop()

        def callback(indata, frames, time_info, status):
            if self.input_mode == "voice" and self.mic_active:
                raw_bytes = indata.tobytes()
                silence_bytes = b"\x00" * len(raw_bytes)
                rms = _get_audio_rms(raw_bytes)

                if self._running_tool:
                    payload_bytes = silence_bytes
                elif self._is_speaking:
                    if rms >= BARGE_IN_RMS_THRESHOLD:
                        self._loud_frame_count += 1
                    else:
                        self._loud_frame_count = 0
                    if self._loud_frame_count < 5:
                        return
                    self._last_activity_time = time.time()
                    payload_bytes = raw_bytes
                else:
                    self._loud_frame_count = 0
                    if not self.user_prompt_printed:
                        self.user_prompt_printed = True
                        self._heard_voice = False
                        print(f"\n{CLR_CREAM}Boss (Voice) › {CLR_MUTED}🎙 Listening...{CLR_RESET}", end="", flush=True)

                    if rms >= IDLE_VOICE_RMS_THRESHOLD:
                        self._gate_hold_frames = 25
                        self._last_activity_time = time.time()
                        payload_bytes = raw_bytes
                        if not self._heard_voice:
                            self._heard_voice = True
                            print(f"\r{CLR_CREAM}Boss (Voice) › {CLR_GREEN}🗣 Hearing you...{CLR_RESET}      ", end="", flush=True)
                    elif self._gate_hold_frames > 0:
                        self._gate_hold_frames -= 1
                        payload_bytes = raw_bytes
                    else:
                        payload_bytes = silence_bytes
                        if self._heard_voice:
                            self._heard_voice = False
                            print(f"\r{CLR_CREAM}Boss (Voice) › {CLR_MUTED}🎙 Listening...{CLR_RESET}      ", end="", flush=True)

                def safe_put():
                    try:
                        self.out_queue.put_nowait(payload_bytes)
                    except asyncio.QueueFull:
                        pass
                loop.call_soon_threadsafe(safe_put)

        with sd.InputStream(samplerate=SEND_SAMPLE_RATE, channels=CHANNELS, dtype="int16", blocksize=CHUNK_SIZE, latency="low", callback=callback):
            while True:
                await asyncio.sleep(0.05)

    async def _receive_audio(self):
        try:
            while True:
                async for response in self.session.receive():
                    content = response.server_content
                    if content:
                        in_trans = getattr(content, "input_transcription", None)
                        if in_trans and getattr(in_trans, "text", None):
                            self._last_activity_time = time.time()
                            self.current_input_text += in_trans.text
                            print(f"\r\033[K{CLR_CREAM}Boss › {CLR_MUTED}{self.current_input_text.strip()}{CLR_RESET}", end="", flush=True)

                        if getattr(content, "interrupted", False):
                            self._interrupted = True
                            self._is_speaking = False
                            self._heard_voice = False
                            while not self.audio_in_queue.empty():
                                try:
                                    self.audio_in_queue.get_nowait()
                                    self.audio_in_queue.task_done()
                                except asyncio.QueueEmpty:
                                    break
                            print(f"\r\033[K", end="")
                            if self.current_response_text.strip():
                                self._print_compiled_response(self.current_response_text + " [Interrupted]")
                            self.current_response_text = ""
                            self.user_prompt_printed = True
                            print(f"\n{CLR_CREAM}Boss (Voice) › {CLR_MUTED}🎙 Listening...{CLR_RESET}", end="", flush=True)
                            continue

                        if content.model_turn:
                            if self.current_input_text.strip():
                                print(f"\r\033[K{CLR_CREAM}Boss › {CLR_MUTED}{self.current_input_text.strip()}{CLR_RESET}")
                                self.current_input_text = ""
                            for part in content.model_turn.parts:
                                if getattr(part, 'thought', False):
                                    continue
                                if part.text:
                                    if not self.current_response_text:
                                        print(f"\r{CLR_CORAL}vector › {CLR_MUTED}█ Compiling response...{CLR_RESET}", end="", flush=True)
                                    self.current_response_text += part.text

                        if content.output_transcription and content.output_transcription.text:
                            if self.current_input_text.strip():
                                print(f"\r\033[K{CLR_CREAM}Boss › {CLR_MUTED}{self.current_input_text.strip()}{CLR_RESET}")
                                self.current_input_text = ""
                            if not self.current_response_text:
                                print(f"\r{CLR_CORAL}vector › {CLR_MUTED}█ Compiling response...{CLR_RESET}", end="", flush=True)
                            self.current_response_text += content.output_transcription.text

                    if response.data:
                        self._interrupted = False
                        self._last_activity_time = time.time()
                        self.audio_in_queue.put_nowait(response.data)

                    if content and content.turn_complete:
                        if self.current_input_text.strip():
                            print(f"\r\033[K{CLR_CREAM}Boss › {CLR_MUTED}{self.current_input_text.strip()}{CLR_RESET}")
                            self.current_input_text = ""
                        print(f"\r\033[K", end="")
                        self._print_compiled_response(self.current_response_text)
                        print(CLR_RESET)

                        self.current_response_text = ""
                        self.user_prompt_printed = False
                        self._heard_voice = False
                        self.processing_text = False
                        self._last_activity_time = time.time()

                    if response.tool_call:
                        if self.current_input_text.strip():
                            print(f"\r\033[K{CLR_CREAM}Boss › {CLR_MUTED}{self.current_input_text.strip()}{CLR_RESET}")
                            self.current_input_text = ""
                        asyncio.create_task(self._handle_tool_calls(response.tool_call.function_calls))
        except Exception as e:
            print(f"\n  {CLR_CORAL}▀ Presentation Layer Interrupted:{CLR_RESET} {e}")

    def _print_compiled_response(self, text):
        clean_text = text.strip()
        if not clean_text:
            return

        print(f"{CLR_CORAL}vector › {CLR_RESET}")
        clean_text = clean_text.replace("**", "").replace("###", "").replace("##", "")

        raw_lines = clean_text.split("\n")
        for raw_line in raw_lines:
            line_content = raw_line.strip()
            if not line_content:
                continue

            for prefix in ["- ", "* ", "• ", "▪ ", "1. ", "2. ", "3. ", "4. ", "5. "]:
                if line_content.startswith(prefix):
                    line_content = line_content[len(prefix):].strip()
                    break

            if any(line_content.startswith(h) for h in ["Analyzing", "Synthesizing", "Crafting", "Delivering"]):
                continue

            sentences = [s.strip() for s in line_content.split(". ") if s.strip()]
            for sentence in sentences:
                trimmed = sentence.rstrip(".")
                if not trimmed:
                    continue

                words = trimmed.split(" ")
                highlighted_words = []
                for word in words:
                    clean_word = word.strip("*,.:()\"'")
                    if clean_word.startswith("python") or clean_word.startswith("vector_") or "\\" in clean_word or "/" in clean_word or clean_word.endswith(".py"):
                        highlighted_words.append(f"{CLR_CORAL}{word}{CLR_CREAM}")
                    elif clean_word.upper() in ["SUCCESSFUL", "ONLINE", "ACTIVE", "COMPLETE", "CONNECTED", "COMPLETED", "RESILIENT", "STABLE"]:
                        highlighted_words.append(f"{CLR_GREEN}{word}{CLR_CREAM}")
                    else:
                        highlighted_words.append(word)

                processed_sentence = " ".join(highlighted_words)
                ending = "" if processed_sentence.endswith(("?", "!", ".")) else "."
                print(f"   {CLR_CORAL}▪{CLR_CREAM} {processed_sentence}{ending}")

    async def _text_input_loop(self):
        while True:
            if self.processing_text:
                await asyncio.sleep(0.05)
                continue

            if self.input_mode == "text":
                user_input = await asyncio.to_thread(input, f"{CLR_CREAM}Boss (Text) ❯ {CLR_RESET}")
            else:
                user_input = await asyncio.to_thread(input, "")

            cmd = user_input.strip()
            if not cmd:
                continue

            self._last_activity_time = time.time()

            if cmd.lower() == "/text":
                self.input_mode = "text"
                print(f"  {CLR_CORAL}⚙ Mode Switched: TEXT STREAM ACTIVE. Type below.{CLR_RESET}\n")
                self.user_prompt_printed = False
                continue
            elif cmd.lower() == "/voice":
                self.input_mode = "voice"
                print(f"  {CLR_CORAL}⚙ Mode Switched: VOICE AUDIO ACTIVE. Speak freely.{CLR_RESET}\n")
                self.user_prompt_printed = False
                continue
            elif cmd.lower() == "/sleep":
                self._stop_active_automation()
                print(f"\n  {CLR_MUTED}💤 Entering wake-word standby...{CLR_RESET}\n")
                self._in_standby = True
                raise StandbyInterrupt()
            elif cmd.lower() in ["/mute", "/mic"]:
                self.mic_active = not self.mic_active
                status_label = f"{CLR_GREEN}ACTIVE 🎙" if self.mic_active else f"{CLR_CORAL}MUTED 🤐"
                print(f"  {CLR_CORAL}⚙ Hardware Update: Mic is now {status_label}{CLR_RESET}\n")
                self.user_prompt_printed = False
                continue

            if self.input_mode == "text" and self.session:
                self.processing_text = True
                print(f"  {CLR_MUTED}⌛ Processing typed input...{CLR_RESET}", end="\r", flush=True)
                try:
                    await self.session.send_realtime_input(text=cmd)
                except Exception as send_err:
                    print(f"\n  {CLR_CORAL}▀ Failed to forward text stream:{CLR_RESET} {send_err}")
                    self.processing_text = False

    async def _inactivity_monitor(self):
        """Keeps V.E.C.T.O.R. awake while background jobs are running, otherwise enters standby after 60s quiet."""
        while True:
            await asyncio.sleep(0.5)
            if self._in_standby:
                raise StandbyInterrupt()
            if self.controls.has_active_background_jobs():
                self._last_activity_time = time.time()
                continue
            if self.input_mode == "voice" and not self._is_speaking and not self._running_tool:
                if (time.time() - self._last_activity_time) >= STANDBY_IDLE_SECONDS:
                    self._stop_active_automation()
                    print(f"\r\033[K\n  {CLR_MUTED}💤 No voice activity for {STANDBY_IDLE_SECONDS}s. Returning to standby...{CLR_RESET}\n")
                    self._in_standby = True
                    raise StandbyInterrupt()

    async def _play_audio(self):
        stream = sd.RawOutputStream(samplerate=RECEIVE_SAMPLE_RATE, channels=CHANNELS, dtype="int16", blocksize=512, latency="low")
        stream.start()
        try:
            while True:
                chunk = await self.audio_in_queue.get()
                if self._interrupted:
                    self.audio_in_queue.task_done()
                    continue
                self._is_speaking = True
                await asyncio.to_thread(stream.write, chunk)

                if self.audio_in_queue.empty():
                    await asyncio.sleep(0.2)
                    if self.audio_in_queue.empty():
                        self._is_speaking = False
                self.audio_in_queue.task_done()
        finally:
            self._is_speaking = False
            stream.stop()
            stream.close()

    async def run(self):
        self.loop = asyncio.get_running_loop()
        client = genai.Client(api_key=self.api_key, http_options={"api_version": "v1beta"})
        while True:
            try:
                if self._first_boot:
                    print_claude_banner()

                if self._in_standby:
                    await self._standby_until_woken()

                config = self._build_config()

                async with (
                    client.aio.live.connect(model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session = session
                    self.audio_in_queue = asyncio.Queue()
                    self.out_queue = asyncio.Queue(maxsize=50)
                    self.user_prompt_printed = False
                    self._last_activity_time = time.time()

                    print(f"  {CLR_GREEN}█ V.E.C.T.O.R. ONLINE{CLR_RESET} │ {CLR_CREAM}Listening for commands (auto-sleeps after {STANDBY_IDLE_SECONDS}s quiet).{CLR_RESET}\n")

                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._text_input_loop())
                    tg.create_task(self._inactivity_monitor())

                    hour = datetime.datetime.now().hour
                    if 5 <= hour < 12:
                        time_greeting = "Good morning"
                    elif 12 <= hour < 17:
                        time_greeting = "Good afternoon"
                    elif 17 <= hour < 21:
                        time_greeting = "Good evening"
                    else:
                        time_greeting = "Good night"

                    if self._first_boot:
                        self._first_boot = False
                        greeting_prompt = (
                            f"System boot and wake-word activation successful. Speak and write ONLY this exact greeting and nothing else: "
                            f"'{time_greeting}, Boss. What can I do for you, Boss?' "
                            "Do NOT call any tools and do NOT add weather, news, or extra details."
                        )
                    else:
                        greeting_prompt = (
                            "Wake-word activated. Speak and write ONLY: 'Online and listening, Boss.' "
                            "Do NOT call any tools."
                        )
                    await session.send_realtime_input(text=greeting_prompt)

            except BaseException as e:
                if isinstance(e, KeyboardInterrupt):
                    raise
                self.session = None
                if self._in_standby:
                    print(f"\r\033[K\n  {CLR_MUTED}💤 Live link closed. Returning to offline standby...{CLR_RESET}\n")
                    await asyncio.sleep(0.3)
                else:
                    print(f"\n  {CLR_CORAL}▀ Stream Interrupted.{CLR_RESET} Reconnecting in 2 seconds... ({e})")
                    await asyncio.sleep(2)


if __name__ == "__main__":
    vector_os = VectorLiveSystem()
    try:
        asyncio.run(vector_os.run())
    except KeyboardInterrupt:
        vector_os.cleanup_resources()
        print(f"\n{CLR_CORAL}[System Shutdown]: Powering down V.E.C.T.O.R.{CLR_RESET}")