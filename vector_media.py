import os
import json
import time
import urllib.request
import urllib.parse
import webbrowser
from dotenv import load_dotenv

load_dotenv()

try:
    import pywhatkit
except ImportError:
    pywhatkit = None


class VectorWeb:
    def __init__(self, senses_module=None):
        self.senses = senses_module
        self.tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
        self._cache = {}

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
                webbrowser.open(f"https://www.youtube.com/results?search_query={encoded}")
            return f"Playing '{topic}' on YouTube."
        except Exception as e:
            return f"Failed to open YouTube: {e}"