<div align="center">

# V.E.C.T.O.R.
**Virtual Everyday Companion for Tasks, Organization, and Research**

*Talk to your Windows PC like a teammate—and let it actually do the work.*  
*Inspired by **JARVIS** and **FRIDAY**, built in Python for everyday Windows automation.*

[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white)](#quick-start)
[![Windows 10/11](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D4?style=flat-square&logo=windows&logoColor=white)](#quick-start)
[![Voice](https://img.shields.io/badge/Voice-Gemini%20Live-4285F4?style=flat-square&logo=google&logoColor=white)](#what-it-can-do)
[![Memory](https://img.shields.io/badge/Memory-Local%20SQLite-2EBD70?style=flat-square)](#how-it-works-under-the-hood)

[How It Flows](#how-it-flows) · [What It Can Do](#what-it-can-do) · [How It Works](#how-it-works-under-the-hood) · [Quick Start](#quick-start) · [Controls & Safety](#controls--safety)

</div>

---

Most AI tools sit inside a browser tab and only tell you what buttons to click. **V.E.C.T.O.R.** runs inside a clean dark Windows terminal with a terracotta block banner, waits locally for `"Hey Vector"`, and connects straight to your mic, speakers, screen, files, apps, browser, and local tools.

## How It Flows

```mermaid
flowchart LR
    U([You: Voice or /text]) --> W[Offline Wake Ear<br/>Windows System.Speech]
    W -->|"Hey Vector" / Enter| M[vector_master.py<br/>Gemini Live + SQLite Memory]
    M -->|60s quiet or /sleep| W

    M --> A[Windows & Office<br/>Settings · Windows · Apps · PPT/Word/Excel]
    M --> B[Screen & Browser<br/>RAM Vision · Desktop Agent · Playwright]
    M --> C[Code & Live Info<br/>Write/Run Code · Files · Tavily · Weather]
    M --> D[Optional Engineering<br/>LTspice Physics · KiCad 10 PCBs]
```

---

## What It Can Do

| Area | File | What You Get | Safety |
| :--- | :--- | :--- | :--- |
| **Voice & Memory** | `vector_master.py` | Two-way live voice (`models/gemini-4-live`, `Charon` voice), offline wake-word (`"Hey Vector"`, `"Hello Vector"`, `"Wake up Vector"`, `"Okay Vector"`, `"Vector"`, or Enter), auto-sleep after 60s quiet, and local **SQLite memory** (`add`, `update`, `delete`, `list`) | 🟢 Local DB |
| **PC Health & Control** | `vector_controls.py` | **System:** CPU, RAM, disk, battery check; temp cleanup + Windows score (`WinSPRLevel`); kill stuck tasks (`mc-fw-host`); PC shutdown/restart (5s delay).<br>**Desktop:** toggle Wi-Fi, Bluetooth, Power Mode, Dark/Light mode, Battery Saver, Night Light; snap/minimize/close windows (protects V.E.C.T.O.R.); fuzzy app open/close; volume, brightness, typing, clicking, scrolling, clipboard, UI button clicking, multi-step sequences, open files in VS Code/Notepad/default app, paste code, and **background jobs** | 🔴 Asks before risky tasks |
| **Office & Media** | `vector_controls.py` | Builds and edits **PowerPoint** (`.pptx` in `dark`/`light`/`purple` themes, `.potx` templates, per-slide photos), **Word** (`.docx`), and **Excel** (`.xlsx`) live on screen and auto-saves to Desktop; downloads standalone verified images | 🟢 Auto-saved |
| **Code & Planning** | `vector_builder.py` | Writes clean **Python (`.py`), C++ (`.cpp`), and C (`.c`)** files straight to Desktop (Groq/Llama/Gemini), strips markdown clutter, drafts project plans, and runs code in a new Command Prompt with **auto crash-fixing** (`run_code`) | 🟢 Desktop only |
| **Safe Files** | `vector_files.py` | Read, write, append, move/rename, search, and list files only inside approved folders (`desktop`, `documents`, `downloads`, `project`, `d_drive`). Deletes go to the **Recycle Bin** | 🟡 Safe folders only |
| **Screen Vision** | `vector_vision.py` | Grabs your screen straight into RAM (`io.BytesIO`) to answer questions or find UI buttons—zero junk screenshots saved on disk | 🟢 RAM only |
| **Web & Live Info** | `vector_media.py`<br>`vector_fetchers.py` | Live **Tavily** web search, direct URL/browser launch, **YouTube** playback, **OpenWeather** forecasts, Google News RSS headlines, stock/crypto prices, and date/time | 🟢 Auto backup |
| **Desktop & Web Agents** | `vector_agent.py`<br>`vector_browser.py` | **Desktop agent** looks at your screen, clicks/types, and checks its own work in any open app. **Playwright browser agent** works inside sites and web simulators (Falstad CircuitJS, Wokwi, Google Slides, Notion, GitHub). Both pause to ask you when unsure and resume cleanly | 🟡 Stop anytime |
| **Engineering Add-Ons** *(optional)* | `vector_spice.py`<br>`vector_pcb.py` | **LTspice (`PyLTSpice`):** runs `.tran`, `.ac` Bode, `.step temp`, and `.noise` locally and opens clean `matplotlib` plots.<br>**KiCad 10:** turns a spoken board idea into a schematic, 2-layer auto-routed PCB, filled `GND` copper pours, ERC/DRC checks, Gerber/drill ZIP, BOM CSV, and Top/Bottom 3D preview | 🟢 Inspect before ordering |
`vector_pcb.py` enforces ESP32 pin safety, 3V3 analog guards, KY-023 joystick pinouts, always-on power LEDs, multi-BEC isolation, NC stripping, RF antenna keepouts, 0.80 mm power traces, and 503/429 retry backoff|

---

## How It Works Under the Hood

No buzzwords—just why each part is built the way it is:

| Part | Plain-English Reason |
| :--- | :--- |
| **Never Freezes (`asyncio`)** | Mic listening, speaker playback, typed commands, timers, and tools all run together instead of waiting in line—like cooking pasta while chopping veggies. |
| **Live Voice + Noise Gate** | Streams audio live (`16 kHz` in, `24 kHz` out) like a phone call instead of slow wait-and-reply requests. A volume filter (`680` when quiet, `4200` while talking) ignores fan/room hum and lets you interrupt mid-sentence. |
| **Offline Wake Word** | Windows `System.Speech` listens locally on your CPU (`0.60` confidence for `"vector"`, `0.40` for phrases) and sleeps after `60 s` of silence, so nothing streams to the cloud while idle. |
| **Safe Folders & Clean Exits** | `pathlib` checks the exact path before touching any file and blocks everything outside your safe folders. Starting a desktop loop automatically stops any browser loop so two agents never fight over your mouse, and exit hooks shut down listeners, browsers, and SQLite cleanly. |
| **Smart Backups & Fuzzy Names** | If one search or AI model hits a limit, a backup takes over. Fuzzy matching opens the right app even if you say a nickname or slur a word. |
| **Real Math for Circuits & PCBs** | AI is great at planning parts and nets, not exact coordinates or physics. So **LTspice** solves the actual circuit equations, and Python builds KiCad files on a `2.54 mm` grid with unprefixed schematic sub-symbols, a full `1.6 mm` FR4 stackup (for 3D rendering), and an **8-cell safety ring** around large square pads (`2.2 mm` pad + `0.35 mm` diagonal track leaves only `0.0654 mm` gap, which breaks KiCad's `0.20 mm` rule). Ground pours on `F.Cu` + `B.Cu` use `0.30 mm` clearance + thermal-relief spokes and are filled using KiCad's own `python.exe` (`pcbnew.ZONE_FILLER`). |


### PCB Hardware Safety & Reliability (`vector_pcb.py`)
- **Net & NC Hygiene:** Validates blueprints before layout (up to 2 auto-repair retries for 1-pin dangling nets) and strips `NC`, `N/C`, and `NC_1` tokens into isolated `(no_connect)` pads while preserving real nets like `RELAY_NC`.
- **ESP32 Pin & 3.3V Guards:** Enforces `3V3` joystick/sensor power, `ADC1` analog pins for Wi-Fi/ESP-NOW, standard `KY-023` 5-pin ordering (`1=GND, 2=3V3, 3=VRX, 4=VRY, 5=SW` or omitted), always-on power LEDs, multi-BEC `5V` isolation, and intentional-use limits on `GPIO6`–`GPIO11`, strapping/glitch pins, and `UART0`.
- **Footprints, Copper & API Retries:** Supports `esp32_30pin` (`25.4 mm`) and `esp32_30pin_narrow` (`22.86 mm`), tapered `0.80 mm` / `0.42 mm` power rails, `F.Cu` + `B.Cu` `GND` pours with RF antenna keepouts, `503`/`429` retry backoff (`2s`/`4s`), and the `_3d_preview` dual-side viewer.

---

## Controls & Safety

```text
  [Say a risky command] ──> V.E.C.T.O.R. stops & asks out loud ──> Say "Yes" to run (anything else cancels)
  [Running visual loop] ──> Say "Stop Vector" or press Esc     ──> Halts immediately
```

| Type | Command / Rule | What Happens |
| :--- | :--- | :--- |
| **Terminal Switches** | `/text` · `/voice` · `/mute` or `/mic` · `/sleep` | Switch to typing, switch back to mic, mute mic, or enter `"Hey Vector"` standby |
| **Standby vs. Exit** | `"Vector standby mode"` vs. `"Shut down Vector"` | Standby sleeps locally on CPU; Shut down closes the program completely |
| **Must Confirm First** | Delete/overwrite files, temp cleanup/optimize, kill processes, shut down/restart PC | Blocked until you verbally confirm |
| **Hardware Checks** | Flight controllers & generated PCBs | Always remove propellers before motor tests. Before ordering any PCB, widen high-current `5V`/BEC tracks (default `0.35 mm`), check clearances/holes, and clear copper under the ESP32 Wi-Fi antenna in KiCad |

### Things You Can Say
| Category | Example |
| :--- | :--- |
| **Everyday & PC** | *"Check system health."* · *"Turn on dark mode and set brightness to 40."* · *"Snap VS Code left."* |
| **Web & Media** | *"What's the weather in Kolkata?"* · *"Search the latest Python 3.13 news."* · *"Play a YouTube video on BLDC motors."* |
| **Office & Code** | *"Make a 5-slide dark PowerPoint on solar energy with images."* · *"Write and run a Python script to plot a sine wave."* |
| **Circuits & PCBs** | *"Open Falstad and build an RC filter."* · *"Run an LTspice Bode plot for a series RLC circuit."* · *"Design a PCB named Power_LED_Board with a 2-pin 5V terminal, 100 µF cap, 330 Ω resistor, and LED."* |

---

## Quick Start

**You need:** Windows 10/11 (x64) · Python 3.13 · Chrome or Edge *(for plot & 3D preview windows)* · Optional: **LTspice** & **KiCad 10**.

```powershell
# 1. Clone and open the folder
git clone [https://github.com/Sagnikganguly2006/V.E.C.T.O.R.-AI-Assistant.git](https://github.com/Sagnikganguly2006/V.E.C.T.O.R.-AI-Assistant.git)
cd V.E.C.T.O.R.-AI-Assistant

# 2. Install Python packages
pip install -r requirements.txt

# 3. Create your local .env file (never push .env to GitHub)
New-Item -Path .env -ItemType File -Force

# 4. Quick check that every module compiles cleanly
python -m py_compile vector_master.py vector_controls.py vector_agent.py vector_browser.py vector_vision.py vector_builder.py vector_media.py vector_fetchers.py vector_files.py vector_spice.py vector_pcb.py

# 5. Start V.E.C.T.O.R.
python vector_master.py
```

**Paste your keys into `.env`:**
```env
# Required
GEMINI_API_KEY=your_gemini_key

# Add keys for the features you use
GROQ_API_KEY=your_groq_key
OPENWEATHER_API_KEY=your_openweather_key
TAVILY_API_KEY=your_tavily_key

# Optional overrides
VECTOR_LIVE_MODEL=models/gemini-4-live
VECTOR_MIC_THRESHOLD=680
VECTOR_PCB_MODELS=gemini-3.1-flash-lite,gemma-4-31b-it,gemma-4-26b-a4b-it
```

<details>
<summary><b>One-Click Desktop Shortcut (<code>Launch_VECTOR.bat</code>)</b></summary>

```bat
@echo off
title V.E.C.T.O.R. Mainframe
cd /d "C:\path\to\V.E.C.T.O.R.-AI-Assistant"
python vector_master.py
pause
```
</details>

---

<details>
<summary><b>Tested Local Results (LTspice & KiCad 10)</b></summary>

| Test | Setup | Verified Output |
| :--- | :--- | :--- |
| **`Quad_FC_Shield`** *(KiCad 10.0.9)* | `73.7 × 54.6 mm`, 2-layer FR4, 11 parts (ESP32 30-pin, MPU6050, 4× ESC, ELRS/CRSF, 5V terminal, LED + 330 Ω, 100 µF) + 4 M3 holes | **12** nets · **28/28** routed (`131` tracks, `6` vias) · **3** filled `GND` polygons · **0 ERC errors** (22 warnings) · **0 DRC errors** (15 warnings) · **9** Gerber/drill files, `506 B` BOM, Top + Bottom 3D HTML viewer |
| **`Series_RLC_Bode`** *(LTspice voice run)* | `R = 100 Ω`, `L = 10 mH`, `C = 100 nF`, AC sweep `100 Hz – 100 kHz` | Worked on first try · `V(out)` peaked at **10.11 dB** near **4.90 kHz** — slightly below ideal resonance `1/(2π√LC) ≈ 5.03 kHz` because `R` damps the peak |

</details>

<details>
<summary><b>Project Files, Outputs & Old/Replaced Modules</b></summary>

| File | Role |
| :--- | :--- |
| `vector_master.py` | Main async loop, offline wake-word ear, voice stream, tool router & SQLite memory |
| `vector_controls.py` | `VectorHands` + `VectorControls` (OS settings, windows, UI, jobs, Office & verified images) |
| `vector_agent.py` | Desktop Vision-Action agent (pause/resume) |
| `vector_browser.py` | Playwright browser & web-simulator agent |
| `vector_builder.py` | `.py`/`.cpp`/`.c` writer, `run_code` auto-fixer & project planner |
| `vector_files.py` | Safe-folder file manager with Recycle Bin deletion |
| `vector_vision.py` | RAM-only screen capture & visual Q&A |
| `vector_media.py` | Tavily web search, URL opener & YouTube player |
| `vector_fetchers.py` | OpenWeather, Google News RSS, stocks/crypto & time/date |
| `vector_spice.py` | Offline LTspice + `PyLTSpice` runner & dark-theme plotter (`Desktop\VECTOR_Simulations\`) |
| `vector_pcb.py` | Offline KiCad 10 PCB builder, autorouter, GND pours & 3D preview (`Desktop\VECTOR_PCB\`) |
| `requirements.txt` · `vector_identity.txt` | Package list and optional persona/tone file |
| `.env` · `vector_memory.db` | Local API keys and memory database **(keep out of Git)** |

**Replaced / Retired from earlier versions:**
* `vector_audio.py` (`ctrl+space` hotkey) → replaced by the built-in offline `"Hey Vector"` listener in `vector_master.py`.
* `vector_communication.py` (WhatsApp Web / email drafts) & YouTube transcript summarizer → currently unwired / not imported in `vector_master.py`.

</details>

---

<div align="center">

Built by **Sagnik Ganguly** · Windows 10/11 · Python 3.13  
<sub>Never commit <code>.env</code> or <code>vector_memory.db</code>.</sub>

</div>