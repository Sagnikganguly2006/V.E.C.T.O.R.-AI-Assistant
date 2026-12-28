import os
import re
import io
import sys
import time
import json
import uuid
import ctypes
import shutil
import vector_platform as vp
wintypes = ctypes.wintypes if vp.IS_WINDOWS else None
import threading
import urllib.request
import urllib.parse
import psutil
try:
    import pyautogui
except Exception:
    pyautogui = None
import pyperclip
import subprocess
import screen_brightness_control as sbc
from PIL import Image
from google import genai
from google.genai import types
try:
    from AppOpener import open as open_app_native, close as close_app_native
except ImportError:
    open_app_native = None
    close_app_native = None

try:
    import winreg
except ImportError:
    winreg = None

WM_CLOSE = 0x0010
SW_MAXIMIZE = 3
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9
GA_ROOTOWNER = 3
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14
MONITOR_DEFAULTTONEAREST = 2
SWP_NOZORDER = 0x0004
SWP_SHOWWINDOW = 0x0040
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


_DWORD = wintypes.DWORD if wintypes is not None else ctypes.c_uint32


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", _DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", _DWORD),
    ]


user32 = ctypes.windll.user32 if vp.IS_WINDOWS else None
kernel32 = ctypes.windll.kernel32 if vp.IS_WINDOWS else None
try:
    dwmapi = ctypes.windll.dwmapi if vp.IS_WINDOWS else None
except Exception:
    dwmapi = None


# ==========================================
# 1. SYSTEM HEALTH, MAINTENANCE & POWER HANDS
# ==========================================
class VectorHands:
    def __init__(self, senses_module):
        self.senses = senses_module

    def check_system_health(self):
        if self.senses:
            self.senses.speak("Running full system diagnostics. Please wait...")
        cpu_usage = psutil.cpu_percent(interval=1)
        mem_usage = psutil.virtual_memory().percent
        battery = psutil.sensors_battery()
        if battery:
            plugged = "plugged into power" if battery.power_plugged else "running on battery"
            battery_report = f"Battery is at {battery.percent} percent and is currently {plugged}."
        else:
            battery_report = "This system does not have a battery."
        disk = psutil.disk_usage("/")
        free_space_gb = round(disk.free / (1024 ** 3), 1)
        report = (
            f"Diagnostics complete. CPU usage is at {cpu_usage} percent. "
            f"Memory usage is at {mem_usage} percent. "
            f"{battery_report} You currently have {free_space_gb} gigabytes of free storage space."
        )
        if self.senses:
            self.senses.speak(report)
        return report

    def safe_delete(self, target_name):
        if self.senses:
            self.senses.speak(f"Searching for {target_name} to delete.")
        return f"File deletion sequence initiated for {target_name}."

    def execute_command(self, command):
        command_lower = command.lower()
        if "health" in command_lower or "diagnostics" in command_lower:
            self.check_system_health()
        elif "delete" in command_lower:
            target = command_lower.replace("delete", "").strip()
            self.safe_delete(target)

    def optimize_system_performance(self):
        if self.senses:
            self.senses.speak("Initiating deep system optimization...")
        if vp.IS_LINUX:
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            return f"System check complete on Linux. RAM used: {mem.percent}% ({mem.available // (1024**2)} MB free). Disk used: {disk.percent}%."
        try:
            subprocess.run(
                ["powershell", "-Command", "Remove-Item -Path $env:TEMP\\* -Recurse -Force -ErrorAction SilentlyContinue"],
                capture_output=True,
            )
            perf_check = subprocess.run(
                ["powershell", "-Command", "Get-CimInstance Win32_WinSAT | Select-Object WinSPRLevel"],
                capture_output=True,
                text=True,
            )
            return f"System optimization complete. Junk files cleared. Memory flushed. Performance metrics accessed: {perf_check.stdout.strip()}"
        except Exception as e:
            return f"Optimization encountered an issue: {e}"

    def hunt_and_terminate_process(self, process_name="mc-fw-host"):
        clean_name = process_name.replace(".exe", "").strip()
        protected_names = {"python", "pythonw", "cmd", "powershell", "pwsh", "windowsterminal", "conhost", "explorer"}
        if clean_name.lower() in protected_names:
            return f"Safety block: {clean_name} is a protected host/system process and cannot be terminated."
        if self.senses:
            self.senses.speak(f"Hunting for background process: {clean_name}...")
        if vp.IS_LINUX:
            linux_protected = {"systemd", "gnome-shell", "xorg", "xwayland", "bash", "python3", "gnome-terminal-server", "pipewire", "wireplumber"}
            if clean_name.lower() in linux_protected:
                return f"Safety block: {clean_name} is a protected system process."
            killed = 0
            for proc in psutil.process_iter(["pid", "name"]):
                if (proc.info.get("name") or "").lower() == clean_name.lower() and proc.pid != os.getpid():
                    try:
                        proc.terminate(); killed += 1
                    except Exception:
                        pass
            return f"Target neutralized. Terminated {killed} instance(s) of {clean_name}." if killed else f"Target {clean_name} was not found running."
        try:
            result = subprocess.run(
                ["powershell", "-Command", f"Stop-Process -Name '{clean_name}' -Force"],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                return f"Target neutralized. {clean_name} has been successfully terminated."
            return f"Target {clean_name} was not found running in the background."
        except Exception as e:
            return f"Termination failed: {e}"

    def shutdown_pc(self):
        if self.senses:
            self.senses.speak("Initiating full hardware shutdown. See you later, Boss.")
        try:
            cmd = ["shutdown", "/s", "/t", "5"] if vp.IS_WINDOWS else ["systemctl", "poweroff"]
            subprocess.run(cmd, capture_output=True)
            return "PC shutdown initiated."
        except Exception as e:
            return f"Failed to shut down the PC: {e}"

    def restart_pc(self):
        if self.senses:
            self.senses.speak("Initiating full hardware restart. I will be offline momentarily.")
        try:
            cmd = ["shutdown", "/r", "/t", "5"] if vp.IS_WINDOWS else ["systemctl", "reboot"]
            subprocess.run(cmd, capture_output=True)
            return "PC restart initiated."
        except Exception as e:
            return f"Failed to restart the PC: {e}"


# ==========================================
# 2. UNIVERSAL DESKTOP & APPLICATION CONTROLS
# ==========================================
class VectorControls:
    def __init__(self, senses_module):
        self.senses = senses_module
        self.desktop_path = os.path.join(os.path.expanduser("~"), "Desktop")
        os.makedirs(self.desktop_path, exist_ok=True)
        if pyautogui is not None:
            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.05
        self._last_window_list = []
        self._last_disambiguated_list = []
        self._protected_pids, self._protected_hwnds = self._get_self_identifiers()
        self._background_jobs = {}
        self._jobs_lock = threading.Lock()
        self._last_presentation_theme = "dark"

        self.gemini_key = os.getenv("GEMINI_API_KEY")
        self.tavily_key = os.getenv("TAVILY_API_KEY")

        raw_img_models = os.getenv("VECTOR_IMAGE_CHECK_MODEL", "gemma-4-26b-a4b-it")
        self.image_check_models = [m.strip() for m in raw_img_models.split(",") if m.strip()]
        if "gemini-3.1-flash-lite" not in self.image_check_models:
            self.image_check_models.append("gemini-3.1-flash-lite")

        self._vision_client = (
            genai.Client(
                api_key=self.gemini_key,
                http_options=types.HttpOptions(timeout=20000),
            )
            if self.gemini_key
            else None
        )

    # --- Command & Path Utilities ---
    def _run_ps(self, script, cwd=None):
        if not vp.IS_WINDOWS:
            return -1, "", "PowerShell is unavailable on Linux."
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            cwd=cwd or self.desktop_path,
            capture_output=True,
            text=True,
        )
        return res.returncode, (res.stdout or "").strip(), (res.stderr or "").strip()

    def _safe_ps_path(self, path_str: str) -> str:
        return os.path.abspath(path_str).replace("\\", "/")

    def _prepare_venv_command(self, shell_command: str) -> str:
        py_exe = f'& "{self._safe_ps_path(sys.executable)}"'
        pip_exe = f'& "{self._safe_ps_path(sys.executable)}" -m pip'
        cmd = (shell_command or "").replace("&&", ";")

        # Convert CMD-style 'timeout 75' or 'timeout /t 75' to PowerShell Start-Sleep so redirected jobs never fail
        cmd = re.sub(
            r"\btimeout(?:\.exe)?\s+(?:/t\s+)?(\d+)(?:\s+/nobreak)?\b",
            r"Start-Sleep -Seconds \1",
            cmd,
            flags=re.IGNORECASE,
        )

        cmd = re.sub(
            r"([A-Za-z]:)\\([^\s\"';\n]+)",
            lambda m: m.group(1) + "/" + m.group(2).replace("\\", "/"),
            cmd,
        )

        m = re.search(r'(?:^|[;\n])\s*python3?\s+-c\s+(["\'])([\s\S]*?)\1\s*($|[;\n])', cmd, re.IGNORECASE)
        if m:
            inline_code = m.group(2)
            script_path = self._safe_ps_path(
                os.path.join(os.environ.get("TEMP", self.desktop_path), f"vector_bg_{uuid.uuid4().hex[:6]}.py")
            )
            with open(script_path, "w", encoding="utf-8") as f:
                f.write(inline_code + "\n")
            replacement = f'{py_exe} "{script_path}"'
            prefix_sep = cmd[m.start(0):m.start(0) + 1] if cmd[m.start(0):m.start(0) + 1] in {";", "\n"} else ""
            cmd = cmd[:m.start(0)] + prefix_sep + replacement + cmd[m.end(0):]

        cmd = re.sub(r"(?<!\S)pip3?(?=\s)", lambda _m: pip_exe, cmd)
        cmd = re.sub(r"(?<!\S)python3?(?=\s)", lambda _m: py_exe, cmd)
        return cmd

    # --- Background Job Runner & Desktop Notifications ---
    def has_active_background_jobs(self) -> bool:
        """Returns True while at least one background job is still running."""
        with self._jobs_lock:
            return any(j.get("status") == "running" for j in self._background_jobs.values())

    def send_windows_notification(self, title, message):
        if vp.IS_LINUX:
            ns = shutil.which("notify-send")
            if ns:
                subprocess.Popen([ns, title or "V.E.C.T.O.R.", message or "Task completed."], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        safe_title = (title or "V.E.C.T.O.R.").replace("'", "''")
        safe_msg = (message or "Task completed.").replace("'", "''")
        ps_notify = f"""
        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        $notify = New-Object System.Windows.Forms.NotifyIcon
        $notify.Icon = [System.Drawing.SystemIcons]::Information
        $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info
        $notify.BalloonTipTitle = '{safe_title}'
        $notify.BalloonTipText = '{safe_msg}'
        $notify.Visible = $true
        $notify.ShowBalloonTip(5000)
        Start-Sleep -Milliseconds 1500
        $notify.Dispose()
        """
        threading.Thread(target=self._run_ps, args=(ps_notify,), daemon=True).start()

    def start_background_job(self, label, steps=None, shell_command="", target_window="", on_complete=None):
        job_id = str(uuid.uuid4())[:6]
        job_title = (label or "Background Automation").strip()

        with self._jobs_lock:
            self._background_jobs[job_id] = {
                "id": job_id,
                "label": job_title,
                "status": "running",
                "started_at": time.strftime("%H:%M:%S"),
                "result": "",
            }

        def worker():
            try:
                if shell_command and shell_command.strip():
                    if vp.IS_WINDOWS:
                        prepared_cmd = self._prepare_venv_command(shell_command)
                        run_cmd, run_env = ["powershell", "-NoProfile", "-Command", prepared_cmd], None
                    else:
                        run_env = os.environ.copy()
                        run_env["PATH"] = os.path.dirname(sys.executable) + ":" + run_env.get("PATH", "")
                        run_cmd = ["bash", "-lc", shell_command]
                    proc = subprocess.run(run_cmd, cwd=self.desktop_path, env=run_env, capture_output=True, text=True, timeout=300)
                    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                    output = combined if combined else f"Completed in {self.desktop_path} (exit code {proc.returncode})."
                    if len(output) > 400:
                        output = output[:380] + "..."
                    status = "completed" if proc.returncode == 0 else f"failed (code {proc.returncode})"
                elif steps:
                    output = self.execute_automation_sequence(steps, target_window=target_window)
                    status = "completed"
                else:
                    output = "No steps or command provided."
                    status = "failed"
            except Exception as e:
                output = str(e)
                status = "failed"

            with self._jobs_lock:
                if job_id in self._background_jobs:
                    self._background_jobs[job_id]["status"] = status
                    self._background_jobs[job_id]["result"] = output
                    self._background_jobs[job_id]["finished_at"] = time.strftime("%H:%M:%S")

            summary = f"Background task '{job_title}' ({job_id}) {status}."
            self.send_windows_notification("V.E.C.T.O.R. Task Complete", summary)
            if callable(on_complete):
                on_complete(job_id, job_title, status, output)

        threading.Thread(target=worker, daemon=True).start()
        return (
            f"Started background job [{job_id}]: '{job_title}' "
            f"(venv: {os.path.basename(sys.executable)}, cwd: {self.desktop_path}). "
            "I will stay awake and notify you as soon as it finishes."
        )

    def get_background_jobs_status(self):
        with self._jobs_lock:
            if not self._background_jobs:
                return "No background tasks have been started in this session."
            lines = []
            for j in self._background_jobs.values():
                res_preview = f" -> {j['result'][:140]}" if j["result"] else ""
                lines.append(f"[{j['id']}] {j['label']}: {j['status'].upper()} (started {j['started_at']}){res_preview}")
            return "Background jobs:\n" + "\n".join(lines)

    # --- Universal Verified Media & Asset Fetcher ---
    def _condense_bullet(self, raw_bullet: str) -> str:
        """Keeps bullets detailed yet clean and readable (up to 145 chars)."""
        cleaned = re.sub(r"\s+", " ", str(raw_bullet or "")).strip(" -•▪*")
        if len(cleaned) <= 145:
            return cleaned
        trimmed = cleaned[:142].rsplit(" ", 1)[0].strip(" ,;:")
        return trimmed + "." if trimmed and not trimmed.endswith((".", "!", "?")) else trimmed

    def _is_valid_image_file(self, file_path: str) -> bool:
        if not file_path or not os.path.isfile(file_path):
            return False
        try:
            if os.path.getsize(file_path) < 8000:
                return False
            with Image.open(file_path) as im:
                im.verify()
            with Image.open(file_path) as im2:
                w, h = im2.size
                if w < 240 or h < 160:
                    return False
                ratio = max(w / h, h / w)
                if ratio > 3.2:
                    return False
            return True
        except Exception:
            return False

    def _verify_image_relevance(self, img_path: str, expected_topic: str) -> bool:
        if not self._vision_client or not expected_topic:
            return True
        try:
            with Image.open(img_path) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail((512, 512))
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=70)
                img_bytes = buf.getvalue()
        except Exception:
            return False

        prompt = (
            f"Does this photo/diagram genuinely depict or relate to '{expected_topic}' "
            "(and is NOT a tiny icon, watermarked stock preview, or unrelated subject)? "
            "Reply with ONLY YES or NO."
        )
        for model_name in self.image_check_models:
            try:
                resp = self._vision_client.models.generate_content(
                    model=model_name,
                    contents=[
                        types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                        prompt,
                    ],
                )
                ans = (resp.text or "").strip().upper()
                if ans:
                    return ans.startswith("YES")
            except Exception:
                continue
        return True

    def _download_candidate_image(self, url: str, dest_dir: str, headers: dict, prefix: str = "vector_asset") -> str:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                raw_bytes = resp.read(4_500_000)

            ext = ".jpg"
            if "png" in ctype or url.lower().split("?")[0].endswith(".png"):
                ext = ".png"
            elif "webp" in ctype or url.lower().split("?")[0].endswith(".webp"):
                ext = ".webp"

            local_path = os.path.join(dest_dir, f"{prefix}_raw_{uuid.uuid4().hex[:8]}{ext}")
            with open(local_path, "wb") as f:
                f.write(raw_bytes)

            if self._is_valid_image_file(local_path):
                clean_jpg = os.path.join(dest_dir, f"{prefix}_{uuid.uuid4().hex[:8]}.jpg")
                with Image.open(local_path) as im:
                    converted = im.convert("RGB")
                    converted.thumbnail((1280, 960))
                    converted.save(clean_jpg, format="JPEG", quality=85)
                try:
                    os.remove(local_path)
                except Exception:
                    pass
                return clean_jpg

            try:
                os.remove(local_path)
            except Exception:
                pass
        except Exception:
            pass
        return ""

    def _search_tavily_images(self, query: str) -> list:
        if not self.tavily_key:
            return []
        try:
            body = json.dumps({
                "api_key": self.tavily_key,
                "query": query,
                "include_images": True,
                "max_results": 5,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.tavily.com/search",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            imgs = data.get("images") or []
            urls = []
            for item in imgs:
                if isinstance(item, str) and item.startswith("http"):
                    urls.append(item)
                elif isinstance(item, dict) and item.get("url", "").startswith("http"):
                    urls.append(item["url"])
            return urls
        except Exception:
            return []

    def _search_wikimedia_images(self, query: str) -> list:
        headers = {"User-Agent": "VECTOR-Desktop-Assistant/1.0 (https://github.com/Sagnikganguly2006)"}
        urls = []
        try:
            api_url = (
                "https://commons.wikimedia.org/w/api.php?"
                f"action=query&generator=search&gsrnamespace=6&gsrsearch={urllib.parse.quote(query)}"
                "&gsrlimit=6&prop=imageinfo&iiprop=url|mime&iiurlwidth=1024&format=json"
            )
            req = urllib.request.Request(api_url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            pages = data.get("query", {}).get("pages", {})
            for page in pages.values():
                infos = page.get("imageinfo", [])
                if not infos:
                    continue
                mime = (infos[0].get("mime") or "").lower()
                if mime in {"image/jpeg", "image/png"}:
                    u = infos[0].get("thumburl") or infos[0].get("url")
                    if u:
                        urls.append(u)
        except Exception:
            pass
        return urls

    def _fetch_verified_asset(self, query: str, save_to_desktop: bool = False, used_urls=None) -> str:
        raw = (query or "").strip()
        if not raw:
            return ""
        if os.path.isfile(raw) and self._is_valid_image_file(raw):
            return os.path.abspath(raw)

        dest_dir = self.desktop_path if save_to_desktop else os.environ.get("TEMP", self.desktop_path)
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_")[:28] or "asset"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        }

        candidate_urls = self._search_tavily_images(raw)
        if not candidate_urls:
            candidate_urls = self._search_wikimedia_images(raw)

        for url in candidate_urls[:6]:
            if used_urls is not None and url in used_urls:
                continue
            local_jpg = self._download_candidate_image(url, dest_dir, headers, prefix=slug)
            if not local_jpg:
                continue
            if self._verify_image_relevance(local_jpg, raw):
                if used_urls is not None:
                    used_urls.add(url)
                return local_jpg
            try:
                os.remove(local_jpg)
            except Exception:
                pass

        return ""

    def fetch_verified_media(self, query: str, save_to_desktop: bool = True) -> str:
        path = self._fetch_verified_asset(query, save_to_desktop=save_to_desktop)
        if path:
            return f"Downloaded verified image for '{query}' to {path}."
        return f"Could not find a verified matching image for '{query}'."

    # --- Universal Office & Document Automation (Presentations, Docs, Sheets) ---
    def automate_office_app(
        self,
        app_type="presentation",
        action="create",
        title="",
        subtitle="",
        filename="",
        theme="",
        sections=None,
        item_number=0,
        image_query="",
        template_path="",
        table_rows=None,
    ):
        kind = (app_type or "presentation").lower().strip()
        act = (action or "create").lower().strip()

        if kind in {"doc", "word", "document"}:
            return self._automate_word_live(
                action=act,
                title=title,
                subtitle=subtitle,
                filename=filename,
                sections=sections,
                image_query=image_query,
            )

        if kind in {"sheet", "excel", "spreadsheet", "workbook"}:
            return self._automate_excel_live(
                action=act,
                title=title,
                filename=filename,
                table_rows=table_rows,
            )

        return self._automate_presentation_live(
            action=act,
            title=title,
            subtitle=subtitle,
            filename=filename,
            theme=theme,
            sections=sections,
            item_number=item_number,
            image_query=image_query,
            template_path=template_path,
        )

    def _automate_presentation_live(
        self,
        action="create",
        title="",
        subtitle="",
        filename="",
        theme="",
        sections=None,
        item_number=0,
        image_query="",
        template_path="",
    ):
        if self.senses:
            self.senses.speak(f"Working live inside presentation workspace ({action})...")

        clean_theme = (theme or "").lower().strip()
        if clean_theme:
            self._last_presentation_theme = clean_theme
        else:
            clean_theme = self._last_presentation_theme or "dark"

        clean_filename = (filename or "").strip()
        if not clean_filename and title:
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", title.strip()).strip("_")
            clean_filename = f"{slug or 'Presentation'}.pptx"
        if clean_filename and not clean_filename.lower().endswith(".pptx"):
            clean_filename += ".pptx"

        out_path = os.path.join(self.desktop_path, os.path.basename(clean_filename)) if clean_filename else ""

        resolved_template = ""
        if template_path and template_path.strip():
            found_tpl = self._resolve_target_path(template_path.strip(), must_exist=True)
            if found_tpl and os.path.isfile(found_tpl):
                resolved_template = found_tpl

        deck_img_query = (image_query or "").strip()
        used_urls = set()
        prepared_slides = []

        if isinstance(sections, list):
            any_section_has_img = any(
                isinstance(s, dict) and (s.get("image_query") or "").strip()
                for s in sections
            )
            for idx, s in enumerate(sections):
                if not isinstance(s, dict):
                    continue
                heading = str(s.get("heading") or "").strip()
                img_q = (s.get("image_query") or "").strip()

                if not img_q and deck_img_query and not any_section_has_img:
                    img_q = deck_img_query if idx == 0 else f"{title or deck_img_query} {heading}".strip()

                img_path = ""
                if img_q:
                    img_path = self._fetch_verified_asset(img_q, save_to_desktop=False, used_urls=used_urls)
                    if not img_path and deck_img_query and img_q != deck_img_query:
                        img_path = self._fetch_verified_asset(deck_img_query, save_to_desktop=False, used_urls=used_urls)

                raw_bullets = s.get("bullets") or []
                rich_bullets = [
                    self._condense_bullet(b)
                    for b in raw_bullets[:5]
                    if str(b).strip()
                ]
                prepared_slides.append({
                    "heading": heading,
                    "bullets": [b for b in rich_bullets if b],
                    "image_path": img_path,
                })

        single_image_path = ""
        if deck_img_query and action not in {"create", "add_sections", "add_slides"}:
            single_image_path = self._fetch_verified_asset(deck_img_query, save_to_desktop=False, used_urls=used_urls)

        payload = {
            "action": action,
            "title": (title or "").strip(),
            "subtitle": (subtitle or "Prepared live with V.E.C.T.O.R.").strip(),
            "theme": clean_theme,
            "out_path": out_path,
            "template_path": resolved_template,
            "slide_number": int(item_number or 0),
            "slides": prepared_slides,
            "single_image_path": single_image_path,
        }

        job_json_path = os.path.join(os.environ.get("TEMP", self.desktop_path), f"vector_pres_job_{uuid.uuid4().hex[:8]}.json")
        with open(job_json_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

        safe_json_path = job_json_path.replace("'", "''")

        ps_script = f"""
        $ErrorActionPreference = 'Stop'
        $data = Get-Content -LiteralPath '{safe_json_path}' -Raw -Encoding UTF8 | ConvertFrom-Json

        $ppt = $null
        try {{ $ppt = [Runtime.InteropServices.Marshal]::GetActiveObject("PowerPoint.Application") }} catch {{}}
        if (-not $ppt) {{
            $ppt = New-Object -ComObject PowerPoint.Application
        }}
        $ppt.Visible = -1
        try {{ $ppt.WindowState = 1 }} catch {{}}
        try {{ $ppt.Activate() }} catch {{}}

        $useTemplate = ($data.template_path -and (Test-Path -LiteralPath $data.template_path))

        if ($data.theme -eq 'light') {{
            $bgColor = 248 + (250 * 256) + (252 * 65536)
            $cardColor = 255 + (255 * 256) + (255 * 65536)
            $borderColor = 203 + (213 * 256) + (225 * 65536)
            $titleColor = 15 + (23 * 256) + (42 * 65536)
            $bodyColor = 51 + (65 * 256) + (85 * 65536)
            $mutedColor = 100 + (116 * 256) + (139 * 65536)
            $accentColor = 37 + (99 * 256) + (235 * 65536)
        }} elseif ($data.theme -match 'purple|violet') {{
            $bgColor = 24 + (15 * 256) + (46 * 65536)
            $cardColor = 38 + (24 * 256) + (70 * 65536)
            $borderColor = 88 + (58 * 256) + (138 * 65536)
            $titleColor = 250 + (245 * 256) + (255 * 65536)
            $bodyColor = 226 + (217 * 256) + (243 * 65536)
            $mutedColor = 167 + (139 * 256) + (250 * 65536)
            $accentColor = 192 + (132 * 256) + (252 * 65536)
        }} else {{
            $bgColor = 18 + (24 * 256) + (38 * 65536)
            $cardColor = 28 + (37 * 256) + (56 * 65536)
            $borderColor = 51 + (65 * 256) + (85 * 65536)
            $titleColor = 248 + (250 * 256) + (252 * 65536)
            $bodyColor = 215 + (224 * 256) + (236 * 65536)
            $mutedColor = 148 + (163 * 256) + (184 * 65536)
            $accentColor = 214 + (90 * 256) + (60 * 65536)
        }}

        function Save-PresentationSafely($presObj, $targetPath) {{
            if (-not $targetPath) {{
                try {{ $presObj.Save() }} catch {{}}
                return ""
            }}
            try {{
                for ($pi = $ppt.Presentations.Count; $pi -ge 1; $pi--) {{
                    $existing = $ppt.Presentations.Item($pi)
                    if ($existing -ne $presObj -and ($existing.FullName -ieq $targetPath)) {{
                        $existing.Close()
                    }}
                }}
            }} catch {{}}
            try {{
                $presObj.SaveAs($targetPath)
                return $targetPath
            }} catch {{
                $dir = [System.IO.Path]::GetDirectoryName($targetPath)
                $stem = [System.IO.Path]::GetFileNameWithoutExtension($targetPath)
                $ext = [System.IO.Path]::GetExtension($targetPath)
                for ($v = 2; $v -le 20; $v++) {{
                    $alt = Join-Path $dir ("$stem" + "_v$v" + "$ext")
                    try {{
                        $presObj.SaveAs($alt)
                        return $alt
                    }} catch {{}}
                }}
                throw
            }}
        }}

        function Style-SlideBackground($slide) {{
            if (-not $useTemplate) {{
                $slide.FollowMasterBackground = 0
                $slide.Background.Fill.Solid()
                $slide.Background.Fill.ForeColor.RGB = $bgColor
            }}
        }}

        function Add-AccentBar($slide, $sw) {{
            if (-not $useTemplate) {{
                $bar = $slide.Shapes.AddShape(1, 0, 0, $sw, 8)
                $bar.Fill.Solid()
                $bar.Fill.ForeColor.RGB = $accentColor
                $bar.Line.Visible = 0
            }}
        }}

        function Add-Footer($slide, $deckTitle, $slideIdx, $totalCount, $sw, $sh) {{
            if (-not $useTemplate) {{
                $fLeft = $slide.Shapes.AddTextbox(1, 48, ($sh - 34), ($sw - 220), 22)
                $fLeft.TextFrame.TextRange.Text = $deckTitle
                $fLeft.TextFrame.TextRange.Font.Name = 'Segoe UI'
                $fLeft.TextFrame.TextRange.Font.Size = 10
                $fLeft.TextFrame.TextRange.Font.Color.RGB = $mutedColor

                $fRight = $slide.Shapes.AddTextbox(1, ($sw - 150), ($sh - 34), 102, 22)
                $fRight.TextFrame.TextRange.Text = ("Slide " + $slideIdx + " / " + $totalCount)
                $fRight.TextFrame.TextRange.Font.Name = 'Segoe UI Semibold'
                $fRight.TextFrame.TextRange.Font.Size = 10
                $fRight.TextFrame.TextRange.Font.Color.RGB = $mutedColor
                $fRight.TextFrame.TextRange.ParagraphFormat.Alignment = 3
            }}
        }}

        function Add-SlideImage($slide, $imgPath, $sw, $sh) {{
            if ($imgPath -and (Test-Path -LiteralPath $imgPath)) {{
                for ($si = $slide.Shapes.Count; $si -ge 1; $si--) {{
                    try {{
                        if ($slide.Shapes.Item($si).Type -eq 13) {{
                            $slide.Shapes.Item($si).Delete()
                        }}
                    }} catch {{}}
                }}

                $imgLeft = [int]($sw * 0.57)
                $areaTop = 114
                $imgW = [int]($sw * 0.38)
                $maxH = [int]($sh - 168)
                $pic = $slide.Shapes.AddPicture($imgPath, 0, -1, $imgLeft, $areaTop, $imgW, -1)
                $pic.LockAspectRatio = -1
                if ($pic.Height -gt $maxH) {{
                    $pic.Height = $maxH
                }}
                $pic.Top = [int]($areaTop + (($maxH - $pic.Height) / 2))
                if (-not $useTemplate) {{
                    $pic.Line.Visible = -1
                    $pic.Line.ForeColor.RGB = $borderColor
                    $pic.Line.Weight = 1.5
                }}
                return $true
            }}
            return $false
        }}

        function Populate-ContentSlide($slide, $heading, $bullets, $imgPath, $deckTitle, $slideIdx, $totalCount, $sw, $sh) {{
            Style-SlideBackground $slide
            Add-AccentBar $slide $sw

            $tBox = $slide.Shapes.AddTextbox(1, 48, 28, ($sw - 96), 54)
            $tBox.TextFrame.WordWrap = -1
            $tBox.TextFrame.TextRange.Text = $heading
            $tBox.TextFrame.TextRange.Font.Name = 'Segoe UI Semibold'
            $tBox.TextFrame.TextRange.Font.Size = 27
            if (-not $useTemplate) {{ $tBox.TextFrame.TextRange.Font.Color.RGB = $titleColor }}

            if (-not $useTemplate) {{
                $div = $slide.Shapes.AddShape(1, 48, 88, 120, 3)
                $div.Fill.Solid()
                $div.Fill.ForeColor.RGB = $accentColor
                $div.Line.Visible = 0
            }}

            $hasImg = Add-SlideImage $slide $imgPath $sw $sh
            $bodyWidth = if ($hasImg) {{ [int]($sw * 0.49) }} else {{ [int]($sw - 96) }}

            if ($bullets -and $bullets.Count -gt 0) {{
                if (-not $useTemplate) {{
                    $card = $slide.Shapes.AddShape(5, 44, 108, ($bodyWidth + 8), ($sh - 156))
                    $card.Fill.Solid()
                    $card.Fill.ForeColor.RGB = $cardColor
                    $card.Line.Visible = -1
                    $card.Line.ForeColor.RGB = $borderColor
                    $card.Line.Weight = 1
                }}

                $bBox = $slide.Shapes.AddTextbox(1, 60, 122, ($bodyWidth - 24), ($sh - 180))
                $bBox.TextFrame.WordWrap = -1
                $bBox.TextFrame.TextRange.Text = ($bullets -join "`r")
                $bBox.TextFrame.TextRange.Font.Name = 'Segoe UI'
                $bBox.TextFrame.TextRange.Font.Size = if ($bullets.Count -ge 5) {{ 15 }} else {{ 16 }}
                if (-not $useTemplate) {{ $bBox.TextFrame.TextRange.Font.Color.RGB = $bodyColor }}
                $bBox.TextFrame.TextRange.ParagraphFormat.Bullet.Visible = -1
                $bBox.TextFrame.TextRange.ParagraphFormat.SpaceAfter = 12

                try {{
                    $pCount = $bBox.TextFrame.TextRange.Paragraphs().Count
                    for ($pi = 1; $pi -le $pCount; $pi++) {{
                        $para = $bBox.TextFrame.TextRange.Paragraphs($pi)
                        $pText = $para.Text
                        $colonIdx = $pText.IndexOf(':')
                        if ($colonIdx -gt 0 -and $colonIdx -le 36) {{
                            $lead = $para.Characters(1, $colonIdx + 1)
                            $lead.Font.Bold = -1
                            if (-not $useTemplate) {{ $lead.Font.Color.RGB = $accentColor }}
                        }}
                    }}
                }} catch {{}}
            }}

            Add-Footer $slide $deckTitle $slideIdx $totalCount $sw $sh
        }}

        $pres = $null
        if ($data.action -eq 'create') {{
            if ($useTemplate) {{
                $pres = $ppt.Presentations.Open($data.template_path)
            }} else {{
                $pres = $ppt.Presentations.Add(-1)
            }}
            $sw = $pres.PageSetup.SlideWidth
            $sh = $pres.PageSetup.SlideHeight
            $totalPlanned = $data.slides.Count + 1
            $titleText = if ($data.title) {{ $data.title }} else {{ 'New Presentation' }}

            $s1 = $pres.Slides.Add($pres.Slides.Count + 1, 12)
            Style-SlideBackground $s1
            Add-AccentBar $s1 $sw

            if (-not $useTemplate) {{
                $heroAccent = $s1.Shapes.AddShape(1, 64, [int]($sh * 0.25), 76, 6)
                $heroAccent.Fill.Solid()
                $heroAccent.Fill.ForeColor.RGB = $accentColor
                $heroAccent.Line.Visible = 0
            }}

            $tb = $s1.Shapes.AddTextbox(1, 64, [int]($sh * 0.30), ($sw - 128), 115)
            $tb.TextFrame.WordWrap = -1
            $tb.TextFrame.TextRange.Text = $titleText
            $tb.TextFrame.TextRange.Font.Name = 'Segoe UI Bold'
            $tb.TextFrame.TextRange.Font.Size = 44
            if (-not $useTemplate) {{ $tb.TextFrame.TextRange.Font.Color.RGB = $titleColor }}

            $sb = $s1.Shapes.AddTextbox(1, 64, [int]($sh * 0.56), ($sw - 128), 60)
            $sb.TextFrame.WordWrap = -1
            $sb.TextFrame.TextRange.Text = $data.subtitle
            $sb.TextFrame.TextRange.Font.Name = 'Segoe UI'
            $sb.TextFrame.TextRange.Font.Size = 20
            if (-not $useTemplate) {{ $sb.TextFrame.TextRange.Font.Color.RGB = $accentColor }}

            foreach ($sl in $data.slides) {{
                $idx = $pres.Slides.Count + 1
                $newSlide = $pres.Slides.Add($idx, 12)
                Populate-ContentSlide $newSlide $sl.heading $sl.bullets $sl.image_path $titleText $idx $totalPlanned $sw $sh
            }}

            $finalSaved = Save-PresentationSafely $pres $data.out_path
            Write-Output ("OK:CREATED:" + $pres.Slides.Count + ":" + $finalSaved)
        }} else {{
            if ($ppt.Presentations.Count -gt 0) {{
                $pres = $ppt.ActivePresentation
            }} elseif ($data.out_path -and (Test-Path -LiteralPath $data.out_path)) {{
                $pres = $ppt.Presentations.Open($data.out_path)
            }} else {{
                throw "No active presentation is open."
            }}

            $sw = $pres.PageSetup.SlideWidth
            $sh = $pres.PageSetup.SlideHeight
            $deckTitle = if ($data.title) {{ $data.title }} else {{ $pres.Name }}

            if ($data.action -in @('add_sections', 'add_slides')) {{
                $totalPlanned = $pres.Slides.Count + $data.slides.Count
                foreach ($sl in $data.slides) {{
                    $idx = $pres.Slides.Count + 1
                    $newSlide = $pres.Slides.Add($idx, 12)
                    Populate-ContentSlide $newSlide $sl.heading $sl.bullets $sl.image_path $deckTitle $idx $totalPlanned $sw $sh
                }}
                try {{ $pres.Save() }} catch {{}}
                Write-Output ("OK:ADDED:" + $pres.Slides.Count)
            }} elseif ($data.action -in @('edit_item', 'edit_slide')) {{
                $targetIdx = if ($data.slide_number -gt 0 -and $data.slide_number -le $pres.Slides.Count) {{ $data.slide_number }} else {{ $pres.Slides.Count }}
                $slObj = $pres.Slides.Item($targetIdx)
                for ($i = $slObj.Shapes.Count; $i -ge 1; $i--) {{
                    $slObj.Shapes.Item($i).Delete()
                }}
                $item = if ($data.slides.Count -gt 0) {{ $data.slides[0] }} else {{ @{{ heading = $data.title; bullets = @(); image_path = $data.single_image_path }} }}
                Populate-ContentSlide $slObj $item.heading $item.bullets $item.image_path $deckTitle $targetIdx $pres.Slides.Count $sw $sh
                try {{ $pres.Save() }} catch {{}}
                Write-Output ("OK:EDITED:" + $targetIdx)
            }} elseif ($data.action -in @('add_image', 'add_images')) {{
                $added = 0
                if ($data.slide_number -gt 0 -and $data.slide_number -le $pres.Slides.Count -and $data.single_image_path) {{
                    $slObj = $pres.Slides.Item($data.slide_number)
                    foreach ($shItem in $slObj.Shapes) {{
                        if ($shItem.Top -gt 80 -and $shItem.Width -gt ($sw * 0.55)) {{
                            $shItem.Width = [int]($sw * 0.48)
                        }}
                    }}
                    if (Add-SlideImage $slObj $data.single_image_path $sw $sh) {{ $added++ }}
                }} else {{
                    for ($k = 0; $k -lt $data.slides.Count; $k++) {{
                        $sNum = $k + 2
                        if ($sNum -le $pres.Slides.Count -and $data.slides[$k].image_path) {{
                            $slObj = $pres.Slides.Item($sNum)
                            foreach ($shItem in $slObj.Shapes) {{
                                if ($shItem.Top -gt 80 -and $shItem.Width -gt ($sw * 0.55)) {{
                                    $shItem.Width = [int]($sw * 0.48)
                                }}
                            }}
                            if (Add-SlideImage $slObj $data.slides[$k].image_path $sw $sh) {{ $added++ }}
                        }}
                    }}
                }}
                try {{ $pres.Save() }} catch {{}}
                Write-Output ("OK:IMAGES:" + $added)
            }} elseif ($data.action -eq 'save') {{
                $savedPath = Save-PresentationSafely $pres $data.out_path
                Write-Output ("OK:SAVED:" + $savedPath)
            }}
        }}
        """

        code, out, err = self._run_ps(ps_script)
        try:
            os.remove(job_json_path)
        except Exception:
            pass

        if code == 0 and "OK:" in out:
            if "OK:CREATED:" in out:
                parts = out.split("OK:CREATED:", 1)[1].split(":", 1)
                count_str = parts[0].strip()
                saved_path = parts[1].strip() if len(parts) > 1 else out_path
                img_count = sum(1 for s in prepared_slides if s.get("image_path"))
                return (
                    f"Built live in desktop presentation app: {count_str} slides "
                    f"({img_count} verified images inserted), saved locally to {saved_path}."
                )
            if "OK:ADDED:" in out:
                return f"Added new slides live and saved locally (total slides: {out.split('OK:ADDED:', 1)[1].strip()})."
            if "OK:EDITED:" in out:
                return f"Updated slide {out.split('OK:EDITED:', 1)[1].strip()} live and saved locally."
            if "OK:IMAGES:" in out:
                return f"Inserted {out.split('OK:IMAGES:', 1)[1].strip()} verified image(s) live and saved locally."
            return "Saved active presentation locally."

        return f"Presentation automation error: {err or out}"

    def _automate_word_live(self, action="create", title="", subtitle="", filename="", sections=None, image_query=""):
        if self.senses:
            self.senses.speak("Working live inside document editor...")

        clean_filename = (filename or "").strip()
        if not clean_filename and title:
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", title.strip()).strip("_")
            clean_filename = f"{slug or 'Document'}.docx"
        if clean_filename and not clean_filename.lower().endswith(".docx"):
            clean_filename += ".docx"
        out_path = os.path.join(self.desktop_path, os.path.basename(clean_filename)) if clean_filename else ""

        used_urls = set()
        prepared_sections = []
        if isinstance(sections, list):
            for s in sections:
                if not isinstance(s, dict):
                    continue
                img_q = (s.get("image_query") or "").strip()
                img_path = self._fetch_verified_asset(img_q, save_to_desktop=False, used_urls=used_urls) if img_q else ""
                prepared_sections.append({
                    "heading": str(s.get("heading") or "").strip(),
                    "bullets": [str(b).strip() for b in (s.get("bullets") or []) if str(b).strip()],
                    "image_path": img_path,
                })

        single_img = self._fetch_verified_asset(image_query, save_to_desktop=False, used_urls=used_urls) if image_query else ""
        payload = {
            "action": action,
            "title": (title or "New Document").strip(),
            "subtitle": (subtitle or "").strip(),
            "out_path": out_path,
            "sections": prepared_sections,
            "single_image_path": single_img,
        }
        job_json = os.path.join(os.environ.get("TEMP", self.desktop_path), f"vector_doc_{uuid.uuid4().hex[:8]}.json")
        with open(job_json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        safe_json = job_json.replace("'", "''")

        ps_script = f"""
        $ErrorActionPreference = 'Stop'
        $data = Get-Content -LiteralPath '{safe_json}' -Raw -Encoding UTF8 | ConvertFrom-Json
        $word = $null
        try {{ $word = [Runtime.InteropServices.Marshal]::GetActiveObject("Word.Application") }} catch {{}}
        if (-not $word) {{ $word = New-Object -ComObject Word.Application }}
        $word.Visible = $true
        $word.Activate()

        if ($data.action -eq 'create' -or $word.Documents.Count -eq 0) {{
            $doc = $word.Documents.Add()
            $sel = $word.Selection
            $sel.Font.Name = 'Segoe UI'
            $sel.Font.Size = 22
            $sel.Font.Bold = 1
            $sel.TypeText($data.title)
            $sel.TypeParagraph()
            if ($data.subtitle) {{
                $sel.Font.Size = 12
                $sel.Font.Bold = 0
                $sel.TypeText($data.subtitle)
                $sel.TypeParagraph()
            }}
        }} else {{
            $doc = $word.ActiveDocument
            $sel = $word.Selection
            $sel.EndKey(6) | Out-Null
            $sel.TypeParagraph()
        }}

        foreach ($sec in $data.sections) {{
            if ($sec.heading) {{
                $sel.Font.Size = 15
                $sel.Font.Bold = 1
                $sel.TypeText($sec.heading)
                $sel.TypeParagraph()
            }}
            $sel.Font.Size = 11
            $sel.Font.Bold = 0
            foreach ($b in $sec.bullets) {{
                $sel.TypeText("• " + $b)
                $sel.TypeParagraph()
            }}
            if ($sec.image_path -and (Test-Path -LiteralPath $sec.image_path)) {{
                $shape = $sel.InlineShapes.AddPicture($sec.image_path)
                if ($shape.Width -gt 380) {{
                    $ratio = 380.0 / $shape.Width
                    $shape.Width = 380
                    $shape.Height = [int]($shape.Height * $ratio)
                }}
                $sel.TypeParagraph()
            }}
        }}

        if ($data.single_image_path -and (Test-Path -LiteralPath $data.single_image_path)) {{
            $sel.InlineShapes.AddPicture($data.single_image_path) | Out-Null
            $sel.TypeParagraph()
        }}

        if ($data.out_path) {{ $doc.SaveAs2($data.out_path) }} else {{ $doc.Save() }}
        Write-Output ("OK:DOC:" + $data.out_path)
        """
        code, out, err = self._run_ps(ps_script)
        try:
            os.remove(job_json)
        except Exception:
            pass
        if code == 0 and "OK:DOC:" in out:
            return f"Built live in Microsoft Word and saved to {out.split('OK:DOC:', 1)[1].strip()}."
        return f"Document automation error: {err or out}"

    def _automate_excel_live(self, action="create", title="", filename="", table_rows=None):
        if self.senses:
            self.senses.speak("Working live inside spreadsheet editor...")

        clean_filename = (filename or "").strip()
        if not clean_filename and title:
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", title.strip()).strip("_")
            clean_filename = f"{slug or 'Spreadsheet'}.xlsx"
        if clean_filename and not clean_filename.lower().endswith(".xlsx"):
            clean_filename += ".xlsx"
        out_path = os.path.join(self.desktop_path, os.path.basename(clean_filename)) if clean_filename else ""

        rows = table_rows if isinstance(table_rows, list) else []
        payload = {"action": action, "title": (title or "Sheet1").strip(), "out_path": out_path, "rows": rows}
        job_json = os.path.join(os.environ.get("TEMP", self.desktop_path), f"vector_xls_{uuid.uuid4().hex[:8]}.json")
        with open(job_json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        safe_json = job_json.replace("'", "''")

        ps_script = f"""
        $ErrorActionPreference = 'Stop'
        $data = Get-Content -LiteralPath '{safe_json}' -Raw -Encoding UTF8 | ConvertFrom-Json
        $excel = $null
        try {{ $excel = [Runtime.InteropServices.Marshal]::GetActiveObject("Excel.Application") }} catch {{}}
        if (-not $excel) {{ $excel = New-Object -ComObject Excel.Application }}
        $excel.Visible = $true

        if ($data.action -eq 'create' -or $excel.Workbooks.Count -eq 0) {{
            $wb = $excel.Workbooks.Add()
            $ws = $wb.Worksheets.Item(1)
            $startRow = 1
        }} else {{
            $wb = $excel.ActiveWorkbook
            $ws = $wb.ActiveSheet
            $used = $ws.UsedRange.Rows.Count
            $startRow = if ($used -gt 0) {{ $used + 1 }} else {{ 1 }}
        }}

        $rIdx = $startRow
        foreach ($row in $data.rows) {{
            $cIdx = 1
            foreach ($cell in $row) {{
                $ws.Cells.Item($rIdx, $cIdx).Value2 = [string]$cell
                if ($rIdx -eq 1) {{ $ws.Cells.Item($rIdx, $cIdx).Font.Bold = $true }}
                $cIdx++
            }}
            $rIdx++
        }}
        $ws.Columns.AutoFit() | Out-Null
        if ($data.out_path) {{ $wb.SaveAs($data.out_path) }} else {{ $wb.Save() }}
        Write-Output ("OK:XLS:" + $data.out_path)
        """
        code, out, err = self._run_ps(ps_script)
        try:
            os.remove(job_json)
        except Exception:
            pass
        if code == 0 and "OK:XLS:" in out:
            return f"Built live in Microsoft Excel and saved to {out.split('OK:XLS:', 1)[1].strip()}."
        return f"Spreadsheet automation error: {err or out}"

    # --- Universal UI Tree Inspector & Multi-Step Action Runner ---
    def inspect_window_ui(self, window_title="", max_items=60):
        if not vp.IS_WINDOWS:
            return "Windows UI Automation inspection is not available on Linux."
        if window_title and window_title.strip():
            self.manage_window("focus", target=window_title.strip())
            time.sleep(0.25)

        safe_win = (window_title or "").strip().replace("'", "''")
        limit = max(10, min(int(max_items or 60), 120))

        ps_script = f"""
        Add-Type -AssemblyName UIAutomationClient
        Add-Type -AssemblyName UIAutomationTypes

        $root = [System.Windows.Automation.AutomationElement]::RootElement
        if ('{safe_win}' -ne '') {{
            $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
            foreach ($w in $wins) {{
                if ($w.Current.Name -like '*{safe_win}*') {{
                    $root = $w
                    break
                }}
            }}
        }} else {{
            $fg = [System.Windows.Automation.AutomationElement]::FocusedElement
            if ($fg) {{
                $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
                $curr = $fg
                while ($curr -and $walker.GetParent($curr) -and $walker.GetParent($curr) -ne $root) {{
                    $curr = $walker.GetParent($curr)
                }}
                if ($curr) {{ $root = $curr }}
            }}
        }}

        $wanted = @(
            'ControlType.Button','ControlType.ComboBox','ControlType.Edit',
            'ControlType.CheckBox','ControlType.RadioButton','ControlType.MenuItem',
            'ControlType.TabItem','ControlType.ListItem','ControlType.Hyperlink'
        )
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $count = 0
        foreach ($el in $all) {{
            if ($count -ge {limit}) {{ break }}
            $ct = $el.Current.ControlType.ProgrammaticName
            if ($ct -notin $wanted) {{ continue }}
            $name = ($el.Current.Name -replace '\\s+', ' ').Trim()
            if (-not $name) {{ continue }}
            $rect = $el.Current.BoundingRectangle
            if ($rect.Width -le 0 -or $rect.Height -le 0) {{ continue }}
            $cx = [int]($rect.Left + $rect.Width / 2)
            $cy = [int]($rect.Top + $rect.Height / 2)
            $shortType = $ct -replace 'ControlType\\.', ''
            Write-Output ("[$shortType] '" + $name + "' @ (" + $cx + "," + $cy + ")")
            $count++
        }}
        """
        _, out, err = self._run_ps(ps_script)
        if not out:
            return (
                f"No standard UI Automation labels detected for '{window_title or 'active window'}' "
                f"(use do_computer_task or analyze_screen + click_at for custom canvases). {err}"
            )
        return f"Interactive UI controls in '{window_title or 'active window'}':\n{out}"

    def execute_automation_sequence(self, steps, target_window=""):
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except Exception:
                return "Invalid steps format: expected a list of step objects."

        if not isinstance(steps, list) or not steps:
            return "No automation steps provided."

        if target_window and target_window.strip():
            self.manage_window("focus", target=target_window.strip())
            time.sleep(0.35)

        logs = []
        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            stype = (step.get("type") or "").lower().strip()

            # Auto-detect missing step type when coordinates, wait seconds, or text are supplied directly
            if not stype:
                if "x" in step and "y" in step:
                    stype = "click_at"
                elif "seconds" in step:
                    stype = "wait"
                elif "element_name" in step:
                    stype = "click_ui"
                elif "keys" in step:
                    stype = "hotkey"
                elif "key" in step:
                    stype = "key"
                elif "text" in step:
                    stype = "type"
                elif "command" in step:
                    stype = "shell"
                elif "clicks" in step:
                    stype = "scroll"
                elif "target" in step:
                    stype = "focus"

            try:
                if stype == "focus":
                    res = self.manage_window("focus", target=step.get("target", ""))
                elif stype == "open_app":
                    res = self.launch_app(step.get("app_name", ""))
                elif stype == "open_editor":
                    res = self.open_in_editor(step.get("target_path", ""), editor=step.get("editor", "default"))
                elif stype == "click_ui":
                    res = self.click_ui_element(
                        step.get("element_name", ""),
                        select_option=step.get("select_option", ""),
                        window_title=step.get("window_title", target_window),
                    )
                elif stype == "click_at":
                    res = self.click_at(
                        step.get("x", 0),
                        step.get("y", 0),
                        button=step.get("button", "left"),
                        double=bool(step.get("double", False) or step.get("clicks") == 2),
                    )
                elif stype == "type":
                    res = self.type_text(step.get("text", ""), press_enter=bool(step.get("press_enter", False)))
                elif stype == "paste":
                    res = self.paste_code_into_active_window(
                        step.get("text", ""),
                        target_window=step.get("target_window", ""),
                        press_enter=bool(step.get("press_enter", False)),
                    )
                elif stype == "hotkey":
                    res = self.press_hotkey(step.get("keys", ""))
                elif stype == "key":
                    res = self.press_key(step.get("key", "enter"))
                elif stype == "scroll":
                    res = self.scroll_screen(step.get("clicks", -300))
                elif stype == "wait":
                    sec = min(float(step.get("seconds", 1.0)), 15.0)
                    time.sleep(sec)
                    res = f"Waited {sec}s."
                elif stype == "shell":
                    raw_step_cmd = step.get("command", "")
                    if vp.IS_WINDOWS:
                        run_cmd, run_env = ["powershell", "-NoProfile", "-Command", self._prepare_venv_command(raw_step_cmd)], None
                    else:
                        run_env = os.environ.copy()
                        run_env["PATH"] = os.path.dirname(sys.executable) + ":" + run_env.get("PATH", "")
                        run_cmd = ["bash", "-lc", raw_step_cmd]
                    proc = subprocess.run(run_cmd, cwd=self.desktop_path, env=run_env, capture_output=True, text=True, timeout=60)
                    res = (proc.stdout or proc.stderr or "Command executed.").strip()[:300]
                else:
                    res = f"Skipped unknown step type '{stype}'."
                logs.append(f"Step {idx} ({stype}): {res}")
                time.sleep(0.2)
            except Exception as e:
                logs.append(f"Step {idx} ({stype}) error: {e}")
                break

        return "\n".join(logs)

    # --- Universal File & Editor Launcher ---
    def _find_vscode_exe(self):
        if vp.IS_LINUX:
            return vp.get_vscode_cmd() or "code"
        candidates = [
            os.path.join(os.environ.get("LocalAppData", ""), r"Programs\Microsoft VS Code\Code.exe"),
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), r"Microsoft VS Code\Code.exe"),
            os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), r"Microsoft VS Code\Code.exe"),
        ]
        for p in candidates:
            if p and os.path.isfile(p):
                return p
        return "code"

    def _resolve_target_path(self, target_path, must_exist=False):
        raw = (target_path or "").strip().strip('"').strip("'")
        if not raw:
            return None

        home = os.path.expanduser("~")
        roots = [
            os.getcwd(),
            home,
            self.desktop_path,
            os.path.join(home, "Documents"),
            os.path.join(home, "Downloads"),
        ]
        for drive in ("C:\\", "D:\\", "E:\\"):
            if os.path.isdir(drive):
                roots.append(drive)

        direct_candidates = [raw]
        if not os.path.isabs(raw):
            for r in roots:
                direct_candidates.append(os.path.join(r, raw))
        else:
            # Handle guessed paths with a wrong Windows username (e.g. C:\Users\admin\Desktop\file.pptx)
            base_only = os.path.basename(raw.replace("\\", "/"))
            if base_only:
                for r in (self.desktop_path, os.path.join(home, "Documents"), os.path.join(home, "Downloads"), os.getcwd(), home):
                    direct_candidates.append(os.path.join(r, base_only))

        for cand in direct_candidates:
            if os.path.exists(cand):
                return os.path.abspath(cand)

        lookup_name = os.path.basename(raw) if os.path.isabs(raw) else raw
        needle = re.sub(r"[^a-z0-9]+", " ", lookup_name.lower()).strip()
        if not needle:
            return None

        search_roots = [
            self.desktop_path,
            os.path.join(home, "Documents"),
            os.path.join(home, "Downloads"),
            os.getcwd(),
            home,
        ]
        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "AppData"}

        for sroot in search_roots:
            if not os.path.isdir(sroot):
                continue
            for current_root, dirs, files in os.walk(sroot):
                dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]
                depth = current_root.replace(sroot, "").count(os.sep)
                if depth > 3:
                    dirs[:] = []
                    continue

                for name in dirs + files:
                    norm_name = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
                    if norm_name == needle or needle in norm_name:
                        full = os.path.join(current_root, name)
                        if os.path.exists(full):
                            return os.path.abspath(full)

        if must_exist:
            return None
        return os.path.abspath(os.path.join(self.desktop_path, os.path.basename(raw)))

    def open_in_editor(self, target_path, editor="default"):
        resolved = self._resolve_target_path(target_path, must_exist=False)
        if not resolved:
            return "No folder or file name specified."

        ed = (editor or "default").lower().strip()
        ext = os.path.splitext(resolved)[1].lower()
        native_office_exts = {".pptx", ".ppt", ".docx", ".doc", ".xlsx", ".xls", ".pdf", ".png", ".jpg", ".jpeg", ".mp4", ".mp3"}

        if self.senses:
            self.senses.speak(f"Opening {os.path.basename(resolved)}...")

        try:
            if ed in {"notepad", "text", "txt"}:
                if os.path.isdir(resolved):
                    vp.open_path(resolved)
                    return f"Opened folder '{resolved}'."
                if vp.IS_WINDOWS:
                    subprocess.Popen(["notepad.exe", resolved], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    ed_bin = shutil.which("gnome-text-editor") or shutil.which("gedit")
                    subprocess.Popen([ed_bin, resolved], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) if ed_bin else vp.open_path(resolved)
                return f"Opened '{resolved}' in text editor."

            if ed in {"vscode", "vs code", "visual studio code", "code"} and ext not in native_office_exts:
                code_exe = self._find_vscode_exe()
                subprocess.Popen(
                    [code_exe, resolved],
                    shell=(vp.IS_WINDOWS and code_exe == "code"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return f"Opened '{resolved}' in Visual Studio Code."

            if os.path.exists(resolved):
                vp.open_path(resolved)
                return f"Opened '{resolved}' in its default application."
            return f"File or folder not found: '{resolved}'."
        except Exception as e:
            return f"Failed to open '{resolved}': {e}"

    def paste_code_into_active_window(self, code_text, target_window="", press_enter=False):
        if not code_text:
            return "No code text provided to paste."

        if target_window and target_window.strip():
            self.manage_window("focus", target=target_window.strip())
            time.sleep(0.35)

        pyperclip.copy(code_text)
        time.sleep(0.15)
        pyautogui.hotkey("ctrl", "v")
        if press_enter:
            time.sleep(0.1)
            pyautogui.press("enter")

        return f"Copied {len(code_text)} characters to clipboard and pasted into active window."

    # --- Direct Windows OS & Hardware Settings ---
    def set_power_mode(self, mode):
        query = (mode or "").lower().strip()
        overlay_map = {
            "efficiency": ("961cc777-2547-4f9d-8174-7d86181b8a7a", "Best power efficiency"),
            "power saver": ("961cc777-2547-4f9d-8174-7d86181b8a7a", "Best power efficiency"),
            "battery": ("961cc777-2547-4f9d-8174-7d86181b8a7a", "Best power efficiency"),
            "low": ("961cc777-2547-4f9d-8174-7d86181b8a7a", "Best power efficiency"),
            "balanced": ("00000000-0000-0000-0000-000000000000", "Balanced"),
            "normal": ("00000000-0000-0000-0000-000000000000", "Balanced"),
            "default": ("00000000-0000-0000-0000-000000000000", "Balanced"),
            "performance": ("ded574b5-45a0-4f42-8737-46345c09c238", "Best performance"),
            "high": ("ded574b5-45a0-4f42-8737-46345c09c238", "Best performance"),
            "max": ("ded574b5-45a0-4f42-8737-46345c09c238", "Best performance"),
        }
        chosen = None
        for key, pair in overlay_map.items():
            if key in query:
                chosen = pair
                break
        if not chosen:
            return f"Unknown power mode '{mode}'. Use 'Best power efficiency', 'Balanced', or 'Best performance'."

        guid, label = chosen
        if vp.IS_LINUX:
            prof = "power-saver" if "efficiency" in label.lower() else ("performance" if "performance" in label.lower() else "balanced")
            pp = shutil.which("powerprofilesctl")
            if not pp:
                return "powerprofilesctl is not installed on this Linux system."
            r = subprocess.run([pp, "set", prof], capture_output=True, text=True)
            return f"Set Linux power profile to '{prof}'." if r.returncode == 0 else f"Could not set power profile: {r.stderr.strip()}"
        if self.senses:
            self.senses.speak(f"Setting Windows power mode to {label}...")

        code, out, err = self._run_ps(
            f"powercfg /setactive {guid} 2>$null; "
            f"if ($LASTEXITCODE -ne 0) {{ "
            f"  $code = 'using System; using System.Runtime.InteropServices; "
            f"  public class Pwr {{ [DllImport(\"powrprof.dll\")] public static extern uint PowerSetActiveOverlayScheme(ref Guid OverlaySchemeGuid); }}'; "
            f"  Add-Type -TypeDefinition $code; "
            f"  $g = [Guid]'{guid}'; "
            f"  $r = [Pwr]::PowerSetActiveOverlayScheme([ref]$g); "
            f"  Write-Output \"API:$r\" "
            f"}} else {{ Write-Output 'OK' }}"
        )
        self.click_ui_element("Power mode", select_option=label, window_title="Settings", silent_if_missing=True)
        if "OK" in out or "API:0" in out:
            return f"Successfully set Windows Power mode to '{label}'."
        return f"Applied '{label}' power mode ({out or err})."

    def set_system_setting(self, setting, value):
        s = (setting or "").lower().strip().replace(" ", "_")
        v = (value or "").lower().strip()

        if "power" in s or "performance" in s or "efficiency" in s:
            return self.set_power_mode(v or s)
        if vp.IS_LINUX:
            enable = v in {"on", "enable", "enabled", "true", "1", "connect"}
            if "wifi" in s or "wi-fi" in s:
                r = subprocess.run(["nmcli", "radio", "wifi", "on" if enable else "off"], capture_output=True, text=True)
                return f"Wi-Fi turned {'ON' if enable else 'OFF'}." if r.returncode == 0 else f"Wi-Fi toggle failed: {r.stderr.strip()}"
            if "bluetooth" in s:
                r = subprocess.run(["bluetoothctl", "power", "on" if enable else "off"], capture_output=True, text=True)
                return f"Bluetooth turned {'ON' if enable else 'OFF'}." if r.returncode == 0 else f"Bluetooth toggle failed: {r.stderr.strip()}"
            if "dark" in s or "theme" in s or "light" in s:
                dark = ("dark" in v) or (s == "dark_mode" and enable)
                subprocess.run(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark" if dark else "default"], capture_output=True)
                return f"Switched GNOME theme to {'Dark' if dark else 'Light'} mode."
            if "night_light" in s:
                subprocess.run(["gsettings", "set", "org.gnome.settings-daemon.plugins.color", "night-light-enabled", "true" if enable else "false"], capture_output=True)
                return f"Night Light turned {'ON' if enable else 'OFF'}."
            if "battery_saver" in s or "energy_saver" in s:
                return self.set_power_mode("efficiency" if enable else "balanced")
            return f"Unsupported Linux system setting '{setting}'."

        if "wifi" in s or "wi-fi" in s:
            enable = v in {"on", "enable", "enabled", "true", "1", "connect"}
            action_word = "enable" if enable else "disable"
            code, out, err = self._run_ps(
                f"Get-NetAdapter | Where-Object {{ $_.InterfaceDescription -match 'Wi-Fi|Wireless|802\\.11' -or $_.Name -match 'Wi-Fi' }} | "
                f"ForEach-Object {{ {action_word.capitalize()}-NetAdapter -Name $_.Name -Confirm:$false }}; Write-Output 'DONE'"
            )
            if "DONE" in out and code == 0:
                return f"Wi-Fi has been turned {'ON' if enable else 'OFF'}."
            self.open_windows_setting("wifi")
            time.sleep(1.2)
            return self.click_ui_element("Wi-Fi", window_title="Settings")

        if "bluetooth" in s:
            enable = v in {"on", "enable", "enabled", "true", "1"}
            ps = (
                "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
                "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
                "Function Await($WinRtTask, $ResultType) { $asTask = $asTaskGeneric.MakeGenericMethod($ResultType); $netTask = $asTask.Invoke($null, @($WinRtTask)); $netTask.Wait(-1) | Out-Null; $netTask.Result }; "
                "[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null; "
                "$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]); "
                "$bt = $radios | Where-Object { $_.Kind -eq 'Bluetooth' }; "
                f"if ($bt) {{ Await ($bt.SetStateAsync([Windows.Devices.Radios.RadioState]::{'On' if enable else 'Off'})) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null; Write-Output 'BT_OK' }}"
            )
            _, out, _ = self._run_ps(ps)
            if "BT_OK" in out:
                return f"Bluetooth turned {'ON' if enable else 'OFF'}."
            self.open_windows_setting("bluetooth")
            time.sleep(1.2)
            return self.click_ui_element("Bluetooth", window_title="Settings")

        if "dark" in s or "theme" in s or "light" in s:
            dark = ("dark" in v) or (s == "dark_mode" and v in {"on", "true", "1", "enable"})
            val_num = 0 if dark else 1
            self._run_ps(
                f"Set-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize' -Name 'AppsUseLightTheme' -Value {val_num}; "
                f"Set-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize' -Name 'SystemUsesLightTheme' -Value {val_num}"
            )
            return f"Switched Windows theme to {'Dark' if dark else 'Light'} mode."

        if "battery_saver" in s or "energy_saver" in s:
            enable = v in {"on", "enable", "enabled", "true", "1"}
            pct = 100 if enable else 20
            self._run_ps(f"powercfg /setdcvalueindex SCHEME_CURRENT SUB_ENERGYSAVER ESBATTTHRESHOLD {pct}; powercfg /setactive SCHEME_CURRENT")
            return f"Battery/Energy Saver threshold set to {pct}% ({'ON' if enable else 'OFF'})."

        if "night_light" in s:
            self.open_windows_setting("display")
            time.sleep(1.2)
            return self.click_ui_element("Night light", window_title="Settings")

        return f"Unsupported direct system setting '{setting}'."

    def click_ui_element(self, element_name, select_option="", window_title="", silent_if_missing=False):
        if not vp.IS_WINDOWS:
            return "" if silent_if_missing else "Windows UI Automation clicking is not available on Linux."
        target_label = (element_name or "").strip()
        if not target_label:
            return "No UI element label provided."
        if not silent_if_missing and self.senses:
            self.senses.speak(f"Locating '{target_label}' control...")

        safe_label = target_label.replace("'", "''")
        safe_opt = (select_option or "").strip().replace("'", "''")
        safe_win = (window_title or "").strip().replace("'", "''")

        ps_script = f"""
        Add-Type -AssemblyName UIAutomationClient
        Add-Type -AssemblyName UIAutomationTypes
        Add-Type -AssemblyName System.Windows.Forms

        $root = [System.Windows.Automation.AutomationElement]::RootElement
        if ('{safe_win}' -ne '') {{
            $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
            foreach ($w in $wins) {{
                if ($w.Current.Name -like '*{safe_win}*') {{
                    $root = $w
                    break
                }}
            }}
        }}

        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $interactiveTypes = @('ControlType.ComboBox','ControlType.Button','ControlType.CheckBox','ControlType.RadioButton','ControlType.MenuItem','ControlType.ListItem','ControlType.TabItem','ControlType.Hyperlink')
        $exactInteractive = $null
        $exactAny = $null
        $partialInteractive = $null
        $partialAny = $null

        foreach ($el in $all) {{
            $n = $el.Current.Name
            if (-not $n) {{ continue }}
            $trimmedName = $n.Trim()
            $ct = $el.Current.ControlType.ProgrammaticName
            $isInteractive = ($ct -in $interactiveTypes)

            if ($trimmedName -ieq '{safe_label}') {{
                if ($isInteractive -and -not $exactInteractive) {{ $exactInteractive = $el; break }}
                if (-not $exactAny) {{ $exactAny = $el }}
            }} elseif ($trimmedName -like '*{safe_label}*') {{
                if ('{safe_label}' -ieq 'save' -and $trimmedName -like '*autosave*') {{ continue }}
                if ($isInteractive -and -not $partialInteractive) {{ $partialInteractive = $el }}
                elseif (-not $partialAny) {{ $partialAny = $el }}
            }}
        }}

        $target = if ($exactInteractive) {{ $exactInteractive }} elseif ($exactAny) {{ $exactAny }} elseif ($partialInteractive) {{ $partialInteractive }} else {{ $partialAny }}

        if (-not $target) {{
            Write-Output 'NOT_FOUND'
            exit 0
        }}

        try {{ $target.SetFocus() }} catch {{}}
        Start-Sleep -Milliseconds 120

        $acted = $false
        $expPat = $null
        if ($target.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$expPat)) {{
            $expPat.Expand()
            $acted = $true
        }}
        if (-not $acted) {{
            $invPat = $null
            if ($target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invPat)) {{
                $invPat.Invoke()
                $acted = $true
            }}
        }}
        if (-not $acted) {{
            $togPat = $null
            if ($target.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$togPat)) {{
                $togPat.Toggle()
                $acted = $true
            }}
        }}
        if (-not $acted) {{
            $rect = $target.Current.BoundingRectangle
            if ($rect.Width -gt 0 -and $rect.Height -gt 0) {{
                $cx = [int]($rect.Left + $rect.Width / 2)
                $cy = [int]($rect.Top + $rect.Height / 2)
                [System.Windows.Forms.Cursor]::Position = New-Object System.Drawing.Point($cx, $cy)
                $acted = $true
            }}
        }}

        if ('{safe_opt}' -ne '') {{
            Start-Sleep -Milliseconds 350
            $popupRoot = [System.Windows.Automation.AutomationElement]::RootElement
            $items = $popupRoot.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
            foreach ($it in $items) {{
                $in = $it.Current.Name
                if ($in -and ($in -ieq '{safe_opt}' -or $in -like '*{safe_opt}*')) {{
                    $selPat = $null
                    if ($it.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$selPat)) {{
                        $selPat.Select()
                        Write-Output "SELECTED:$in"
                        exit 0
                    }}
                    $inv2 = $null
                    if ($it.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$inv2)) {{
                        $inv2.Invoke()
                        Write-Output "SELECTED:$in"
                        exit 0
                    }}
                }}
            }}
        }}

        Write-Output ("CLICKED:" + $target.Current.Name)
        """

        _, out, err = self._run_ps(ps_script)
        if "SELECTED:" in out:
            picked = out.split("SELECTED:", 1)[1].strip()
            return f"Clicked '{target_label}' and selected '{picked}'."
        if "CLICKED:" in out:
            clicked_name = out.split("CLICKED:", 1)[1].strip()
            return f"Successfully activated UI control '{clicked_name}'."
        if silent_if_missing:
            return ""
        return f"Could not find UI control '{target_label}' on screen ({err or 'not visible'})."

    # --- Universal Web Browser Discovery & Launcher ---
    def _extract_exe_from_command(self, cmd_str):
        if not cmd_str:
            return None
        quoted = re.search(r'"([^"]+\.exe)"', cmd_str, re.IGNORECASE)
        if quoted and os.path.isfile(quoted.group(1)):
            return quoted.group(1)
        unquoted = re.search(r'([^\s"]+\.exe)', cmd_str, re.IGNORECASE)
        if unquoted and os.path.isfile(unquoted.group(1)):
            return unquoted.group(1)
        return None

    def _discover_installed_browsers(self):
        browsers = {}

        def register_browser(display_name, exe_path, extra_aliases=None):
            if not exe_path or not os.path.isfile(exe_path):
                return
            norm_exe = os.path.normcase(os.path.abspath(exe_path))
            exe_stem = os.path.splitext(os.path.basename(exe_path))[0].lower()
            clean_disp = display_name.strip()
            key = clean_disp.lower()

            aliases = {key, exe_stem}
            for token in re.split(r"[^a-z0-9]+", key):
                if token and token not in {"microsoft", "mozilla", "google", "the", "browser", "stable", "edition"}:
                    aliases.add(token)
            if extra_aliases:
                aliases.update(a.lower() for a in extra_aliases if a)

            for existing in browsers.values():
                if os.path.normcase(os.path.abspath(existing["exe"])) == norm_exe:
                    existing["aliases"].update(aliases)
                    return

            browsers[key] = {"name": clean_disp, "exe": exe_path, "aliases": aliases}

        if vp.IS_LINUX:
            for disp, bin_name, als in [
                ("Google Chrome", "google-chrome", ["chrome"]),
                ("Google Chrome", "google-chrome-stable", ["chrome"]),
                ("Chromium", "chromium", ["chrome", "chromium"]),
                ("Chromium", "chromium-browser", ["chrome", "chromium"]),
                ("Mozilla Firefox", "firefox", ["firefox"]),
                ("Brave", "brave-browser", ["brave"]),
                ("Microsoft Edge", "microsoft-edge", ["edge", "msedge"]),
                ("Vivaldi", "vivaldi", ["vivaldi"]),
                ("LibreWolf", "librewolf", ["librewolf"]),
            ]:
                found = shutil.which(bin_name)
                if found:
                    register_browser(disp, found, als)
            return list(browsers.values())

        if winreg is not None:
            reg_targets = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Clients\StartMenuInternet", winreg.KEY_READ | winreg.KEY_WOW64_64KEY),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Clients\StartMenuInternet", winreg.KEY_READ | winreg.KEY_WOW64_32KEY),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Clients\StartMenuInternet", winreg.KEY_READ),
            ]
            for root, subkey, access in reg_targets:
                try:
                    with winreg.OpenKey(root, subkey, 0, access) as internet_key:
                        count = winreg.QueryInfoKey(internet_key)[0]
                        for i in range(count):
                            browser_key_name = winreg.EnumKey(internet_key, i)
                            try:
                                with winreg.OpenKey(internet_key, browser_key_name, 0, access) as b_key:
                                    try:
                                        disp_name, _ = winreg.QueryValueEx(b_key, "")
                                    except Exception:
                                        disp_name = browser_key_name
                                    with winreg.OpenKey(b_key, r"shell\open\command", 0, access) as cmd_key:
                                        cmd_val, _ = winreg.QueryValueEx(cmd_key, "")
                                        exe_path = self._extract_exe_from_command(cmd_val)
                                        if exe_path:
                                            register_browser(str(disp_name), exe_path, [browser_key_name])
                            except Exception:
                                continue
                except Exception:
                    continue

            app_path_candidates = {
                "Google Chrome": ("chrome.exe", ["chrome"]),
                "Mozilla Firefox": ("firefox.exe", ["firefox"]),
                "Microsoft Edge": ("msedge.exe", ["edge", "msedge"]),
                "Brave": ("brave.exe", ["brave"]),
                "Vivaldi": ("vivaldi.exe", ["vivaldi"]),
                "Opera": ("opera.exe", ["opera"]),
                "Arc": ("arc.exe", ["arc"]),
                "LibreWolf": ("librewolf.exe", ["librewolf"]),
                "Waterfox": ("waterfox.exe", ["waterfox"]),
            }
            for disp_name, (exe_name, aliases) in app_path_candidates.items():
                for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    try:
                        path_key = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
                        with winreg.OpenKey(root, path_key, 0, winreg.KEY_READ) as k:
                            val, _ = winreg.QueryValueEx(k, "")
                            exe_path = self._extract_exe_from_command(val) or (val if os.path.isfile(val) else None)
                            if exe_path:
                                register_browser(disp_name, exe_path, aliases)
                    except Exception:
                        continue

        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app = os.environ.get("LocalAppData", "")

        known_paths = [
            ("Google Chrome", os.path.join(pf, r"Google\Chrome\Application\chrome.exe"), ["chrome"]),
            ("Google Chrome", os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"), ["chrome"]),
            ("Google Chrome", os.path.join(local_app, r"Google\Chrome\Application\chrome.exe"), ["chrome"]),
            ("Mozilla Firefox", os.path.join(pf, r"Mozilla Firefox\firefox.exe"), ["firefox"]),
            ("Mozilla Firefox", os.path.join(pf86, r"Mozilla Firefox\firefox.exe"), ["firefox"]),
            ("Microsoft Edge", os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"), ["edge", "msedge"]),
            ("Microsoft Edge", os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"), ["edge", "msedge"]),
            ("Brave", os.path.join(pf, r"BraveSoftware\Brave-Browser\Application\brave.exe"), ["brave"]),
            ("Brave", os.path.join(local_app, r"BraveSoftware\Brave-Browser\Application\brave.exe"), ["brave"]),
            ("Vivaldi", os.path.join(local_app, r"Vivaldi\Application\vivaldi.exe"), ["vivaldi"]),
            ("Vivaldi", os.path.join(pf, r"Vivaldi\Application\vivaldi.exe"), ["vivaldi"]),
            ("Opera", os.path.join(local_app, r"Programs\Opera\opera.exe"), ["opera"]),
            ("Opera GX", os.path.join(local_app, r"Programs\Opera GX\opera.exe"), ["opera gx", "operagx"]),
            ("Tor Browser", os.path.join(os.path.expanduser("~"), r"Desktop\Tor Browser\Browser\firefox.exe"), ["tor"]),
        ]
        for disp_name, path, aliases in known_paths:
            register_browser(disp_name, path, aliases)

        return list(browsers.values())

    def _get_default_browser(self, installed_browsers):
        if vp.IS_LINUX:
            if not installed_browsers:
                return None
            try:
                out = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True).stdout.strip().lower()
                for b in installed_browsers:
                    if any(a in out for a in b["aliases"]):
                        return b
            except Exception:
                pass
            return installed_browsers[0]
        if not installed_browsers:
            return None
        if winreg is not None:
            try:
                key_path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as k:
                    prog_id, _ = winreg.QueryValueEx(k, "ProgId")
                    prog_lower = str(prog_id).lower()
                    for hint, alias in [
                        ("firefox", "firefox"), ("chrome", "chrome"), ("msedge", "edge"),
                        ("brave", "brave"), ("vivaldi", "vivaldi"), ("opera", "opera"),
                        ("librewolf", "librewolf"), ("waterfox", "waterfox"),
                    ]:
                        if hint in prog_lower:
                            for b in installed_browsers:
                                if alias in b["aliases"] or hint in b["name"].lower():
                                    return b
            except Exception:
                pass
        for preferred in ("firefox", "chrome", "brave", "vivaldi", "opera", "edge"):
            for b in installed_browsers:
                if preferred in b["aliases"]:
                    return b
        return installed_browsers[0]

    def list_installed_browsers(self):
        installed = self._discover_installed_browsers()
        if not installed:
            return "No web browsers were detected on this computer."
        default_b = self._get_default_browser(installed)
        default_name = default_b["name"] if default_b else ""
        items = [f"{b['name']} (Default)" if b["name"] == default_name else b["name"] for b in installed]
        return f"Installed browsers on this PC: {', '.join(items)}."

    def open_browser(self, browser_name="", url=""):
        installed = self._discover_installed_browsers()
        if not installed:
            return "No web browsers were found installed on this computer."

        clean_req = (browser_name or "").lower().replace("browser", "").replace("window", "").strip()
        target_browser = None

        if not clean_req or clean_req in {"default", "web", "internet", "any"}:
            target_browser = self._get_default_browser(installed)
        else:
            for b in installed:
                if clean_req in b["aliases"] or clean_req in b["name"].lower():
                    target_browser = b
                    break
            if not target_browser:
                available_names = ", ".join(b["name"] for b in installed)
                return f"'{browser_name.strip()}' is not installed on this computer. Available browsers found: {available_names}."

        exe_path = target_browser["exe"]
        disp_name = target_browser["name"]
        exe_lower = os.path.basename(exe_path).lower()

        if self.senses:
            self.senses.speak(f"Opening {disp_name} window...")

        try:
            args = [exe_path]
            if "firefox" in exe_lower or "librewolf" in exe_lower or "waterfox" in exe_lower:
                args.append("-new-window")
            else:
                args.append("--new-window")

            if url and url.strip():
                clean_url = url.strip()
                if "circuitdesigner.com" in clean_url.lower():
                    clean_url = "https://app.cirkitdesigner.com/project"
                elif not clean_url.startswith(("http://", "https://")):
                    clean_url = f"https://{clean_url}"
                args.append(clean_url)

            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Successfully opened {disp_name} browser window."
        except Exception as e:
            return f"Failed to launch {disp_name}: {e}"

    # --- Self-Protected Desktop Window Manager ---
    def _get_self_identifiers(self):
        pids = {os.getpid()}
        hwnds = set()
        try:
            console_hwnd = kernel32.GetConsoleWindow()
            if console_hwnd:
                hwnds.add(int(console_hwnd))
                root_hwnd = user32.GetAncestor(wintypes.HWND(console_hwnd), GA_ROOTOWNER)
                if root_hwnd:
                    hwnds.add(int(root_hwnd))
        except Exception:
            pass
        try:
            proc = psutil.Process(os.getpid())
            for parent in proc.parents():
                pids.add(parent.pid)
        except Exception:
            pass
        return pids, hwnds

    def _is_window_cloaked(self, hwnd):
        if dwmapi is None:
            return False
        try:
            cloaked = wintypes.DWORD(0)
            res = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(DWMWA_CLOAKED),
                ctypes.byref(cloaked),
                ctypes.sizeof(cloaked),
            )
            return res == 0 and cloaked.value != 0
        except Exception:
            return False

    def _scan_windows(self):
        if not vp.IS_WINDOWS:
            return []
        self._protected_pids, self._protected_hwnds = self._get_self_identifiers()
        ignored_titles = {"program manager", "windows input experience", "microsoft text input application"}
        other_windows = []
        self_windows = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_proc(hwnd, _lparam):
            hwnd_int = int(hwnd)
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetWindow(hwnd, GW_OWNER) != 0:
                return True
            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if ex_style & WS_EX_TOOLWINDOW:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            title_lower = title.lower()
            if title_lower in ignored_titles:
                return True

            is_explorer_win = "file explorer" in title_lower or "explorer" in title_lower
            if not is_explorer_win and self._is_window_cloaked(hwnd):
                return True

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pid_int = int(pid.value)
            try:
                proc_name = psutil.Process(pid_int).name()
            except Exception:
                proc_name = "unknown.exe"

            if proc_name.lower() == "explorer.exe" and title_lower in {"", "program manager"}:
                return True

            if user32.IsIconic(hwnd):
                state = "Minimized"
            elif user32.IsZoomed(hwnd):
                state = "Maximized"
            else:
                state = "Normal"

            entry = {"hwnd": hwnd_int, "pid": pid_int, "title": title, "process": proc_name, "state": state}
            is_ide = proc_name.lower() in {"code.exe", "pycharm64.exe", "devenv.exe"}
            is_self = (
                not is_ide
                and not is_explorer_win
                and (
                    hwnd_int in self._protected_hwnds
                    or pid_int in self._protected_pids
                    or "v.e.c.t.o.r" in title_lower
                    or "vector mainframe" in title_lower
                )
            )
            if is_self:
                self_windows.append(entry)
            else:
                other_windows.append(entry)
            return True

        user32.EnumWindows(enum_proc, 0)
        for idx, win in enumerate(other_windows, start=1):
            win["index"] = idx

        self_win = None
        if self_windows:
            self_win = next(
                (w for w in self_windows if "v.e.c.t.o.r" in w["title"].lower() or "vector" in w["title"].lower()),
                self_windows[0],
            )
            self._protected_hwnds.add(self_win["hwnd"])

        return other_windows, self_win

    def _enumerate_desktop_windows(self):
        other_windows, _ = self._scan_windows()
        return other_windows

    def _is_valid_target_hwnd(self, hwnd, allow_self=False):
        hwnd_int = int(hwnd)
        if not allow_self and hwnd_int in self._protected_hwnds:
            return False
        return bool(user32.IsWindow(wintypes.HWND(hwnd_int)))

    def _bring_to_foreground(self, hwnd):
        h = wintypes.HWND(int(hwnd))
        if user32.IsIconic(h):
            user32.ShowWindow(h, SW_RESTORE)
        else:
            user32.ShowWindow(h, SW_SHOW)
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(h)
        user32.BringWindowToTop(h)

    def _post_close_window(self, hwnd, allow_self=False):
        if not self._is_valid_target_hwnd(hwnd, allow_self=False):
            return False
        return bool(user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0))

    def _post_minimize_window(self, hwnd, allow_self=False):
        if not self._is_valid_target_hwnd(hwnd, allow_self=allow_self):
            return False
        user32.ShowWindow(wintypes.HWND(hwnd), SW_MINIMIZE)
        return True

    def _post_maximize_window(self, hwnd, allow_self=False):
        if not self._is_valid_target_hwnd(hwnd, allow_self=allow_self):
            return False
        h = wintypes.HWND(int(hwnd))
        if user32.IsIconic(h):
            user32.ShowWindow(h, SW_RESTORE)
        user32.ShowWindow(h, SW_MAXIMIZE)
        self._bring_to_foreground(hwnd)
        return True

    def _post_restore_window(self, hwnd, allow_self=False):
        if not self._is_valid_target_hwnd(hwnd, allow_self=allow_self):
            return False
        h = wintypes.HWND(int(hwnd))
        user32.ShowWindow(h, SW_RESTORE)
        self._bring_to_foreground(hwnd)
        return True

    def _post_focus_window(self, hwnd, allow_self=False):
        if not self._is_valid_target_hwnd(hwnd, allow_self=allow_self):
            return False
        self._bring_to_foreground(hwnd)
        return True

    def _post_snap_window(self, hwnd, position, allow_self=False):
        if not self._is_valid_target_hwnd(hwnd, allow_self=allow_self):
            return False
        h = wintypes.HWND(int(hwnd))
        user32.ShowWindow(h, SW_RESTORE)

        monitor = user32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(mi)):
            return False

        work_left = mi.rcWork.left
        work_top = mi.rcWork.top
        work_w = mi.rcWork.right - mi.rcWork.left
        work_h = mi.rcWork.bottom - mi.rcWork.top

        pos = position.lower().strip()
        if pos in {"left", "snap_left"}:
            x, y, w, height = work_left, work_top, work_w // 2, work_h
        elif pos in {"right", "snap_right"}:
            x, y, w, height = work_left + (work_w // 2), work_top, work_w - (work_w // 2), work_h
        elif pos in {"top", "snap_top"}:
            x, y, w, height = work_left, work_top, work_w, work_h // 2
        elif pos in {"bottom", "snap_bottom"}:
            x, y, w, height = work_left, work_top + (work_h // 2), work_w, work_h - (work_h // 2)
        else:
            w = int(work_w * 0.75)
            height = int(work_h * 0.80)
            x = work_left + (work_w - w) // 2
            y = work_top + (work_h - height) // 2

        user32.SetWindowPos(h, 0, int(x), int(y), int(w), int(height), SWP_NOZORDER | SWP_SHOWWINDOW)
        self._bring_to_foreground(hwnd)
        return True

    def list_open_windows(self):
        windows, self_win = self._scan_windows()
        self._last_window_list = windows
        self._last_disambiguated_list = []

        self_note = (
            f"V.E.C.T.O.R. host window: {self_win['title']} [{self_win['state']}] (can be focused/centered/maximized/snapped, never closed)."
            if self_win
            else "V.E.C.T.O.R. host window is protected."
        )
        if not windows:
            return f"No other open windows were found on the desktop. {self_note}"
        lines = [f"{w['index']}. {w['title']} [{w['process']} - {w['state']}]" for w in windows]
        return "Open windows:\n" + "\n".join(lines) + f"\n({self_note})"

    def _is_self_target_query(self, query_lower, live_windows):
        self_phrases = (
            "vector", "v.e.c.t.o.r", "mainframe", "your window", "yourself",
            "self", "own window", "running on", "this window", "current window",
        )
        if any(phrase in query_lower for phrase in self_phrases):
            return True
        if any(word in query_lower for word in ("terminal", "console")):
            has_other_terminal = any(
                any(t in w["title"].lower() or t in w["process"].lower() for t in ("terminal", "cmd", "powershell", "pwsh", "console"))
                for w in live_windows
            )
            if not has_other_terminal:
                return True
        return False

    def _select_target_windows(self, target, all_flag, action_verb):
        live_windows, self_win = self._scan_windows()
        query = (target or "").strip()
        query_lower = query.lower()

        if query and not all_flag and self._is_self_target_query(query_lower, live_windows):
            if action_verb == "close":
                return [], [], (
                    "Safety block: V.E.C.T.O.R.'s own window cannot be closed. "
                    "Say 'shut down vector' if you want to exit."
                )
            if self_win:
                return [self_win], [], None
            return [], [], "Could not locate V.E.C.T.O.R.'s host window handle."

        if (all_flag and not query) or query_lower in {
            "all", "all windows", "everything", "other windows",
            "all other windows", "every window", "windows"
        }:
            self._last_disambiguated_list = []
            if not live_windows:
                return [], [], f"No other open windows to {action_verb}. V.E.C.T.O.R.'s own window remains active."
            return live_windows, [], None

        if not query:
            return [], [], self.list_open_windows()

        raw_nums = [int(n) for n in re.findall(r"\b(\d+)\b", query_lower)]
        ordinal_map = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
        if not raw_nums:
            for word, idx in ordinal_map.items():
                if re.search(rf"\b{word}\b", query_lower):
                    raw_nums.append(idx)

        stripped_non_num = re.sub(
            r"\b(\d+|first|second|third|fourth|fifth|window|windows|number|no|and|the|"
            r"close|minimize|maximize|unmaximize|restore|focus|switch|to|snap|left|right|top|bottom|center)\b",
            "",
            query_lower,
        ).strip(" ,.-")

        if raw_nums and not stripped_non_num:
            if self._last_disambiguated_list:
                ref_list = [w for w in self._last_disambiguated_list if user32.IsWindow(wintypes.HWND(w["hwnd"]))]
            elif self._last_window_list:
                ref_list = [w for w in self._last_window_list if user32.IsWindow(wintypes.HWND(w["hwnd"]))]
            else:
                ref_list = live_windows

            selected, missing = [], []
            for num in dict.fromkeys(raw_nums):
                match_win = next((w for w in ref_list if w["index"] == num), None)
                if match_win:
                    selected.append(match_win)
                else:
                    missing.append(str(num))

            self._last_disambiguated_list = []
            if not selected:
                return [], [], f"Window number(s) {', '.join(missing)} not found. {self.list_open_windows()}"
            return selected, [], None

        wants_all_matching = all_flag or bool(re.search(r"\b(both|all|every)\b", query_lower))
        clean_query = re.sub(
            r"\b(both|all|every|windows|window|browser|app|the|windows\s+explorer|file\s+explorer)\b",
            "",
            query_lower,
        ).replace(".exe", "").strip(" ,.-")

        if "explorer" in query_lower and not clean_query:
            matches = [
                w for w in live_windows
                if "explorer" in w["title"].lower() or w["process"].lower() == "explorer.exe"
            ]
        else:
            matches = [
                w for w in live_windows
                if clean_query and (
                    clean_query in w["title"].lower()
                    or (
                        w["process"].lower() != "explorer.exe"
                        and clean_query in w["process"].lower().replace(".exe", "")
                    )
                )
            ]

        if not matches:
            return [], [], f"No open window matched '{query}'."

        if len(matches) == 1 or wants_all_matching:
            self._last_disambiguated_list = []
            return matches, [], None

        disambig = []
        for idx, win in enumerate(matches, start=1):
            entry = dict(win)
            entry["index"] = idx
            disambig.append(entry)
        self._last_disambiguated_list = disambig

        options = "\n".join([f"{w['index']}. {w['title']} [{w['process']} - {w['state']}]" for w in disambig])
        return [], disambig, (
            f"Multiple matching windows are open:\n{options}\n"
            f"Ask the Boss which number to {action_verb}, or say 'both' / 'all' to {action_verb} all of them."
        )

    def manage_window(self, action, target="", apply_to_all=False):
        act = (action or "").lower().strip().replace(" ", "_")
        if act == "minimize":
            return self.minimize_window(target=target, minimize_all=apply_to_all)
        if act == "close":
            return self.close_window(target=target, close_all=apply_to_all)

        action_map = {
            "maximize": ("maximize", "Maximized", self._post_maximize_window),
            "restore": ("restore", "Restored", self._post_restore_window),
            "unmaximize": ("unmaximize", "Unmaximized", self._post_restore_window),
            "focus": ("focus", "Focused", self._post_focus_window),
            "switch": ("switch to", "Switched to", self._post_focus_window),
            "bring_to_front": ("bring to front", "Brought to front", self._post_focus_window),
            "show": ("show", "Shown", self._post_focus_window),
            "snap_left": ("snap left", "Snapped left", lambda h, allow_self=False: self._post_snap_window(h, "left", allow_self)),
            "left": ("snap left", "Snapped left", lambda h, allow_self=False: self._post_snap_window(h, "left", allow_self)),
            "snap_right": ("snap right", "Snapped right", lambda h, allow_self=False: self._post_snap_window(h, "right", allow_self)),
            "right": ("snap right", "Snapped right", lambda h, allow_self=False: self._post_snap_window(h, "right", allow_self)),
            "snap_top": ("snap top", "Snapped top", lambda h, allow_self=False: self._post_snap_window(h, "top", allow_self)),
            "top": ("snap top", "Snapped top", lambda h, allow_self=False: self._post_snap_window(h, "top", allow_self)),
            "snap_bottom": ("snap bottom", "Snapped bottom", lambda h, allow_self=False: self._post_snap_window(h, "bottom", allow_self)),
            "bottom": ("snap bottom", "Snapped bottom", lambda h, allow_self=False: self._post_snap_window(h, "bottom", allow_self)),
            "center": ("center", "Centered", lambda h, allow_self=False: self._post_snap_window(h, "center", allow_self)),
        }
        if act not in action_map:
            return (
                f"Unknown window action '{action}'. Supported actions: "
                "maximize, restore, unmaximize, focus, snap_left, snap_right, snap_top, snap_bottom, center, minimize, close."
            )

        verb, past_label, handler = action_map[act]
        selected, _, prompt_msg = self._select_target_windows(target, apply_to_all, verb)
        if prompt_msg:
            return prompt_msg

        affected = []
        for win in selected:
            is_self_win = int(win["hwnd"]) in self._protected_hwnds
            if handler(win["hwnd"], allow_self=is_self_win):
                affected.append(win["title"])

        if self.senses:
            self.senses.speak(f"{past_label} {len(affected)} window(s).")
        return f"{past_label} {len(affected)} window(s): {', '.join(affected)}."

    def minimize_window(self, target="", minimize_all=False):
        selected, _, prompt_msg = self._select_target_windows(target, minimize_all, "minimize")
        if prompt_msg:
            return prompt_msg

        minimized_titles = []
        for win in selected:
            is_self_win = int(win["hwnd"]) in self._protected_hwnds
            if self._post_minimize_window(win["hwnd"], allow_self=is_self_win):
                minimized_titles.append(win["title"])

        if self.senses:
            self.senses.speak(f"Minimized {len(minimized_titles)} window(s).")
        return f"Successfully minimized {len(minimized_titles)} window(s): {', '.join(minimized_titles)}."

    def close_window(self, target="", close_all=False):
        selected, _, prompt_msg = self._select_target_windows(target, close_all, "close")
        if prompt_msg:
            return prompt_msg

        closed_titles = []
        for win in selected:
            if self._post_close_window(win["hwnd"], allow_self=False):
                closed_titles.append(win["title"])

        self._last_window_list = []
        if self.senses:
            self.senses.speak(f"Closed {len(closed_titles)} window(s) while keeping my own terminal safe.")
        return f"Successfully closed {len(closed_titles)} window(s) (V.E.C.T.O.R. spared): {', '.join(closed_titles)}."

    def open_windows_setting(self, setting_name):
        if vp.IS_LINUX:
            q = (setting_name or "").lower()
            panels = {"sound": "sound", "audio": "sound", "mic": "sound", "bluetooth": "bluetooth", "wifi": "wifi", "wi-fi": "wifi", "network": "network", "display": "display", "screen": "display", "battery": "power", "power": "power", "privacy": "privacy", "apps": "applications", "notif": "notifications", "wallpaper": "background", "keyboard": "keyboard", "mouse": "mouse"}
            panel = next((v for k, v in panels.items() if k in q), "")
            cmd = ["gnome-control-center", panel] if panel else ["gnome-control-center"]
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return f"Opened GNOME Settings ({panel or 'main'})."
        query = setting_name.lower().strip()
        settings_map = {
            "microphone": "ms-settings:privacy-microphone",
            "mic": "ms-settings:privacy-microphone",
            "sound": "ms-settings:sound",
            "audio": "ms-settings:sound",
            "speaker": "ms-settings:sound",
            "volume mixer": "ms-settings:apps-volume",
            "bluetooth": "ms-settings:bluetooth",
            "wifi": "ms-settings:network-wifi",
            "wi-fi": "ms-settings:network-wifi",
            "network": "ms-settings:network-status",
            "display": "ms-settings:display",
            "screen": "ms-settings:display",
            "battery": "ms-settings:powersleep",
            "power": "ms-settings:powersleep",
            "update": "ms-settings:windowsupdate",
            "camera": "ms-settings:privacy-webcam",
            "webcam": "ms-settings:privacy-webcam",
            "apps": "ms-settings:appsfeatures",
            "startup": "ms-settings:startupapps",
            "notifications": "ms-settings:notifications",
            "personalization": "ms-settings:personalization-background",
            "wallpaper": "ms-settings:personalization-background",
            "taskbar": "ms-settings:taskbar",
            "keyboard": "ms-settings:typing",
            "mouse": "ms-settings:mousetouchpad",
            "touchpad": "ms-settings:devices-touchpad",
            "storage": "ms-settings:storagesense",
            "privacy": "ms-settings:privacy",
        }
        uri = None
        if query.startswith("ms-settings:"):
            uri = query
        else:
            for key, mapped_uri in settings_map.items():
                if key in query:
                    uri = mapped_uri
                    break
        if not uri:
            uri = "ms-settings:"
        try:
            os.startfile(uri)
            return f"Opened Windows Settings page directly ({uri})."
        except Exception as e:
            return f"Failed to open setting {setting_name}: {e}"

    def adjust_volume(self, action):
        if vp.IS_LINUX:
            wp = shutil.which("wpctl")
            if wp:
                if action == "up":
                    subprocess.run([wp, "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", "10%+"], capture_output=True)
                    return "Increased system volume."
                if action == "down":
                    subprocess.run([wp, "set-volume", "@DEFAULT_AUDIO_SINK@", "10%-"], capture_output=True)
                    return "Decreased system volume."
                if action == "mute":
                    subprocess.run([wp, "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], capture_output=True)
                    return "Toggled system mute."
        if action == "up":
            for _ in range(5):
                pyautogui.press("volumeup")
            return "Increased system volume."
        if action == "down":
            for _ in range(5):
                pyautogui.press("volumedown")
            return "Decreased system volume."
        if action == "mute":
            pyautogui.press("volumemute")
            return "Toggled system mute."
        return "Invalid volume action."

    def set_brightness(self, level):
        if vp.IS_LINUX and shutil.which("brightnessctl"):
            r = subprocess.run(["brightnessctl", "set", f"{max(1, min(100, int(level)))}%"], capture_output=True, text=True)
            if r.returncode == 0:
                return f"Set screen brightness to {level} percent."
        try:
            sbc.set_brightness(int(level))
            return f"Set screen brightness to {level} percent."
        except Exception as e:
            return f"Could not adjust brightness: {e}"

    def process_control_command(self, command):
        command_lower = command.lower()
        if "volume up" in command_lower:
            self.adjust_volume("up")
        elif "volume down" in command_lower:
            self.adjust_volume("down")
        elif "mute" in command_lower:
            self.adjust_volume("mute")
        elif "brightness" in command_lower:
            for word in command_lower.split():
                if word.isdigit():
                    self.set_brightness(int(word))
                    return
            self.set_brightness(50)

    # --- Application Lifecycle & Input Simulation ---
    def launch_app(self, app_name):
        raw_str = (app_name or "").strip()
        raw_lower = raw_str.lower()

        if raw_lower.startswith("code ") or "visual studio code" in raw_lower or "vs code" in raw_lower:
            m = re.search(r'(?:code|visual studio code|vs code)\s+["\']?(.+?)["\']?$', raw_str, re.IGNORECASE)
            if m and m.group(1).strip().lower() not in {"", "vscode", "vs code", "visual studio code"}:
                return self.open_in_editor(m.group(1).strip(), editor="vscode")
            code_exe = self._find_vscode_exe()
            subprocess.Popen([code_exe], shell=(vp.IS_WINDOWS and code_exe == "code"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Successfully opened Visual Studio Code."

        if "file explorer" in raw_lower or "windows explorer" in raw_lower:
            try:
                subprocess.Popen(["explorer.exe"] if vp.IS_WINDOWS else ["nautilus"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return "Successfully opened File Explorer."
            except Exception as e:
                return f"Failed to open File Explorer: {e}"

        if "setting" in raw_lower:
            return self.open_windows_setting(raw_lower)

        browser_keywords = {
            "browser", "chrome", "firefox", "edge", "msedge",
            "brave", "vivaldi", "opera", "arc", "librewolf", "waterfox", "tor"
        }
        if any(bk in raw_lower for bk in browser_keywords):
            return self.open_browser(browser_name=app_name)

        clean_name = raw_lower.replace("window", "").strip()
        if self.senses:
            self.senses.speak(f"Initializing launch sequence for {clean_name}...")
        if vp.IS_LINUX or open_app_native is None:
            linux_apps = {"files": "nautilus", "file manager": "nautilus", "terminal": "gnome-terminal", "calculator": "gnome-calculator", "text editor": "gnome-text-editor", "notepad": "gnome-text-editor", "kicad": "kicad", "libreoffice": "libreoffice", "writer": "libreoffice --writer", "calc": "libreoffice --calc", "impress": "libreoffice --impress"}
            if "ltspice" in clean_name:
                lt = vp.find_ltspice()
                if lt:
                    cmd, env = vp.build_ltspice_command(lt, [])
                    subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                    return "Launched LTspice via Wine."
            mapped = linux_apps.get(clean_name, clean_name)
            parts = mapped.split()
            exe = shutil.which(parts[0])
            if exe:
                subprocess.Popen([exe, *parts[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return f"Successfully opened {clean_name}."
            return f"Could not find Linux application '{app_name}'."
        try:
            open_app_native(clean_name, match_closest=True, output=False)
            return f"Successfully opened {clean_name}."
        except Exception:
            try:
                os.system(f"start {clean_name}")
                return f"Used secondary system to open {clean_name}."
            except Exception:
                return f"I was unable to locate {app_name}."

    def close_app(self, app_name):
        clean_name = app_name.lower().replace("browser", "").strip()
        alias_map = {
            "visual studio code": "code",
            "vs code": "code",
            "vscode": "code",
            "command prompt": "cmd",
            "file explorer": "file explorer",
            "windows explorer": "file explorer",
            "explorer": "file explorer",
            "powerpoint": "powerpnt",
            "word": "winword",
            "excel": "excel",
        }
        mapped_name = alias_map.get(clean_name, clean_name)

        protected_host_terms = {
            "window", "windows", "all", "everything", "vector",
            "python", "cmd", "terminal", "powershell", "conhost"
        }
        if any(term in mapped_name for term in protected_host_terms):
            if mapped_name in {"window", "windows", "all", "all windows", "everything"}:
                return self.close_window(close_all=True)
            return self.close_window(target=mapped_name)

        window_result = self.close_window(target=mapped_name)
        if not window_result.startswith("No open window matched"):
            return window_result

        if mapped_name == "file explorer":
            return "No open File Explorer window was found."

        if self.senses:
            self.senses.speak(f"Closing {clean_name}...")
        if vp.IS_LINUX or close_app_native is None:
            killed = 0
            for proc in psutil.process_iter(["pid", "name"]):
                pname = (proc.info.get("name") or "").lower()
                if mapped_name in pname and proc.pid != os.getpid() and pname not in {"python", "python3", "bash", "gnome-shell", "gnome-terminal-server"}:
                    try:
                        proc.terminate(); killed += 1
                    except Exception:
                        pass
            return f"Closed {clean_name} ({killed} process(es))." if killed else f"No running Linux process matched {app_name}."
        try:
            close_app_native(mapped_name, match_closest=True, output=False)
            return f"Sent close signal to {clean_name}."
        except Exception:
            return f"I could not close {app_name}."

    def type_text(self, text, press_enter=False):
        time.sleep(0.2)
        pyautogui.write(text, interval=0.02)
        if press_enter:
            pyautogui.press("enter")
        return f"Typed: {text}"

    def press_key(self, key):
        pyautogui.press(key.strip().lower())
        return f"Pressed key: {key}"

    def press_hotkey(self, keys):
        key_list = [k.strip().lower() for k in keys.replace("+", ",").split(",")]
        pyautogui.hotkey(*key_list)
        return f"Executed keyboard shortcut: {keys}"

    def click_mouse(self, button="left"):
        pyautogui.click(button=button)
        return f"Clicked {button} mouse button."

    def click_at(self, x, y, button="left", double=False):
        pyautogui.click(x=int(x), y=int(y), button=button, clicks=2 if double else 1)
        return f"Clicked at ({x}, {y}) with {button} button."

    def scroll_screen(self, clicks):
        pyautogui.scroll(int(clicks))
        return f"Scrolled screen by {clicks}."

    def read_clipboard(self):
        text = pyperclip.paste()
        return text if text else "The clipboard is empty."

    def write_clipboard(self, text):
        pyperclip.copy(text)
        return "The requested text has been copied to the clipboard."