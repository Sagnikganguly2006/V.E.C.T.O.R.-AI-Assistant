import vector_platform as vp
import os
import re
import json
import time
import urllib.request
import urllib.parse
import webbrowser
import subprocess
from dotenv import load_dotenv

try:
    import winreg
except ImportError:
    winreg = None

load_dotenv()

try:
    import pywhatkit
except ImportError:
    pywhatkit = None


class VectorWeb:
    def __init__(self, senses_module=None, controls_module=None):
        self.senses = senses_module
        self.controls = controls_module
        self.tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
        self._cache = {}

    def _normalize_url(self, target: str) -> str:
        """Converts a URL or site/search query into a valid web URL."""
        cleaned = (target or "").strip().strip('"').strip("'")
        if not cleaned:
            return ""
        if cleaned.startswith(("http://", "https://")):
            return cleaned
        if re.match(r"^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(/.*)?$", cleaned) and " " not in cleaned:
            return f"https://{cleaned}"
        return f"https://www.google.com/search?q={urllib.parse.quote(cleaned)}"

    def _fallback_default_browser_exe(self) -> str | None:
        """Reads the Windows default HTTP browser .exe path if controls_module is not passed."""
        if winreg is None:
            return vp.find_browser()
        try:
            key_path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as k:
                prog_id, _ = winreg.QueryValueEx(k, "ProgId")
                cmd_key = rf"{prog_id}\shell\open\command"
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, cmd_key, 0, winreg.KEY_READ) as ck:
                    cmd_val, _ = winreg.QueryValueEx(ck, "")
                    match = re.search(r'"([^"]+\.exe)"', str(cmd_val), re.IGNORECASE)
                    if match and os.path.isfile(match.group(1)):
                        return match.group(1)
        except Exception:
            pass
        return None

    def open_url(self, url: str, browser_name: str = "") -> str:
        """Opens any website URL directly in the detected browser."""
        formatted_url = self._normalize_url(url)
        if not formatted_url:
            return "No website URL provided."

        if self.senses:
            label = browser_name.strip() if browser_name else "detected browser"
            self.senses.speak(f"Opening {formatted_url} in {label}...")

        # 1. Use VectorControls browser discovery/launch when wired in
        if self.controls is not None and hasattr(self.controls, "open_browser"):
            res = self.controls.open_browser(browser_name=browser_name, url=formatted_url)
            if isinstance(res, str) and res.startswith("Successfully opened"):
                return f"Opened {formatted_url} ({res})"

        # 2. Direct browser executable launch when browser_name or default browser is found
        exe_path = None
        if self.controls is not None and hasattr(self.controls, "_discover_installed_browsers"):
            browsers = self.controls._discover_installed_browsers()
            clean_req = (browser_name or "").lower().replace("browser", "").strip()
            if clean_req and hasattr(self.controls, "open_browser"):
                for b in browsers:
                    if clean_req in b.get("aliases", set()) or clean_req in b.get("name", "").lower():
                        exe_path = b.get("exe")
                        break
            if not exe_path and hasattr(self.controls, "_get_default_browser"):
                default_b = self.controls._get_default_browser(browsers)
                if default_b:
                    exe_path = default_b.get("exe")

        if not exe_path:
            exe_path = self._fallback_default_browser_exe()

        if exe_path and os.path.isfile(exe_path):
            exe_lower = os.path.basename(exe_path).lower()
            cmd = [exe_path]
            if any(x in exe_lower for x in ("firefox", "librewolf", "waterfox")):
                cmd.extend(["-new-tab", formatted_url])
            else:
                cmd.extend(["--new-tab", formatted_url])
            try:
                subprocess.Popen(cmd)
                return f"Opened {formatted_url} in {os.path.basename(exe_path)}."
            except Exception:
                pass

        # 3. Standard OS browser fallback
        try:
            webbrowser.open(formatted_url)
            return f"Opened {formatted_url} in the system browser."
        except Exception as e:
            return f"Failed to open {formatted_url}: {e}"

    def search_web(self, query: str) -> str:
        """Fetches live, low-latency web snippets using the Tavily Search API."""
        if not query:
            return "No search query provided."

        if not self.tavily_key:
            return "TAVILY_API_KEY is missing in .env. Please add it to enable live web search."

        cache_key = query.lower().strip()
        cached = self._cache.get(cache_key)
        if cached and (time.time() - cached[0] < 60):
            return cached[1]

        if self.senses:
            self.senses.speak(f"Searching live web via Tavily for: {query}")

        url = "https://api.tavily.com/search"
        payload = json.dumps({
            "query": query,
            "search_depth": "fast",
            "include_answer": False,
            "max_results": 3,
        }).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Authorization": f"Bearer {self.tavily_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            lines = []
            for item in data.get("results", [])[:3]:
                title = item.get("title", "")
                content = item.get("content", "")
                lines.append(f"- {title}: {content}")

            if lines:
                output = f"Live Tavily results for '{query}':\n" + "\n".join(lines)
                self._cache[cache_key] = (time.time(), output)
                return output

            return f"No live results found for '{query}'."
        except Exception as e:
            return f"Tavily search encountered an error: {e}"

    def play_youtube_video(self, topic: str) -> str:
        """Plays the top matching YouTube video in the default browser."""
        if not topic:
            return "No video topic provided."

        if self.senses:
            self.senses.speak(f"Opening YouTube for: {topic}")

        try:
            if pywhatkit is not None:
                pywhatkit.playonyt(topic)
            else:
                encoded = urllib.parse.quote(topic)
                self.open_url(f"https://www.youtube.com/results?search_query={encoded}")
            return f"Playing '{topic}' on YouTube."
        except Exception as e:
            return f"Failed to open YouTube: {e}"