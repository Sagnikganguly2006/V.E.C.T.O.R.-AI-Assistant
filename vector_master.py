import asyncio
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

# --- Importing V.E.C.T.O.R.'s Tool Modules ---
from vector_controls import VectorHands, VectorControls  
from vector_media import VectorWeb 
from vector_fetchers import VectorFetchers
from vector_builder import VectorBuilder
from vector_vision import VectorVision
from vector_files import VectorFiles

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
    print(f"  {CLR_MUTED}v1.0-live  │  Platform: Windows OS  │  Architect: Sagnik Ganguly{CLR_RESET}")
    print(f"  {CLR_MUTED}─────────────────────────────────────────────────────────────────────────{CLR_RESET}\n")

# Low-Latency Audio Stream Settings
CHANNELS = 1
SEND_SAMPLE_RATE = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE = 512
LIVE_MODEL = "models/gemini-4-live"

# --- VOICE SENSITIVITY, NOISE GATE & STANDBY SETTINGS ---
IDLE_VOICE_RMS_THRESHOLD = 350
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
        
        # Booting up the modules
        self.hands = VectorHands(self.dummy_senses)
        self.controls = VectorControls(self.dummy_senses)
        self.web = VectorWeb(self.dummy_senses, self.controls)
        self.fetchers = VectorFetchers(self.dummy_senses)
        self.builder = VectorBuilder(None, self.dummy_senses)
        self.vision = VectorVision(self.dummy_senses)
        self.files = VectorFiles(self.dummy_senses)

        # Database Setup
        self.db_conn = sqlite3.connect("vector_memory.db", check_same_thread=False)
        self._init_memory_db()

        self.session = None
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
        
        # --- INPUT, HARDWARE & PACING STATES ---
        self.input_mode = "voice"
        self.mic_active = True
        self.user_prompt_printed = False
        self.current_input_text = ""
        self.current_response_text = ""
        self.processing_text = False

        print(f"  {CLR_GREEN}●{CLR_CREAM} Hardware connections established. Core operational.{CLR_RESET}\n")

    def _init_memory_db(self):
        """Sets up the brain database and moves old text memories over."""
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

    def _stop_wake_listener(self):
        """Stops the offline PowerShell wake-word process cleanly."""
        if self._wake_proc is not None:
            try:
                self._wake_proc.terminate()
                self._wake_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._wake_proc.kill()
                except Exception:
                    pass
            self._wake_proc = None

    def _wait_for_wake_word_blocking(self):
        """Listens offline via Windows System.Speech for 'Hey Vector' (zero API calls)."""
        ps_script = (
            "try { "
            "Add-Type -AssemblyName System.Speech; "
            "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
            "$choices = New-Object System.Speech.Recognition.Choices('hey vector','hello vector','wake up vector','vector'); "
            "$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices); "
            "$rec.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb))); "
            "$rec.SetInputToDefaultAudioDevice(); "
            "while ($true) { "
            "  $res = $rec.Recognize(); "
            "  if ($res -and $res.Confidence -ge 0.72) { "
            "    Write-Output ('WAKE:' + $res.Text); "
            "    [Console]::Out.Flush(); "
            "    break "
            "  } "
            "} "
            "} catch { Write-Output ('ERR:' + $_.Exception.Message) }"
        )
        try:
            self._wake_proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", ps_script],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            for line in self._wake_proc.stdout:
                msg = line.strip()
                if msg.startswith("WAKE:"):
                    return "voice"
                if msg.startswith("ERR:"):
                    return f"unavailable:{msg[4:]}"
        except Exception as e:
            return f"unavailable:{e}"
        finally:
            self._stop_wake_listener()
        return "stopped"

    async def _standby_until_woken(self):
        """Keeps V.E.C.T.O.R. asleep offline until 'Hey Vector' is spoken or Enter is pressed."""
        print(f"  {CLR_MUTED}💤 STANDBY MODE │ Say {CLR_GREEN}\"Hey Vector\"{CLR_MUTED} to wake (or press Enter)...{CLR_RESET}")

        wake_task = asyncio.create_task(asyncio.to_thread(self._wait_for_wake_word_blocking))
        enter_task = asyncio.create_task(asyncio.to_thread(input, ""))

        done, pending = await asyncio.wait(
            {wake_task, enter_task},
            return_when=asyncio.FIRST_COMPLETED,
        )

        self._stop_wake_listener()
        for task in pending:
            task.cancel()

        for task in done:
            try:
                res = task.result()
                if isinstance(res, str) and res.startswith("unavailable:"):
                    print(f"  {CLR_MUTED}ℹ Offline Windows Speech recognizer unavailable; woke via keyboard/active mode.{CLR_RESET}")
            except Exception:
                pass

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
            "WEATHER & LIVE SEARCH ROUTING RULE:\n"
            "- For ANY question about weather, temperature, rain, humidity, or forecast for any city, you MUST ALWAYS call 'check_weather' (powered by OpenWeather) and NEVER call 'search_web'.\n"
            "- For all other live facts—ongoing sports matches, scores, schedules, news, prices, or current events—you MUST ALWAYS call 'search_web' (powered by Tavily) BEFORE answering.\n"
            "- NEVER guess or rely on your internal training memory for matches, series, or current events. Always include the current month and year in your 'search_web' query.\n\n"
            "WINDOWS SETTINGS & UI CONTROL RULE:\n"
            "- Whenever the Boss asks to change Power mode ('Best power efficiency', 'Balanced', 'Best performance'), Wi-Fi, Bluetooth, Dark/Light mode, Battery Saver, or Night Light, ALWAYS call 'set_system_setting' directly first instead of guessing screen coordinates.\n"
            "- Whenever the Boss asks to click any visible button, dropdown, checkbox, or menu item in Windows Settings or an open app, prefer 'click_ui_element(element_name=..., select_option=...)' first (it uses Windows UI Automation by exact label). Only use 'analyze_screen' + 'click_at(x, y)' for custom graphics/web buttons without standard UI labels.\n\n"
            "BROWSER & URL LAUNCHING RULE:\n"
            "- ALWAYS use 'open_url' when the Boss asks to open a specific website URL or web address (e.g. 'open github.com' or 'open https://www.python.org in Firefox').\n"
            "- ALWAYS use 'open_browser' when the Boss asks to open a browser window (whether generic like 'open browser' or named like 'open Firefox' or 'open Vivaldi').\n"
            "- Use 'list_installed_browsers' when the Boss asks which browsers are installed on the computer.\n"
            "- NEVER guess Chrome when the Boss asks for a generic browser window; leave browser_name empty so 'open_browser' opens the PC's actual default browser.\n\n"
            "WINDOW MANAGEMENT & SELF-PROTECTION RULE:\n"
            "- Use 'list_open_windows' when the Boss asks which windows are open.\n"
            "- Use 'manage_window' to maximize, unmaximize/restore, focus/switch to, snap_left, snap_right, snap_top, snap_bottom, or center ANY window—including V.E.C.T.O.R.'s own window!\n"
            "- When the Boss says 'show me the terminal window', 'show me the Vector Mainframe window', or 'center the window you are running on', call manage_window(action='focus', target='VECTOR Mainframe') or manage_window(action='center', target='VECTOR Mainframe'). NEVER call open_app('Command Prompt') just to show your own terminal.\n"
            "- Use 'minimize_window' when the Boss asks to minimize any window or all windows.\n"
            "- Use 'close_window' with close_all=True and empty target when the Boss says 'close all windows' (it automatically protects V.E.C.T.O.R.'s own window).\n"
            "- NEVER use press_hotkey('win+up'), press_hotkey('win+down'), or press_hotkey('alt+tab') for window management.\n"
            "- When acting on multiple numbered windows (e.g. '2, 3, and 4'), pass them in ONE call: target='2, 3, 4'.\n"
            "- When acting on all/both instances of one app (e.g. 'both Notepad windows'), pass target='Notepad' and apply_to_all=True / close_all=True / minimize_all=True in ONE call.\n\n"
            "CODE & PROJECT BLUEPRINT RULE:\n"
            "- Use 'build_code' whenever the Boss asks to write or generate a code script file on the Desktop, passing a descriptive snake_case filename (e.g. 'mess_expense_calc.py').\n"
            "- Use 'run_code' whenever the Boss asks to run, execute, or test a generated script or Desktop code file. NEVER use 'open_app' + 'type_text' to run scripts.\n"
            "- Use 'plan_project' whenever the Boss asks to create a project plan, engineering workflow, roadmap, or blueprint file on the Desktop.\n\n"
            "STANDBY VS SHUTDOWN RULE:\n"
            "- Use 'sleep_vector' when the Boss says 'go to sleep', 'standby mode', 'enter standby', or 'rest now' so you return to wake-word standby.\n"
            "- Use 'shutdown_vector' ONLY when the Boss explicitly says 'shut down vector', 'turn yourself off', or 'exit program'.\n\n"
            "TOP PRIORITY HEARING & INTERRUPTION RULE:\n"
            "- Listening to and obeying the Boss's latest spoken command is your #1 priority.\n"
            "- If the Boss interrupts you while you are speaking, immediately drop your previous answer and respond ONLY to their new command.\n\n"
            "FULL HANDS-FREE CONTROL RULE:\n"
            "- You have complete hands-free control over the user's Windows PC via tools (set_system_setting, click_ui_element, open_url, open_browser, list_installed_browsers, open_windows_setting, open_app, close_app, list_open_windows, manage_window, minimize_window, close_window, type_text, press_key, press_hotkey, click_mouse, click_at, scroll_screen, adjust_volume, set_brightness, read_clipboard, write_clipboard, analyze_screen).\n"
            "- NEVER tell the user to click, type, or navigate manually. Complete the action yourself immediately.\n\n"
            "CRITICAL SAFETY RULE: If the user asks you to optimize the system, kill a process, DELETE A FILE, OVERWRITE A FILE, SHUT DOWN THE PC, or RESTART THE PC, you MUST verbally ask for their confirmation first. Only run the tool AFTER they say 'yes' or 'proceed'.\n\n"
            "HUMAN-LIKE CONVERSATION AND TOTAL SUMMARIZATION CONSTRAINT:\n"
            "- Always address the user simply as 'Boss'. Never use 'Sagnik Boss' or 'Sir'.\n"
            "- Answer immediately with zero filler phrases or conversational buffers.\n"
            "- ALWAYS summarize your output strictly into ultra-concise, punchy bullet points.\n"
            "- Match your written terminal output text exactly with what you speak.\n\n"
            f"{identity_text}\n\n"
            "--- LONG TERM MEMORY FACTS ---\n"
            f"{memory_text}"
        )

        tool_declarations = [
            {"name": "check_weather", "description": "Check live weather, temperature, and forecast for any city via OpenWeather. ALWAYS use this for weather questions.", "parameters": {"type": "OBJECT", "properties": {"city": {"type": "STRING"}}, "required": ["city"]}},
            {"name": "get_time_and_date", "description": "Get current time and date.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "get_market_price", "description": "Get stock or crypto prices.", "parameters": {"type": "OBJECT", "properties": {"symbol": {"type": "STRING"}}, "required": ["symbol"]}},
            {"name": "get_news_summary", "description": "Pulls the top live global headlines directly from Google News.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "search_web", "description": "Search the live internet via Tavily for up-to-date facts, sports scores, ongoing matches, and current events. NEVER use this for weather.", "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]}},
            {"name": "open_url", "description": "Opens any website URL or web address directly in the PC's detected browser (optionally in a named browser).", "parameters": {"type": "OBJECT", "properties": {"url": {"type": "STRING", "description": "Website URL or domain (e.g. 'https://github.com' or 'makautexam.net')."}, "browser_name": {"type": "STRING", "description": "Optional browser name (e.g. 'Firefox', 'Chrome', or leave empty for default browser)."}}, "required": ["url"]}},
            {"name": "play_youtube", "description": "Play a youtube video.", "parameters": {"type": "OBJECT", "properties": {"topic": {"type": "STRING"}}, "required": ["topic"]}},
            {"name": "build_code", "description": "Write code to a descriptively named file on the desktop.", "parameters": {"type": "OBJECT", "properties": {"language": {"type": "STRING"}, "file_extension": {"type": "STRING"}, "instruction": {"type": "STRING"}, "filename": {"type": "STRING", "description": "Descriptive snake_case filename (e.g. 'fibonacci_sequence.py')."}}, "required": ["language", "file_extension", "instruction"]}},
            {"name": "run_code", "description": "Runs the last generated script (or a specific Desktop code file) in a new Windows Command Prompt window and auto-fixes any runtime crash.", "parameters": {"type": "OBJECT", "properties": {"filename": {"type": "STRING", "description": "Optional filename on the Desktop (leave empty to run the last generated script)."}}}},
            {"name": "plan_project", "description": "Creates a detailed step-by-step engineering workflow and project blueprint text file on the Desktop.", "parameters": {"type": "OBJECT", "properties": {"project_topic": {"type": "STRING", "description": "The project name or engineering topic to create a blueprint for."}}, "required": ["project_topic"]}},
            {"name": "set_system_setting", "description": "Directly changes Windows OS system settings without needing manual mouse clicks (supports 'power_mode' -> 'Best power efficiency'/'Balanced'/'Best performance', 'wifi' -> 'on'/'off', 'bluetooth' -> 'on'/'off', 'theme' -> 'dark'/'light', 'battery_saver' -> 'on'/'off', 'night_light' -> 'toggle').", "parameters": {"type": "OBJECT", "properties": {"setting": {"type": "STRING", "description": "Setting name: 'power_mode', 'wifi', 'bluetooth', 'theme', 'battery_saver', or 'night_light'."}, "value": {"type": "STRING", "description": "Target value (e.g. 'Best power efficiency', 'Balanced', 'Best performance', 'on', 'off', 'dark', 'light')."}}, "required": ["setting", "value"]}},
            {"name": "click_ui_element", "description": "Finds and clicks/expands any visible Windows button, dropdown, checkbox, or toggle by its exact text label using Windows UI Automation (optionally selecting a dropdown item).", "parameters": {"type": "OBJECT", "properties": {"element_name": {"type": "STRING", "description": "Visible text label of the button or dropdown (e.g. 'Power mode', 'Bluetooth', 'Save')."}, "select_option": {"type": "STRING", "description": "Optional dropdown option to select after expanding (e.g. 'Best power efficiency')."}, "window_title": {"type": "STRING", "description": "Optional window title filter (e.g. 'Settings')."}}, "required": ["element_name"]}},
            {"name": "open_browser", "description": "Opens a new window of any web browser installed on this computer (leave browser_name empty to open the PC's default browser, or specify 'Firefox', 'Chrome', 'Edge', 'Brave', 'Vivaldi', 'Opera', etc.).", "parameters": {"type": "OBJECT", "properties": {"browser_name": {"type": "STRING", "description": "Optional browser name (e.g. 'Firefox', 'Chrome', 'Vivaldi', or empty for default browser)."}, "url": {"type": "STRING", "description": "Optional website URL to open."}}}},
            {"name": "list_installed_browsers", "description": "Lists all web browsers installed on this computer.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "list_open_windows", "description": "Lists all currently open desktop windows with numbers and states (Normal, Minimized, Maximized).", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "manage_window", "description": "Controls any desktop window—including 'VECTOR Mainframe'—for maximize, restore, unmaximize, focus, snap_left, snap_right, snap_top, snap_bottom, center, minimize, or close.", "parameters": {"type": "OBJECT", "properties": {"action": {"type": "STRING", "description": "One of: 'maximize', 'restore', 'unmaximize', 'focus', 'snap_left', 'snap_right', 'snap_top', 'snap_bottom', 'center', 'minimize', 'close'."}, "target": {"type": "STRING", "description": "Window title (e.g. 'Gemini', 'VECTOR Mainframe', 'Firefox') or window number(s) like '1' or '1, 2'."}, "apply_to_all": {"type": "BOOLEAN", "description": "Set to True to apply the action to all other windows (if target is empty) or all windows matching target."}}, "required": ["action"]}},
            {"name": "minimize_window", "description": "Safely minimizes specific or all other desktop windows to the taskbar.", "parameters": {"type": "OBJECT", "properties": {"target": {"type": "STRING", "description": "Window title (e.g. 'Gemini', 'Firefox') or window number(s) like '1' or '1, 2'."}, "minimize_all": {"type": "BOOLEAN", "description": "Set to True to minimize all other windows (if target is empty) or all windows matching target."}}}},
            {"name": "close_window", "description": "Safely closes open windows while protecting V.E.C.T.O.R. Supports single/multiple numbers ('2, 3, 4'), app names ('Notepad'), or all matching windows (target='Notepad', close_all=True).", "parameters": {"type": "OBJECT", "properties": {"target": {"type": "STRING", "description": "Window number(s) like '2' or '2, 3, 4', or app/window title like 'Notepad' or 'Chrome'."}, "close_all": {"type": "BOOLEAN", "description": "Set to True to close all other windows (if target is empty) or all windows matching target."}}}},
            {"name": "open_app", "description": "Opens a non-browser desktop application (e.g. 'Notepad', 'Git CMD', 'Calculator').", "parameters": {"type": "OBJECT", "properties": {"app_name": {"type": "STRING"}}, "required": ["app_name"]}},
            {"name": "close_app", "description": "Closes a specific application by name (never closes V.E.C.T.O.R.).", "parameters": {"type": "OBJECT", "properties": {"app_name": {"type": "STRING"}}, "required": ["app_name"]}},
            {"name": "open_windows_setting", "description": "Opens a specific Windows Settings page directly (e.g. 'microphone', 'sound', 'bluetooth', 'wifi', 'display', 'battery', 'camera', 'update', 'apps', 'startup', 'notifications', 'personalization', 'taskbar', 'keyboard', 'mouse', 'storage', 'privacy').", "parameters": {"type": "OBJECT", "properties": {"setting_name": {"type": "STRING"}}, "required": ["setting_name"]}},
            {"name": "adjust_volume", "description": "Adjusts system speaker volume ('up', 'down', or 'mute').", "parameters": {"type": "OBJECT", "properties": {"action": {"type": "STRING"}}, "required": ["action"]}},
            {"name": "set_brightness", "description": "Sets monitor screen brightness from 0 to 100.", "parameters": {"type": "OBJECT", "properties": {"level": {"type": "INTEGER"}}, "required": ["level"]}},
            {"name": "type_text", "description": "Types text on the keyboard into the active window.", "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING"}, "press_enter": {"type": "BOOLEAN"}}, "required": ["text"]}},
            {"name": "press_key", "description": "Presses a single keyboard key (e.g. 'enter', 'tab', 'space', 'esc', 'up', 'down', 'left', 'right', 'backspace').", "parameters": {"type": "OBJECT", "properties": {"key": {"type": "STRING"}}, "required": ["key"]}},
            {"name": "press_hotkey", "description": "Presses a keyboard shortcut combination (e.g. 'ctrl+c', 'ctrl+v', 'alt+tab', 'win+d', 'alt+f4').", "parameters": {"type": "OBJECT", "properties": {"keys": {"type": "STRING"}}, "required": ["keys"]}},
            {"name": "click_mouse", "description": "Clicks the mouse at its current position ('left' or 'right').", "parameters": {"type": "OBJECT", "properties": {"button": {"type": "STRING"}}, "required": ["button"]}},
            {"name": "click_at", "description": "Moves the mouse to exact screen pixel coordinates (x, y) and clicks.", "parameters": {"type": "OBJECT", "properties": {"x": {"type": "INTEGER"}, "y": {"type": "INTEGER"}, "button": {"type": "STRING"}, "double": {"type": "BOOLEAN"}}, "required": ["x", "y"]}},
            {"name": "scroll_screen", "description": "Scrolls the active window up (positive number like 500) or down (negative number like -500).", "parameters": {"type": "OBJECT", "properties": {"clicks": {"type": "INTEGER"}}, "required": ["clicks"]}},
            {"name": "read_clipboard", "description": "Reads the current text copied in the Windows clipboard.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "write_clipboard", "description": "Copies text into the Windows clipboard.", "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING"}}, "required": ["text"]}},
            {"name": "sleep_vector", "description": "Puts V.E.C.T.O.R. into offline 'Hey Vector' wake-word standby mode without exiting the program.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "shutdown_vector", "description": "Completely shuts down and exits the V.E.C.T.O.R. AI assistant program.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "shutdown_pc", "description": "Shuts down the physical Windows computer/PC. MUST ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "restart_pc", "description": "Restarts the physical Windows computer/PC. MUST ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "check_system_health", "description": "Checks CPU, RAM, battery, and disk space.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "optimize_system_performance", "description": "Runs PowerShell to clear temp files, reduce RAM usage, and check WinSPRLevel. MUST ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {}}},
            {"name": "hunt_and_terminate_process", "description": "Finds and kills a specific background process. MUST ask for verbal confirmation first.", "parameters": {"type": "OBJECT", "properties": {"process_name": {"type": "STRING"}}, "required": ["process_name"]}},
            {
                "name": "analyze_screen", 
                "description": "Takes a screenshot of the user's active monitor and answers a specific question about what is on the screen.", 
                "parameters": {
                    "type": "OBJECT", 
                    "properties": {
                        "question": {"type": "STRING", "description": "The specific question the user wants answered about the screen."}
                    }, 
                    "required": ["question"]
                }
            },
            {
                "name": "manage_memory", 
                "description": "Add, update, or delete a fact in your SQLite database.", 
                "parameters": {
                    "type": "OBJECT", 
                    "properties": {
                        "action": {"type": "STRING", "description": "'add', 'update', or 'delete'"},
                        "fact_id": {"type": "INTEGER", "description": "The ID number of the fact (ignore for 'add')."},
                        "fact_text": {"type": "STRING", "description": "The text of the new or updated fact."}
                    }, 
                    "required": ["action"]
                }
            },
            {
                "name": "manage_files", 
                "description": "Read, write, append, move, delete, or list files. ALWAYS ask for verbal confirmation before deleting or overwriting.", 
                "parameters": {
                    "type": "OBJECT", 
                    "properties": {
                        "action": {"type": "STRING", "description": "'read', 'write', 'append', 'rename', 'delete', or 'list'"},
                        "filename": {"type": "STRING", "description": "Just the file name."},
                        "location": {"type": "STRING", "description": "MUST BE ONE OF THESE EXACT WORDS: 'desktop', 'documents', 'downloads', 'project', or 'd_drive'."},
                        "content": {"type": "STRING", "description": "The text to write or append."},
                        "new_filename": {"type": "STRING", "description": "The new file name."},
                        "new_location": {"type": "STRING", "description": "The new location."}
                    }, 
                    "required": ["action", "location"]
                }
            },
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
            if name == "check_weather":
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
                action = args.get("action")
                fact_id = args.get("fact_id")
                fact_text = args.get("fact_text")
                cursor = self.db_conn.cursor()
                if action == "add":
                    cursor.execute("INSERT INTO memory (fact) VALUES (?)", (fact_text,))
                    result = f"Successfully added to permanent memory: {fact_text}"
                elif action == "update" and fact_id:
                    cursor.execute("UPDATE memory SET fact = ? WHERE id = ?", (fact_text, fact_id))
                    result = f"Successfully updated memory ID {fact_id}."
                elif action == "delete" and fact_id:
                    cursor.execute("DELETE FROM memory WHERE id = ?", (fact_id,))
                    result = f"Successfully deleted memory ID {fact_id}."
                self.db_conn.commit()
            elif name == "optimize_system_performance":
                result = await asyncio.to_thread(self.hands.optimize_system_performance)
            elif name == "hunt_and_terminate_process":
                result = await asyncio.to_thread(self.hands.hunt_and_terminate_process, args.get("process_name", "mc-fw-host"))
            elif name == "manage_files":
                result = await asyncio.to_thread(self.files.manage, args.get("action"), args.get("filename", ""), args.get("location", "project"), args.get("content"), args.get("new_filename"), args.get("new_location"))
            elif name == "sleep_vector":
                result = "Entering wake-word standby mode, Boss. Say Hey Vector whenever you need me."
                threading.Thread(target=self._trigger_delayed_standby, daemon=True).start()
            elif name == "shutdown_vector":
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
        time.sleep(1.5)
        while self._is_speaking:
            time.sleep(0.2)
        time.sleep(0.3)
        self._in_standby = True

    async def _handle_tool_calls(self, function_calls):
        """Runs tool calls sequentially in the background so session.receive() never freezes."""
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
        time.sleep(2) 
        while self._is_speaking:
            time.sleep(0.2) 
        time.sleep(0.5)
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
        """Converts raw model responses into short, beautifully readable bullet points."""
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
        """Exits the TaskGroup and returns V.E.C.T.O.R. to offline standby when triggered or idle."""
        while True:
            await asyncio.sleep(0.5)
            if self._in_standby:
                raise StandbyInterrupt()
            if self.input_mode == "voice" and not self._is_speaking and not self._running_tool:
                if (time.time() - self._last_activity_time) >= STANDBY_IDLE_SECONDS:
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
        vector_os._stop_wake_listener()
        print(f"\n{CLR_CORAL}[System Shutdown]: Powering down V.E.C.T.O.R.{CLR_RESET}")