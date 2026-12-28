import glob
import heapq
import html
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
import uuid
import zipfile
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

GRID_MM = 2.54
ROUTE_GRID_MM = 1.27

NC_NET_TOKENS = {
    "nc", "n/c", "n.c.", "dnc", "none", "null", "open",
    "unconnected", "unused", "no_connect", "noconnect", "-",
}

# ==========================================================
# ESP32 HARDWARE PIN SAFETY RULES (30-PIN & 38-PIN DEVKITS)
# ==========================================================
ESP32_30PIN_TO_GPIO = {
    "1": "EN", "2": "36", "3": "39", "4": "34", "5": "35",
    "6": "32", "7": "33", "8": "25", "9": "26", "10": "27",
    "11": "14", "12": "12", "13": "13", "14": "GND", "15": "VIN",
    "16": "3V3", "17": "GND", "18": "15", "19": "2", "20": "4",
    "21": "16", "22": "17", "23": "5", "24": "18", "25": "19",
    "26": "21", "27": "3", "28": "1", "29": "22", "30": "23",
}

ESP32_38PIN_TO_GPIO = {
    "1": "3V3", "2": "EN", "3": "36", "4": "39", "5": "34",
    "6": "35", "7": "32", "8": "33", "9": "25", "10": "26",
    "11": "27", "12": "14", "13": "12", "14": "GND", "15": "13",
    "16": "9", "17": "10", "18": "11", "19": "5V",
    "20": "6", "21": "7", "22": "8", "23": "15", "24": "2",
    "25": "0", "26": "4", "27": "16", "28": "17", "29": "5",
    "30": "18", "31": "19", "32": "GND", "33": "21", "34": "3",
    "35": "1", "36": "22", "37": "23", "38": "GND",
}

ESP32_SPI_FLASH_BUS = {"6", "7", "8", "9", "10", "11"}
ESP32_INPUT_ONLY = {"34", "35", "36", "39"}
ESP32_STRAPPING_HIGH_RISK = {"0", "2", "12"}
ESP32_BOOT_GLITCH = {"1", "3", "5", "14", "15"}
ESP32_UART0 = {"1", "3"}
ESP32_ADC1 = {"32", "33", "34", "35", "36", "39"}
ESP32_ADC2 = {"0", "2", "4", "12", "13", "14", "15", "25", "26", "27"}


def _load_model_list(env_key: str, default_csv: str) -> list:
    raw = os.getenv(env_key, default_csv)
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or [m.strip() for m in default_csv.split(",") if m.strip()]


def _is_nc_net(name: str) -> bool:
    low = (name or "").strip().lower()
    if not low or low in NC_NET_TOKENS:
        return True
    if re.match(r"^(nc|n/c|dnc)[\s_\-]?\d+$", low):
        return True
    return False


def _clean_nets_map(raw_nets) -> dict:
    cleaned = {}
    for k, v in (raw_nets or {}).items():
        ks = str(k).strip()
        vs = str(v).strip()
        if not ks or _is_nc_net(vs):
            continue
        cleaned[ks] = vs
    return cleaned


def _snap(val: float, step: float = GRID_MM) -> float:
    return round(round(val / step) * step, 3)


def _rot_pt(x: float, y: float, rot_deg: int):
    r = int(rot_deg or 0) % 360
    if r == 90:
        return round(y, 3), round(-x, 3)
    if r == 180:
        return round(-x, 3), round(-y, 3)
    if r == 270:
        return round(-y, 3), round(x, 3)
    return round(x, 3), round(y, 3)


def _seg_dist_to_pt(sx: float, sy: float, ex: float, ey: float, px: float, py: float) -> float:
    dx, dy = ex - sx, ey - sy
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - sx, py - sy)
    t = max(0.0, min(1.0, ((px - sx) * dx + (py - sy) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (sx + t * dx), py - (sy + t * dy))


class VectorPCB:
    """
    Offline KiCad 10 schematic & PCB design engine powered by Gemini + kicad-cli.
    Enforces ESP32 pin safety, 3.3V analog protection, standard joystick/LED pinouts,
    NC net stripping, and multi-BEC isolation rules; snaps footprints to 2.54mm;
    auto-routes 2-layer copper with tapered 0.80mm/0.42mm power traces; carves ESP32
    antenna keepouts out of filled F.Cu/B.Cu GND pours; runs ERC/DRC; exports Gerbers + BOM;
    and opens a side-by-side Top + Bottom 3D preview.
    """

    def __init__(self, senses_module=None):
        self.senses = senses_module
        self.pcb_root = os.path.join(os.path.expanduser("~"), "Desktop", "VECTOR_PCB")
        os.makedirs(self.pcb_root, exist_ok=True)
        self.kicad_cli = self._find_kicad_tool("kicad-cli.exe")
        self.kicad_gui = self._find_kicad_tool("kicad.exe")
        self.kicad_python = self._find_kicad_tool("python.exe")
        self.viewer_browser = self._find_viewer_browser()

        self.api_key = os.getenv("GEMINI_API_KEY")
        self.client = (
            genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=60000),
            )
            if self.api_key
            else None
        )
        self.models = _load_model_list(
            "VECTOR_PCB_MODELS",
            "gemini-3.1-flash-lite,gemma-4-31b-it,gemma-4-26b-a4b-it",
        )

    def _version_sort_key(self, exe_path: str):
        parts = os.path.normpath(exe_path).split(os.sep)
        for p in parts:
            if re.match(r"^\d+(\.\d+)*$", p):
                return tuple(int(x) for x in p.split("."))
        return (0,)

    def _find_kicad_tool(self, exe_name: str) -> str:
        patterns = [
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "KiCad", "*", "bin", exe_name),
            os.path.join(r"C:\Program Files\KiCad", "*", "bin", exe_name),
            os.path.join(r"C:\Program Files (x86)\KiCad", "*", "bin", exe_name),
        ]
        found = []
        for pat in patterns:
            found.extend(glob.glob(pat))
        found = [p for p in found if os.path.isfile(p)]
        if not found:
            return ""
        found.sort(key=self._version_sort_key, reverse=True)
        return found[0]

    def _find_viewer_browser(self) -> str:
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(local_app, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
        ]
        for path in candidates:
            if path and os.path.isfile(path):
                return path
        return ""

    def _open_preview_cleanly(self, preview_path: str, wide: bool = False) -> None:
        if not preview_path or not os.path.isfile(preview_path):
            return
        try:
            if self.viewer_browser:
                file_uri = Path(preview_path).resolve().as_uri()
                cmd = [self.viewer_browser, f"--app={file_uri}"]
                if wide:
                    cmd.append("--window-size=1440,760")
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                os.startfile(preview_path)
        except Exception:
            try:
                os.startfile(preview_path)
            except Exception:
                pass

    def _open_folder_cleanly(self, folder_path: str) -> None:
        if not folder_path or not os.path.isdir(folder_path):
            return
        try:
            os.startfile(folder_path)
        except Exception:
            pass

    def _run_cli(self, args: list, cwd: str = None, timeout: int = 90):
        if not self.kicad_cli:
            return -1, "", "kicad-cli.exe not found."
        try:
            res = subprocess.run(
                [self.kicad_cli] + args,
                cwd=cwd or self.pcb_root,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return res.returncode, (res.stdout or "").strip(), (res.stderr or "").strip()
        except subprocess.TimeoutExpired:
            return -2, "", f"kicad-cli timed out after {timeout}s."

    def get_version(self) -> str:
        if not self.kicad_cli:
            return "KiCad CLI not found."
        code, out, err = self._run_cli(["version"])
        return out if code == 0 and out else (err or "Unknown version")

    def _resolve_kicad_file(self, target: str, preferred_ext: str) -> str:
        raw = (target or "").strip().strip('"').strip("'")
        if not raw:
            return ""

        candidates = [raw, os.path.join(self.pcb_root, raw)]
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        candidates.append(os.path.join(desktop, raw))

        for cand in candidates:
            if os.path.isfile(cand):
                if cand.lower().endswith(preferred_ext):
                    return os.path.abspath(cand)
                stem_alt = os.path.splitext(cand)[0] + preferred_ext
                if os.path.isfile(stem_alt):
                    return os.path.abspath(stem_alt)
                parent_matches = glob.glob(os.path.join(os.path.dirname(cand), f"*{preferred_ext}"))
                if parent_matches:
                    return os.path.abspath(parent_matches[0])
            elif os.path.isdir(cand):
                matches = glob.glob(os.path.join(cand, f"*{preferred_ext}"))
                if matches:
                    return os.path.abspath(matches[0])

        needle = re.sub(r"[^a-z0-9]+", "", raw.lower())
        for root, _dirs, files in os.walk(self.pcb_root):
            for fname in files:
                if fname.lower().endswith(preferred_ext):
                    clean_f = re.sub(r"[^a-z0-9]+", "", os.path.splitext(fname)[0].lower())
                    if needle and (needle == clean_f or needle in clean_f):
                        return os.path.abspath(os.path.join(root, fname))
        return ""

    # ==========================================================
    # PARAMETRIC FOOTPRINT LIBRARY (2.54mm-ALIGNED FOR CLEAN DRC)
    # ==========================================================
    def _build_footprint_geometry(self, fp_type: str, rotation: int = 0) -> dict:
        ft = (fp_type or "header_1x2").strip().lower()
        pads = []
        silk_rects = []
        keepout_rects = []

        def add_pad(num, lx, ly, shape="circle", size=1.65, drill=1.0, large=False):
            pads.append({
                "num": str(num),
                "lx": lx,
                "ly": ly,
                "shape": shape,
                "size": size,
                "drill": drill,
                "large": large,
            })

        if ft in ("esp32_30pin", "esp32_30", "esp32"):
            row_w = 25.4
            for i in range(15):
                add_pad(i + 1, 0.0, i * 2.54, shape="rect" if i == 0 else "circle")
            for i in range(15):
                add_pad(16 + i, row_w, (14 - i) * 2.54, shape="circle")
            silk_rects.append((-1.4, -1.6, row_w + 1.4, 14 * 2.54 + 1.6))
            silk_rects.append((1.6, -1.6, row_w - 1.6, 14 * 2.54 + 1.6))
            # Copper-pour keepout under PCB Wi-Fi/Bluetooth antenna (Pin 1 / Pin 30 end)
            keepout_rects.append((1.8, -1.6, row_w - 1.8, 8.5))
        elif ft in ("esp32_30pin_narrow", "esp32_30_narrow"):
            row_w = 22.86
            for i in range(15):
                add_pad(i + 1, 0.0, i * 2.54, shape="rect" if i == 0 else "circle")
            for i in range(15):
                add_pad(16 + i, row_w, (14 - i) * 2.54, shape="circle")
            silk_rects.append((-1.4, -1.6, row_w + 1.4, 14 * 2.54 + 1.6))
            silk_rects.append((1.6, -1.6, row_w - 1.6, 14 * 2.54 + 1.6))
            keepout_rects.append((1.8, -1.6, row_w - 1.8, 8.5))
        elif ft in ("esp32_38pin", "esp32_38"):
            row_w = 25.4
            for i in range(19):
                add_pad(i + 1, 0.0, i * 2.54, shape="rect" if i == 0 else "circle")
            for i in range(19):
                add_pad(20 + i, row_w, (18 - i) * 2.54, shape="circle")
            silk_rects.append((-1.4, -1.6, row_w + 1.4, 18 * 2.54 + 1.6))
            silk_rects.append((1.6, -1.6, row_w - 1.6, 18 * 2.54 + 1.6))
            keepout_rects.append((1.8, -1.6, row_w - 1.8, 8.5))
        elif re.match(r"^header_1x(\d+)$", ft):
            n = max(1, min(int(re.match(r"^header_1x(\d+)$", ft).group(1)), 24))
            for i in range(n):
                add_pad(i + 1, i * 2.54, 0.0, shape="rect" if i == 0 else "circle")
            silk_rects.append((-1.3, -1.3, (n - 1) * 2.54 + 1.3, 1.3))
        elif re.match(r"^header_2x(\d+)$", ft):
            n = max(1, min(int(re.match(r"^header_2x(\d+)$", ft).group(1)), 20))
            for i in range(n):
                add_pad(2 * i + 1, i * 2.54, 0.0, shape="rect" if i == 0 else "circle")
                add_pad(2 * i + 2, i * 2.54, 2.54, shape="circle")
            silk_rects.append((-1.3, -1.3, (n - 1) * 2.54 + 1.3, 3.84))
        elif ft in ("resistor", "resistor_tht", "r_tht"):
            add_pad(1, 0.0, 0.0, shape="rect")
            add_pad(2, 7.62, 0.0, shape="circle")
            silk_rects.append((1.4, -1.2, 6.22, 1.2))
        elif ft in ("diode", "diode_tht", "d_tht"):
            add_pad(1, 0.0, 0.0, shape="rect")
            add_pad(2, 7.62, 0.0, shape="circle")
            silk_rects.append((1.4, -1.2, 6.22, 1.2))
            silk_rects.append((1.4, -1.2, 2.2, 1.2))
        elif ft in ("capacitor", "capacitor_tht", "c_tht"):
            add_pad(1, 0.0, 0.0, shape="rect")
            add_pad(2, 5.08, 0.0, shape="circle")
            silk_rects.append((-1.3, -1.8, 6.38, 1.8))
        elif ft in ("led", "led_tht"):
            add_pad(1, 0.0, 0.0, shape="rect")
            add_pad(2, 2.54, 0.0, shape="circle")
            silk_rects.append((-1.4, -2.0, 3.94, 2.0))
        elif ft in ("button", "button_tht", "switch_tht"):
            add_pad(1, 0.0, 0.0, shape="rect")
            add_pad(2, 5.08, 0.0, shape="circle")
            silk_rects.append((-1.3, -2.5, 6.38, 2.5))
        elif ft in ("terminal_2pin", "screw_2pin", "power_2pin"):
            add_pad(1, 0.0, 0.0, shape="rect", size=2.2, drill=1.2, large=True)
            add_pad(2, 5.08, 0.0, shape="circle", size=2.2, drill=1.2, large=True)
            silk_rects.append((-2.2, -3.2, 7.28, 3.2))
        elif ft in ("terminal_3pin", "screw_3pin"):
            for i in range(3):
                add_pad(i + 1, i * 5.08, 0.0, shape="rect" if i == 0 else "circle", size=2.2, drill=1.2, large=True)
            silk_rects.append((-2.2, -3.2, 12.36, 3.2))
        elif ft in ("to220", "regulator_to220", "mosfet_to220"):
            for i in range(3):
                add_pad(i + 1, i * 2.54, 0.0, shape="rect" if i == 0 else "circle", size=1.7, drill=1.0)
            silk_rects.append((-2.4, -2.5, 7.48, 2.0))
        elif ft in ("dip_8", "dip8", "dip_14", "dip14", "dip_16", "dip16"):
            total_pins = 8 if "8" in ft else (14 if "14" in ft else 16)
            half = total_pins // 2
            for i in range(half):
                add_pad(i + 1, 0.0, i * 2.54, shape="rect" if i == 0 else "circle")
            for i in range(half):
                add_pad(half + 1 + i, 7.62, (half - 1 - i) * 2.54, shape="circle")
            silk_rects.append((1.3, -1.2, 6.32, (half - 1) * 2.54 + 1.2))
        else:
            add_pad(1, 0.0, 0.0, shape="rect")
            add_pad(2, 2.54, 0.0, shape="circle")
            silk_rects.append((-1.3, -1.3, 3.84, 1.3))

        rot_pads = []
        for p in pads:
            rx, ry = _rot_pt(p["lx"], p["ly"], rotation)
            rot_pads.append({**p, "lx": rx, "ly": ry})

        def _rot_rect_list(rects):
            out = []
            for x1, y1, x2, y2 in rects:
                pts = [
                    _rot_pt(x1, y1, rotation),
                    _rot_pt(x2, y1, rotation),
                    _rot_pt(x2, y2, rotation),
                    _rot_pt(x1, y2, rotation),
                ]
                xs = [pt[0] for pt in pts]
                ys = [pt[1] for pt in pts]
                out.append((min(xs), min(ys), max(xs), max(ys)))
            return out

        rot_rects = _rot_rect_list(silk_rects)
        rot_keepouts = _rot_rect_list(keepout_rects)

        all_x = [p["lx"] - p["size"] / 2 for p in rot_pads] + [p["lx"] + p["size"] / 2 for p in rot_pads]
        all_y = [p["ly"] - p["size"] / 2 for p in rot_pads] + [p["ly"] + p["size"] / 2 for p in rot_pads]
        for x1, y1, x2, y2 in rot_rects:
            all_x.extend([x1, x2])
            all_y.extend([y1, y2])

        min_x, max_x = min(all_x), max(all_x)
        min_y, max_y = min(all_y), max(all_y)

        shift_x = _snap(-min_x, GRID_MM)
        shift_y = _snap(-min_y, GRID_MM)
        for p in rot_pads:
            p["lx"] = round(p["lx"] + shift_x, 3)
            p["ly"] = round(p["ly"] + shift_y, 3)
        rot_rects = [
            (round(x1 + shift_x, 3), round(y1 + shift_y, 3), round(x2 + shift_x, 3), round(y2 + shift_y, 3))
            for x1, y1, x2, y2 in rot_rects
        ]
        rot_keepouts = [
            (round(x1 + shift_x, 3), round(y1 + shift_y, 3), round(x2 + shift_x, 3), round(y2 + shift_y, 3))
            for x1, y1, x2, y2 in rot_keepouts
        ]

        bbox = (
            round(min_x + shift_x, 3),
            round(min_y + shift_y, 3),
            round(max_x + shift_x, 3),
            round(max_y + shift_y, 3),
        )
        return {
            "fp_name": f"VECTOR:{ft}",
            "pads": rot_pads,
            "silk_rects": rot_rects,
            "keepout_rects": rot_keepouts,
            "bbox": bbox,
            "width": round(bbox[2] - bbox[0], 3),
            "height": round(bbox[3] - bbox[1], 3),
        }

    # ==========================================================
    # AI BLUEPRINT GENERATOR + HARDWARE & NET RULE VALIDATOR
    # ==========================================================
    def _query_llm_json(self, prompt: str, system_instruction: str) -> dict:
        if not self.client:
            raise RuntimeError("GEMINI_API_KEY missing in .env.")
        transient_markers = (
            "503", "unavailable", "high demand", "overloaded",
            "429", "resource_exhausted", "rate limit", "timed out", "timeout",
        )
        last_err = None
        for model_name in self.models:
            for retry_idx in range(3):
                try:
                    resp = self.client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            temperature=0.12,
                        ),
                    )
                    raw = (resp.text or "").strip()
                    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw)
                    if fenced:
                        raw = fenced.group(1)
                    else:
                        brace = re.search(r"(\{[\s\S]*\})", raw)
                        if brace:
                            raw = brace.group(1)
                    return json.loads(raw)
                except Exception as err:
                    last_err = err
                    err_low = str(err).lower()
                    is_transient = any(tok in err_low for tok in transient_markers)
                    if is_transient and retry_idx < 2:
                        wait_s = 2 * (retry_idx + 1)
                        if self.senses:
                            self.senses.speak(f"Model {model_name} busy (503/rate spike); retrying in {wait_s}s...")
                        time.sleep(wait_s)
                        continue
                    break
        raise RuntimeError(f"All PCB blueprint models failed: {last_err}")

    def _validate_blueprint(self, blueprint: dict, goal: str = "") -> list:
        issues = []
        comps = blueprint.get("components")
        if not isinstance(comps, list) or not comps:
            return ["Blueprint has no components list."]

        power_names = {"gnd", "agnd", "dgnd", "pgnd", "5v", "+5v", "3v3", "3.3v", "+3v3", "vcc", "vin", "vbat", "vdd"}
        five_v_names = {"5v", "+5v", "vin", "vbat", "vcc_5v"}
        net_endpoints = {}
        two_pin_types = {
            "resistor", "resistor_tht", "r_tht",
            "diode", "diode_tht", "d_tht",
            "capacitor", "capacitor_tht", "c_tht",
            "led", "led_tht",
            "button", "button_tht", "switch_tht",
            "terminal_2pin", "screw_2pin", "power_2pin",
        }

        esc_5v_refs = []
        has_dedicated_5v_in = False
        esp32_refs = set()
        parsed_comps = []

        # Pass 1: Structural checks & endpoint gathering (auto-strips NC placeholders)
        for idx, comp in enumerate(comps):
            ref = str(comp.get("ref") or f"U{idx + 1}").strip()
            val = str(comp.get("value") or "").strip()
            fp = str(comp.get("footprint") or "header_1x2").strip().lower()
            geom = self._build_footprint_geometry(fp, 0)
            valid_pins = {p["num"] for p in geom["pads"]}
            nets = _clean_nets_map(comp.get("nets"))

            bad_pins = [p for p in nets if p not in valid_pins]
            if bad_pins:
                issues.append(f"{ref} ({fp}) references invalid pin number(s) {bad_pins}; valid pins are 1..{len(valid_pins)}.")

            valid_connected = {p: n for p, n in nets.items() if p in valid_pins}
            for p, n in valid_connected.items():
                net_endpoints.setdefault(n, []).append((ref, fp, val, p))

            if fp.startswith("esp32"):
                esp32_refs.add(ref)

            parsed_comps.append((ref, val, fp, valid_connected))

            if fp in two_pin_types and len(valid_connected) < 2:
                issues.append(f"{ref} ({fp}) has only {len(valid_connected)} wired pin(s); both pins 1 and 2 must be assigned to nets.")

            if fp.startswith("header_1x") and len(valid_pins) >= 3:
                signal_nets = [n for n in valid_connected.values() if n.lower() not in power_names]
                if not signal_nets:
                    issues.append(
                        f"{ref} ({fp}, {val}) has NO signal nets wired — connect its signal pins to matching GPIO/signal nets."
                    )

            tag_u = f"{ref} {val}".upper()
            if any(k in tag_u for k in ("BEC", "5V_IN", "PWR_IN", "POWER_IN")) or fp in ("terminal_2pin", "screw_2pin", "power_2pin"):
                if any(n.lower() in ("5v", "+5v", "vin", "vcc") for n in valid_connected.values()):
                    has_dedicated_5v_in = True
            if "ESC" in tag_u and any(n.lower() in ("5v", "+5v", "vcc") for n in valid_connected.values()):
                esc_5v_refs.append(ref)

        # Multi-BEC short prevention
        if len(esc_5v_refs) >= 2:
            issues.append(
                f"Multi-BEC 5V conflict: {len(esc_5v_refs)} ESC headers ({', '.join(esc_5v_refs)}) are all tied to the 5V rail. "
                f"Only ONE power source should feed 5V (either a dedicated 5V_BEC_IN terminal or a single ESC); "
                f"leave the 5V pin unconnected on all other ESC headers so BEC regulators do not fight."
            )
        elif has_dedicated_5v_in and len(esc_5v_refs) >= 1:
            issues.append(
                f"BEC backfeed risk: Dedicated 5V power input exists alongside ESC 5V connection on {', '.join(esc_5v_refs)}. "
                f"Leave ESC pin 2 (5V) unconnected when using a dedicated 5V BEC input terminal."
            )

        # Dangling 1-pin net check
        dangling = sorted(n for n, eps in net_endpoints.items() if len(eps) < 2)
        if dangling:
            sample = ", ".join(f"{n} ({net_endpoints[n][0][0]}.pin{net_endpoints[n][0][3]})" for n in dangling[:12])
            issues.append(
                f"{len(dangling)} dangling 1-pin net(s) found: {sample}. "
                f"Every net MUST appear with the EXACT same name on at least 2 pins, or be removed if unused."
            )

        # Pass 2: 3.3V ESP32 signal guard + standard KY-023 joystick pinout + always-on power LED check
        if esp32_refs:
            analog_3v3_keywords = ("VRX", "VRY", "JOY", "POT", "ADC", "ANALOG", "NTC", "MPU", "GY-521", "BMP", "BME", "OLED", "NRF24", "SSD1306")
            five_v_ok_modules = ("ELRS", "CRSF", "GPS", "ESC", "SERVO", "RELAY", "BUZZ", "BEC", "REG", "7805", "STEP", "MOTOR")

            for ref, val, fp, c_nets in parsed_comps:
                if ref in esp32_refs:
                    continue
                tag_u = f"{ref} {val}".upper()
                esp_sig_nets = [
                    n for n in c_nets.values()
                    if n.lower() not in power_names and any(ep[0] in esp32_refs for ep in net_endpoints.get(n, []))
                ]
                powered_by_5v = any(n.lower() in five_v_names for n in c_nets.values())
                is_analog_or_3v3 = (
                    any(k in tag_u for k in analog_3v3_keywords)
                    or any(any(k in n.upper() for k in ("VRX", "VRY", "JOY", "POT", "ADC", "ANALOG", "_X", "_Y")) for n in esp_sig_nets)
                )
                is_5v_ok = any(k in tag_u for k in five_v_ok_modules)

                if powered_by_5v and esp_sig_nets and is_analog_or_3v3 and not is_5v_ok:
                    issues.append(
                        f"{ref} ({val or fp}) feeds 3.3V/analog signals ({', '.join(esp_sig_nets[:3])}) straight into ESP32 "
                        f"but is powered from 5V — ESP32 inputs are 3.3V max! Power {ref} from '3V3' instead of '5V'."
                    )

                # Standard 5-pin PS2 joystick (KY-023): 1=GND, 2=3V3, 3=VRX, 4=VRY, 5=SW (GPIO or omitted)
                is_5pin_joy = fp == "header_1x5" and (
                    "JOY" in tag_u
                    or any(any(k in n.upper() for k in ("VRX", "VRY", "JOY", "_X", "_Y")) for n in c_nets.values())
                )
                if is_5pin_joy:
                    p1 = c_nets.get("1", "").lower()
                    p2 = c_nets.get("2", "").lower()
                    p5 = c_nets.get("5", "").lower()
                    if p1 in ("5v", "+5v", "3v3", "3.3v", "+3v3", "vcc", "vin") and p2 in ("gnd", "agnd", "dgnd"):
                        issues.append(
                            f"{ref} (5-pin PS2 joystick) has reversed power pins (Pin 1='{c_nets.get('1')}', Pin 2='{c_nets.get('2')}'). "
                            f"Use standard KY-023 pinout: Pin 1=GND, Pin 2=3V3, Pin 3=VRX, Pin 4=VRY, Pin 5=SW (safe GPIO or omit)."
                        )
                    if p5 in power_names:
                        issues.append(
                            f"{ref} pin 5 (joystick SW click button) is shorted to '{c_nets.get('5')}'. "
                            f"Wire Pin 5 to a safe ESP32 GPIO (e.g. D18/D19) or omit Pin 5 from nets."
                        )

        # Always-on power LED check (must connect to 3V3/5V rail -> resistor -> LED -> GND, not a GPIO)
        goal_low = (goal or "").lower()
        wants_power_led = (
            ("power led" in goal_low or "pwr led" in goal_low)
            and "status led" not in goal_low
            and "gpio led" not in goal_low
        )
        led_comps = [item for item in parsed_comps if item[2] in ("led", "led_tht")]
        res_by_ref = {ref: c_nets for ref, _v, fp, c_nets in parsed_comps if fp in ("resistor", "resistor_tht", "r_tht")}

        for ref, val, _fp, c_nets in led_comps:
            tag_u = f"{ref} {val}".upper()
            is_pwr_led = ("PWR" in tag_u or "POWER" in tag_u) or (wants_power_led and len(led_comps) == 1)
            if not is_pwr_led or not esp32_refs:
                continue
            for net_name in c_nets.values():
                if net_name.lower() in power_names:
                    continue
                peers = [ep for ep in net_endpoints.get(net_name, []) if ep[0] != ref]
                if any(ep[0] in esp32_refs for ep in peers):
                    issues.append(
                        f"Power LED {ref} is connected to ESP32 GPIO net '{net_name}' instead of a power rail. "
                        f"Wire an always-on power LED directly across '3V3' (or '5V') -> resistor -> {ref} -> 'GND'."
                    )
                    break
                for ep in peers:
                    r_ref = ep[0]
                    if r_ref in res_by_ref:
                        other_nets = [rn for rn in res_by_ref[r_ref].values() if rn != net_name]
                        for onet in other_nets:
                            if onet.lower() not in power_names and any(oe[0] in esp32_refs for oe in net_endpoints.get(onet, [])):
                                issues.append(
                                    f"Power LED {ref} (via {r_ref}) is wired to ESP32 GPIO net '{onet}' instead of a power rail. "
                                    f"Wire an always-on power LED directly from '3V3' (or '5V') -> {r_ref} -> {ref} -> 'GND'."
                                )
                                break

        # Pass 3: ESP32-specific pin safety enforcement (restricted pins allowed ONLY for intentional use cases)
        for comp in comps:
            ref = str(comp.get("ref") or "U1").strip()
            fp = str(comp.get("footprint") or "").strip().lower()
            if not fp.startswith("esp32"):
                continue
            pin_map = ESP32_38PIN_TO_GPIO if "38" in fp else ESP32_30PIN_TO_GPIO
            nets = _clean_nets_map(comp.get("nets"))

            for pnum, net_name in nets.items():
                gpio = pin_map.get(pnum, "")
                if not gpio or gpio in ("EN", "GND", "VIN", "3V3", "5V"):
                    continue
                net_u = net_name.upper()
                peers = [ep for ep in net_endpoints.get(net_name, []) if ep[0] != ref]
                peer_fps = {ep[1] for ep in peers}
                peer_tags = " ".join(f"{ep[0]} {ep[2]}" for ep in peers).upper()

                if gpio in ESP32_SPI_FLASH_BUS:
                    is_flash_prog = any(
                        k in net_u or k in peer_tags
                        for k in ("FLASH_PROG", "FLASH_DBG", "SPI_TEST", "FLASH_TEST")
                    )
                    is_ext_mem_bus = is_flash_prog or any(
                        k in net_u or k in peer_tags
                        for k in ("FLASH", "PSRAM", "QSPI", "EXT_MEM", "SPI_MEM", "SD0", "SD1", "SD2", "SD3")
                    )
                    if gpio == "11" and not is_flash_prog:
                        issues.append(
                            f"{ref} pin {pnum} (GPIO11 / Flash CS) is reserved strictly for direct flash programming/test headers "
                            f"(net '{net_name}'). A second SPI Flash/PSRAM chip must use its own separate CS pin; normal parts must use a safe GPIO."
                        )
                    elif gpio != "11" and not is_ext_mem_bus:
                        issues.append(
                            f"{ref} pin {pnum} (GPIO{gpio} / SPI0-SPI1 Flash Bus) is reserved strictly for shared external SPI Flash/PSRAM "
                            f"or direct flash programming/test headers — not for '{net_name}'. Move '{net_name}' to a safe GPIO."
                        )
                    continue

                is_motor_or_esc = any(k in net_u or k in peer_tags for k in ("PWM", "ESC", "MOTOR", "RELAY", "BUZZ", "SERVO"))
                is_led = ("led_tht" in peer_fps or "LED" in net_u or "LED" in peer_tags) and not is_motor_or_esc
                is_output = is_motor_or_esc or is_led or any(k in net_u for k in ("TX", "MOSI", "SCK", "CLK", "SCL", "CS"))
                is_analog = (
                    any(k in net_u for k in ("VRX", "VRY", "JOY", "ADC", "POT", "ANALOG", "VBAT_SENSE", "NTC", "_X", "_Y"))
                    and not net_u.endswith("_SW")
                    and "BTN" not in net_u
                )
                is_button = ("button_tht" in peer_fps or "switch_tht" in peer_fps or "BTN" in net_u or net_u.endswith("_SW"))
                is_boot_btn = is_button and ("BOOT" in net_u or "BOOT" in peer_tags or "FLASH" in net_u)
                is_usb_dbg = any(k in net_u or k in peer_tags for k in ("USB", "UART0", "DEBUG", "DBG", "PROG", "FTDI"))

                if gpio in ESP32_STRAPPING_HIGH_RISK:
                    if gpio == "0" and is_boot_btn:
                        pass  # Intentional BOOT/flash button use case
                    elif gpio == "2" and is_led:
                        pass  # Intentional status LED use case
                    else:
                        issues.append(
                            f"{ref} pin {pnum} (GPIO{gpio}) is a boot-critical strapping pin (net '{net_name}'). "
                            f"Reserve GPIO0 for BOOT buttons, GPIO2 for status LEDs, and avoid GPIO12 for ESCs/pull-ups; "
                            f"move '{net_name}' to a safe GPIO (e.g. D25, D26, D27, D13, D18, D19, D23, D32, D33, D4)."
                        )
                elif is_motor_or_esc and gpio in ESP32_BOOT_GLITCH:
                    issues.append(
                        f"{ref} pin {pnum} (GPIO{gpio}) glitches/pulses at boot and must NOT drive ESC/motor/relay net '{net_name}'. "
                        f"Use clean GPIOs like D25, D26, D27, D13, D18, D19, D23, D32, D33."
                    )

                if gpio in ESP32_UART0 and not is_usb_dbg:
                    issues.append(
                        f"{ref} pin {pnum} (GPIO{gpio} / UART0 USB serial) is reserved for USB programming/debug headers (net '{net_name}'). "
                        f"Use UART2 (pin 21=RX2/D16, pin 22=TX2/D17) or another safe GPIO instead."
                    )

                if gpio in ESP32_INPUT_ONLY:
                    if is_output:
                        issues.append(
                            f"{ref} pin {pnum} (GPIO{gpio}) is INPUT-ONLY and cannot drive output net '{net_name}'. Move to an output-capable GPIO."
                        )
                    elif is_button:
                        issues.append(
                            f"{ref} pin {pnum} (GPIO{gpio}) has NO internal pull-up resistor for button net '{net_name}'. "
                            f"Move button '{net_name}' to a GPIO with internal pull-up (e.g. D25, D26, D27, D13, D18, D19, D23, D32, D33)."
                        )

                if is_analog and gpio in ESP32_ADC2:
                    issues.append(
                        f"{ref} pin {pnum} (GPIO{gpio}) is an ADC2 pin and fails when Wi-Fi/ESP-NOW is active (analog net '{net_name}'). "
                        f"Move analog input '{net_name}' to an ADC1 pin (VP/36, VN/39, D34, D35, D32, D33)."
                    )

        return issues

    def _find_dangling_nets_in_layout(self, layout: dict) -> list:
        counts = {}
        for comp in layout["components"]:
            for p in comp["geom"]["pads"]:
                n = comp["nets"].get(p["num"], "")
                if n:
                    counts[n] = counts.get(n, 0) + 1
        return sorted(n for n, c in counts.items() if c < 2)

    def _generate_board_blueprint(self, goal: str, width_mm: float = 0, height_mm: float = 0) -> dict:
        system_instruction = (
            "You are an expert PCB Design Engineer outputting a clean JSON circuit & placement blueprint for KiCad 10.\n"
            "Return ONLY valid JSON with this exact schema:\n"
            "{\n"
            '  "board_width_mm": 70,\n'
            '  "board_height_mm": 50,\n'
            '  "mounting_holes": true,\n'
            '  "components": [\n'
            "    {\n"
            '      "ref": "U1",\n'
            '      "value": "ESP32_30PIN",\n'
            '      "footprint": "esp32_30pin",\n'
            '      "x_mm": 8,\n'
            '      "y_mm": 8,\n'
            '      "rotation": 90,\n'
            '      "pin_names": {"1": "EN", "2": "VP"},\n'
            '      "nets": {"14": "GND", "16": "3V3", "4": "JOY1_X", "5": "JOY1_Y"}\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "ALLOWED FOOTPRINT NAMES (use ONLY these exact strings):\n"
            "- esp32_30pin (25.4mm wide 30-pin DevKit: pins 1-15 left [1=EN,2=VP/GPIO36,3=VN/GPIO39,4=D34,5=D35,6=D32,7=D33,8=D25,9=D26,10=D27,11=D14,12=D12,13=D13,14=GND,15=VIN], pins 16-30 right [16=3V3,17=GND,18=D15,19=D2,20=D4,21=RX2/D16,22=TX2/D17,23=D5,24=D18,25=D19,26=D21,27=RX0/D3,28=TX0/D1,29=D22,30=D23])\n"
            "- esp32_30pin_narrow (22.86mm narrow 9-hole 30-pin DevKit — same pinout, use ONLY if user requests narrow 30-pin)\n"
            "- esp32_38pin\n"
            "- header_1x2, header_1x3, header_1x4, header_1x5, header_1x6, header_1x8, header_1x10 (up to header_1x24)\n"
            "- header_2x3, header_2x4, header_2x5 (up to header_2x20)\n"
            "- resistor_tht, capacitor_tht, led_tht, diode_tht, button_tht\n"
            "- terminal_2pin, terminal_3pin, to220, dip_8, dip_14, dip_16\n\n"
            "CRITICAL HARDWARE & WIRING RULES (STRICTLY VALIDATED BY CODE):\n"
            "1. ZERO DANGLING NETS & NO FAKE 'NC' NETS: Every single net name MUST appear identically on at least 2 pins. NEVER leave unused labels on U1, and NEVER write 'NC', 'NONE', or 'UNCONNECTED' in 'nets' — simply omit unconnected pins from 'nets'.\n"
            "2. WIRE EVERY PERIPHERAL COMPLETELY: Every 2-pin part must wire BOTH pins 1 & 2. Every joystick/sensor header must wire power, GND, and signal pins.\n"
            "3. ESP32 3.3V SIGNAL PROTECTION & STANDARD MODULE PINOUTS (MANDATORY):\n"
            "   - ALL ESP32 pins are 3.3V MAX. Power all analog joysticks, potentiometers, MPU6050/BMP280/OLED/NRF24 sensors from '3V3' — NEVER '5V'.\n"
            "   - Standard 5-pin PS2 joystick (KY-023) pinout: Pin 1='GND', Pin 2='3V3', Pin 3='JOYx_X', Pin 4='JOYx_Y', Pin 5='JOYx_SW' (wire Pin 5 to a safe ESP32 GPIO or omit Pin 5 from 'nets'; NEVER tie Pin 5 to GND/5V or 'NC').\n"
            "   - Standard 8-pin MPU6050 (GY-521) pinout: Pin 1='3V3', Pin 2='GND', Pin 3='SCL', Pin 4='SDA'.\n"
            "   - ALWAYS-ON POWER LED: When asked for a 'power LED', wire it directly across the power rail ('3V3' or '5V') -> current-limiting resistor -> LED anode -> LED cathode -> 'GND' (NOT to an ESP32 GPIO pin).\n"
            "4. ESP32 PIN SAFETY & INTENTIONAL USE CASES (MANDATORY):\n"
            "   - SPI FLASH BUS PINS GPIO6-11 (38-pin): Reserve GPIO6(CLK), GPIO7(SD0), GPIO8(SD1), GPIO9(SD2), GPIO10(SD3) STRICTLY for shared external SPI Flash/PSRAM expansion or direct flash programming/test headers; reserve GPIO11(Flash CS) STRICTLY for direct flash programming/test headers. Never attach ESCs, buttons, LEDs, joysticks, I2C, or UART here.\n"
            "   - BOOT STRAPPING PINS: Reserve GPIO0 for BOOT buttons only, GPIO2 for status LEDs only, and avoid GPIO12 (pin 12) for ESCs, pull-ups, or general I/O.\n"
            "   - BOOT-GLITCH PINS: Never use GPIO5 (pin 23), GPIO14 (pin 11), or GPIO15 (pin 18) for ESCs, motors, or relays.\n"
            "   - USB SERIAL UART0 (pin 27=RX0, pin 28=TX0): Reserve for USB programming/debug headers only; use UART2 (pin 21=RX2, pin 22=TX2) for receivers/GPS.\n"
            "   - INPUT-ONLY PINS (2=VP/36, 3=VN/39, 4=D34, 5=D35): Cannot drive outputs/PWM/LEDs and have NO internal pull-ups — use strictly for analog ADC1 inputs (joysticks/sensors).\n"
            "   - ANALOG + WI-FI RULE: Connect ALL analog inputs (VRX, VRY, POT, battery sense) ONLY to ADC1 pins (2=VP, 3=VN, 4=D34, 5=D35, 6=D32, 7=D33), NEVER ADC2.\n"
            "   - SAFEST EVERYDAY DIGITAL/PWM/BUTTON PINS: D25(8), D26(9), D27(10), D13(13), D4(20), RX2(21), TX2(22), D18(24), D19(25), D21(26), D22(29), D23(30), D32(6), D33(7).\n"
            "5. MULTI-BEC ESC SAFETY: Never tie multiple ESC 5V BEC pins together. If a dedicated 5V_BEC_IN terminal exists, omit pin 2 (5V) on ALL ESC headers (connect only SIG + GND). Otherwise connect 5V on ONLY ONE ESC.\n"
            "6. Keep x_mm and y_mm >= 8mm from edges and space components cleanly. For landscape boards (width > height), rotation=90 lays ESP32 horizontally."
        )
        size_hint = ""
        if width_mm > 0 and height_mm > 0:
            size_hint = f"\nUse board_width_mm={width_mm} and board_height_mm={height_mm} (increase slightly ONLY if components physically cannot fit)."

        prompt = f"Design a complete, hardware-safe, fully wired PCB blueprint for:\n{goal}{size_hint}\nReturn ONLY raw JSON."
        blueprint = self._query_llm_json(prompt, system_instruction)

        for _attempt in range(2):
            issues = self._validate_blueprint(blueprint, goal=goal)
            if not issues:
                break
            if self.senses:
                self.senses.speak(f"Detected {len(issues)} hardware/wiring issue(s) in AI blueprint; repairing...")
            repair_prompt = (
                f"Fix ALL hardware and wiring errors in this PCB blueprint JSON for goal: {goal}{size_hint}\n\n"
                f"CURRENT BROKEN JSON:\n{json.dumps(blueprint, indent=2)}\n\n"
                f"VALIDATION ERRORS TO FIX:\n- " + "\n- ".join(issues) + "\n\n"
                f"Return ONLY the corrected raw JSON obeying every ESP32 pin safety, 3.3V analog, KY-023 pinout, "
                f"always-on power LED, BEC isolation, and zero-dangling-net rule (omit unused pins instead of 'NC')."
            )
            try:
                candidate = self._query_llm_json(repair_prompt, system_instruction)
                if len(self._validate_blueprint(candidate, goal=goal)) <= len(issues):
                    blueprint = candidate
            except Exception:
                break

        return blueprint

    # ==========================================================
    # COLLISION-FREE PLACEMENT + 2-LAYER GRID AUTOROUTER
    # ==========================================================
    def _layout_components(self, blueprint: dict, forced_w: float = 0, forced_h: float = 0):
        w = float(forced_w or blueprint.get("board_width_mm") or 70.0)
        h = float(forced_h or blueprint.get("board_height_mm") or 50.0)
        w = max(25.0, min(_snap(w, ROUTE_GRID_MM), 250.0))
        h = max(25.0, min(_snap(h, ROUTE_GRID_MM), 250.0))
        mounting_holes = bool(blueprint.get("mounting_holes", True))

        x0, y0 = 100.0, 80.0
        hole_offsets = [(4.0, 4.0), (w - 4.0, 4.0), (4.0, h - 4.0), (w - 4.0, h - 4.0)] if mounting_holes else []
        hole_keepouts = [(x0 + hx - 3.6, y0 + hy - 3.6, x0 + hx + 3.6, y0 + hy + 3.6) for hx, hy in hole_offsets]

        placed = []
        occupied_boxes = list(hole_keepouts)

        def boxes_overlap(a, b, pad_gap=2.2):
            return not (a[2] + pad_gap <= b[0] or a[0] >= b[2] + pad_gap or a[3] + pad_gap <= b[1] or a[1] >= b[3] + pad_gap)

        def try_place(geom, req_rx, req_ry, board_w, board_h):
            side_margin = 5.08
            top_margin = 7.62  # Keeps top title silkscreen clear of components
            bot_margin = 5.08
            bx0, by0, bx1, by1 = geom["bbox"]
            cand_list = [(_snap(req_rx, GRID_MM), _snap(req_ry, GRID_MM))]
            max_rx = board_w - side_margin - geom["width"]
            max_ry = board_h - bot_margin - geom["height"]
            if max_rx < side_margin or max_ry < top_margin:
                return None

            gy_vals = []
            cy = top_margin
            while cy <= max_ry + 0.01:
                gy_vals.append(_snap(cy, GRID_MM))
                cy += GRID_MM
            gx_vals = []
            cx = side_margin
            while cx <= max_rx + 0.01:
                gx_vals.append(_snap(cx, GRID_MM))
                cx += GRID_MM

            grid_cands = []
            for gx in gx_vals:
                for gy in gy_vals:
                    dist = (gx - req_rx) ** 2 + (gy - req_ry) ** 2
                    grid_cands.append((dist, gx, gy))
            grid_cands.sort(key=lambda t: t[0])
            cand_list.extend([(gx, gy) for _, gx, gy in grid_cands])

            for rx, ry in cand_list:
                if rx < side_margin - 0.1 or ry < top_margin - 0.1:
                    continue
                if rx + geom["width"] > board_w - side_margin + 0.1 or ry + geom["height"] > board_h - bot_margin + 0.1:
                    continue
                wx, wy = round(x0 + rx, 3), round(y0 + ry, 3)
                box = (wx + bx0, wy + by0, wx + bx1, wy + by1)
                if not any(boxes_overlap(box, occ) for occ in occupied_boxes):
                    return wx, wy, box
            return None

        raw_comps = list(blueprint.get("components") or [])
        prepared = []
        for idx, comp in enumerate(raw_comps):
            fp = str(comp.get("footprint") or "header_1x2").strip().lower()
            rot = int(comp.get("rotation") or 0)
            geom = self._build_footprint_geometry(fp, rot)
            prepared.append((geom["width"] * geom["height"], idx, comp, geom))
        prepared.sort(key=lambda item: item[0], reverse=True)

        for _area, idx, comp, geom in prepared:
            req_rx = float(comp.get("x_mm") or 8.0)
            req_ry = float(comp.get("y_mm") or 8.0)
            spot = try_place(geom, req_rx, req_ry, w, h)
            if spot is None:
                w = _snap(max(w + 15.24, geom["width"] + 15.24), ROUTE_GRID_MM)
                h = _snap(max(h + 12.70, geom["height"] + 15.24), ROUTE_GRID_MM)
                hole_offsets = [(4.0, 4.0), (w - 4.0, 4.0), (4.0, h - 4.0), (w - 4.0, h - 4.0)] if mounting_holes else []
                spot = try_place(geom, req_rx, req_ry, w, h)
            if spot is None:
                wx, wy = round(x0 + 6.35, 3), round(y0 + 7.62, 3)
                bx0, by0, bx1, by1 = geom["bbox"]
                box = (wx + bx0, wy + by0, wx + bx1, wy + by1)
            else:
                wx, wy, box = spot

            occupied_boxes.append(box)
            nets_map = _clean_nets_map(comp.get("nets"))
            pin_names = {str(k): str(v).strip() for k, v in (comp.get("pin_names") or {}).items()}
            placed.append({
                "idx": idx,
                "ref": str(comp.get("ref") or f"U{idx + 1}").strip(),
                "value": str(comp.get("value") or comp.get("footprint") or "PART").strip(),
                "footprint": str(comp.get("footprint") or "header_1x2").strip().lower(),
                "x": wx,
                "y": wy,
                "geom": geom,
                "nets": nets_map,
                "pin_names": pin_names,
            })

        placed.sort(key=lambda c: c["idx"])
        return {
            "x0": x0,
            "y0": y0,
            "width": w,
            "height": h,
            "hole_offsets": hole_offsets,
            "components": placed,
        }

    def _route_board(self, layout: dict, net_name_to_id: dict):
        x0, y0 = layout["x0"], layout["y0"]
        w, h = layout["width"], layout["height"]
        x1, y1 = x0 + w, y0 + h
        nx = int(round(w / ROUTE_GRID_MM)) + 1
        ny = int(round(h / ROUTE_GRID_MM)) + 1

        def to_grid(wx, wy):
            return int(round((wx - x0) / ROUTE_GRID_MM)), int(round((wy - y0) / ROUTE_GRID_MM))

        def to_world(gx, gy):
            return round(x0 + gx * ROUTE_GRID_MM, 3), round(y0 + gy * ROUTE_GRID_MM, 3)

        occ = [{}, {}]
        pad_cells = {}
        large_pad_guard = {}
        hard_blocked = set()
        all_world_pads = []

        for gx in range(nx):
            hard_blocked.add((gx, 0))
            hard_blocked.add((gx, ny - 1))
        for gy in range(ny):
            hard_blocked.add((0, gy))
            hard_blocked.add((nx - 1, gy))

        world_holes = [(x0 + hx, y0 + hy) for hx, hy in layout["hole_offsets"]]
        for hcx, hcy in world_holes:
            for gx in range(nx):
                for gy in range(ny):
                    wx, wy = to_world(gx, gy)
                    if math.hypot(wx - hcx, wy - hcy) <= 2.9:
                        hard_blocked.add((gx, gy))

        net_pads = {}
        for comp in layout["components"]:
            for p in comp["geom"]["pads"]:
                wx = round(comp["x"] + p["lx"], 3)
                wy = round(comp["y"] + p["ly"], 3)
                gx, gy = to_grid(wx, wy)
                net_name = comp["nets"].get(p["num"], "")
                nid = net_name_to_id.get(net_name, 0)
                pad_cells[(gx, gy)] = nid
                occ[0][(gx, gy)] = nid if nid else -1
                occ[1][(gx, gy)] = nid if nid else -1
                eff_r = (p["size"] / 2.0) * (1.4142 if p["shape"] == "rect" else 1.0)
                all_world_pads.append((wx, wy, eff_r, nid))
                if p.get("large"):
                    guard_val = nid if nid else -1
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            if dx == 0 and dy == 0:
                                continue
                            cell = (gx + dx, gy + dy)
                            prev_val = large_pad_guard.get(cell)
                            if prev_val is None:
                                large_pad_guard[cell] = guard_val
                            elif prev_val != guard_val:
                                large_pad_guard[cell] = -1
                if nid > 0:
                    net_pads.setdefault(nid, []).append((gx, gy, wx, wy))

        def can_via(gx, gy, nid):
            if (gx, gy) in hard_blocked or (gx, gy) in pad_cells or (gx, gy) in large_pad_guard:
                return False
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (gx + dx, gy + dy)
                if nb in pad_cells or nb in hard_blocked:
                    return False
                if nb in large_pad_guard and large_pad_guard[nb] != nid:
                    return False
            for lay in (0, 1):
                cur = occ[lay].get((gx, gy))
                if cur is not None and cur != nid:
                    return False
            return True

        def can_enter(gx, gy, lay, nid):
            if gx <= 0 or gx >= nx - 1 or gy <= 0 or gy >= ny - 1:
                return False
            if (gx, gy) in hard_blocked:
                return False
            if (gx, gy) in large_pad_guard and large_pad_guard[(gx, gy)] != nid:
                return False
            cur = occ[lay].get((gx, gy))
            if cur is not None and cur != nid:
                return False
            return True

        def route_pair(start_xy, goal_xy, nid):
            sx, sy = start_xy
            tx, ty = goal_xy
            if (sx, sy) == (tx, ty):
                return []

            pq = []
            best_g = {}
            parent = {}
            for start_layer in (0, 1):
                st = (sx, sy, start_layer)
                h_val = abs(tx - sx) + abs(ty - sy)
                heapq.heappush(pq, (h_val, 0.0, st))
                best_g[st] = 0.0

            expansions = 0
            max_exp = 20000
            found_state = None

            while pq and expansions < max_exp:
                _f, g, state = heapq.heappop(pq)
                if g > best_g.get(state, 1e9) + 1e-6:
                    continue
                gx, gy, lay = state
                if gx == tx and gy == ty:
                    found_state = state
                    break
                expansions += 1

                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx_c, ny_c = gx + dx, gy + dy
                    if not can_enter(nx_c, ny_c, lay, nid):
                        continue
                    preferred = (lay == 0 and dy == 0) or (lay == 1 and dx == 0)
                    step_cost = 1.0 if preferred else 1.45
                    if occ[lay].get((nx_c, ny_c)) == nid:
                        step_cost *= 0.6
                    nxt = (nx_c, ny_c, lay)
                    ng = g + step_cost
                    if ng < best_g.get(nxt, 1e9):
                        best_g[nxt] = ng
                        parent[nxt] = state
                        heapq.heappush(pq, (ng + abs(tx - nx_c) + abs(ty - ny_c), ng, nxt))

                other_lay = 1 - lay
                if can_via(gx, gy, nid):
                    nxt = (gx, gy, other_lay)
                    ng = g + 5.5
                    if ng < best_g.get(nxt, 1e9):
                        best_g[nxt] = ng
                        parent[nxt] = state
                        heapq.heappush(pq, (ng + abs(tx - gx) + abs(ty - gy), ng, nxt))

            if not found_state:
                return None

            path = []
            cur = found_state
            while cur in parent:
                path.append(cur)
                cur = parent[cur]
            path.append(cur)
            path.reverse()
            return path

        def power_segment_width(sx, sy, ex, ey, nid) -> float:
            # Auto-widen power rails to 0.80mm in open space; neck to 0.42mm beside foreign pads/edges
            edge_margin = 0.75
            if min(sx, ex) <= x0 + edge_margin or max(sx, ex) >= x1 - edge_margin:
                return 0.42
            if min(sy, ey) <= y0 + edge_margin or max(sy, ey) >= y1 - edge_margin:
                return 0.42
            for hcx, hcy in world_holes:
                if _seg_dist_to_pt(sx, sy, ex, ey, hcx, hcy) < 2.55:
                    return 0.42
            for px, py, eff_r, pnid in all_world_pads:
                if pnid == nid:
                    continue
                if _seg_dist_to_pt(sx, sy, ex, ey, px, py) < eff_r + 0.68:
                    return 0.42
            return 0.80

        segments = []
        vias = []
        routed_links = 0
        total_links = 0

        id_to_name = {v: k for k, v in net_name_to_id.items()}
        power_keywords = ("gnd", "agnd", "dgnd", "pgnd", "5v", "+5v", "3v3", "3.3v", "+3v3", "vcc", "vin", "vbat", "vdd")
        net_order = sorted(
            [nid for nid, plist in net_pads.items() if len(plist) >= 2],
            key=lambda nid: (1 if id_to_name.get(nid, "").lower() in power_keywords else 0, len(net_pads[nid])),
        )

        for nid in net_order:
            nname = id_to_name.get(nid, "")
            is_power = nname.lower() in power_keywords

            uniq = []
            seen_xy = set()
            for gx, gy, wx, wy in net_pads[nid]:
                if (gx, gy) not in seen_xy:
                    seen_xy.add((gx, gy))
                    uniq.append((gx, gy))
            if len(uniq) < 2:
                continue

            connected = [uniq[0]]
            remaining = list(uniq[1:])
            edges = []
            while remaining:
                best_pair = None
                best_d = 1e9
                for c in connected:
                    for r in remaining:
                        d = abs(c[0] - r[0]) + abs(c[1] - r[1])
                        if d < best_d:
                            best_d = d
                            best_pair = (c, r)
                edges.append(best_pair)
                connected.append(best_pair[1])
                remaining.remove(best_pair[1])

            for p1, p2 in edges:
                total_links += 1
                path = route_pair(p1, p2, nid)
                if not path:
                    continue
                routed_links += 1

                for gx, gy, lay in path:
                    occ[lay][(gx, gy)] = nid

                def emit_seg(a_node, b_node, lay_idx):
                    sx, sy = to_world(a_node[0], a_node[1])
                    ex, ey = to_world(b_node[0], b_node[1])
                    tw = power_segment_width(sx, sy, ex, ey, nid) if is_power else 0.25
                    segments.append((sx, sy, ex, ey, tw, "F.Cu" if lay_idx == 0 else "B.Cu", nid))

                seg_start = path[0]
                prev = path[0]
                curr_dir = None
                for node in path[1:]:
                    if node[2] != prev[2]:
                        if (seg_start[0], seg_start[1]) != (prev[0], prev[1]):
                            emit_seg(seg_start, prev, prev[2])
                        vx, vy = to_world(node[0], node[1])
                        vias.append((vx, vy, nid, is_power))
                        occ[0][(node[0], node[1])] = nid
                        occ[1][(node[0], node[1])] = nid
                        seg_start = node
                        curr_dir = None
                    else:
                        step_dir = (node[0] - prev[0], node[1] - prev[1])
                        if curr_dir is not None and step_dir != curr_dir:
                            emit_seg(seg_start, prev, prev[2])
                            seg_start = prev
                        curr_dir = step_dir
                    prev = node

                if (seg_start[0], seg_start[1]) != (prev[0], prev[1]):
                    emit_seg(seg_start, prev, prev[2])

        return segments, vias, routed_links, total_links

    # ==========================================================
    # GND COPPER POUR + ANTENNA KEEPOUT HELPERS
    # ==========================================================
    def _find_gnd_net(self, net_name_to_id: dict):
        lower_map = {k.lower(): (k, v) for k, v in net_name_to_id.items()}
        for candidate in ("gnd", "agnd", "dgnd", "pgnd"):
            if candidate in lower_map:
                return lower_map[candidate]
        return "", 0

    def _build_gnd_pour_blocks(
        self,
        gnd_name: str,
        gnd_id: int,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        pour_layers=("F.Cu", "B.Cu"),
        inset_mm: float = 0.5,
        clearance_mm: float = 0.3,
        min_thickness_mm: float = 0.25,
        thermal_gap_mm: float = 0.3,
        thermal_bridge_mm: float = 0.35,
    ) -> list:
        safe_gnd = gnd_name.replace('"', "")
        zx0 = round(x0 + inset_mm, 2)
        zy0 = round(y0 + inset_mm, 2)
        zx1 = round(x1 - inset_mm, 2)
        zy1 = round(y1 - inset_mm, 2)
        if zx1 <= zx0 or zy1 <= zy0:
            return []

        blocks = []
        for layer in pour_layers:
            if layer not in ("F.Cu", "B.Cu"):
                continue
            blocks.append(
                f'  (zone\n'
                f'    (net {gnd_id})\n'
                f'    (net_name "{safe_gnd}")\n'
                f'    (layer "{layer}")\n'
                f'    (uuid "{uuid.uuid4()}")\n'
                f'    (hatch edge 0.5)\n'
                f'    (connect_pads\n'
                f'      (clearance {clearance_mm:.2f})\n'
                f'    )\n'
                f'    (min_thickness {min_thickness_mm:.2f})\n'
                f'    (filled_areas_thickness no)\n'
                f'    (fill\n'
                f'      (thermal_gap {thermal_gap_mm:.2f})\n'
                f'      (thermal_bridge_width {thermal_bridge_mm:.2f})\n'
                f'    )\n'
                f'    (polygon\n'
                f'      (pts\n'
                f'        (xy {zx0:.2f} {zy0:.2f})\n'
                f'        (xy {zx1:.2f} {zy0:.2f})\n'
                f'        (xy {zx1:.2f} {zy1:.2f})\n'
                f'        (xy {zx0:.2f} {zy1:.2f})\n'
                f'      )\n'
                f'    )\n'
                f'  )'
            )
        return blocks

    def _build_antenna_keepout_blocks(self, layout: dict) -> list:
        blocks = []
        for comp in layout["components"]:
            for kx1, ky1, kx2, ky2 in comp["geom"].get("keepout_rects") or []:
                wx1 = round(comp["x"] + kx1, 2)
                wy1 = round(comp["y"] + ky1, 2)
                wx2 = round(comp["x"] + kx2, 2)
                wy2 = round(comp["y"] + ky2, 2)
                for layer in ("F.Cu", "B.Cu"):
                    blocks.append(
                        f'  (zone\n'
                        f'    (net 0)\n'
                        f'    (net_name "")\n'
                        f'    (layer "{layer}")\n'
                        f'    (uuid "{uuid.uuid4()}")\n'
                        f'    (hatch edge 0.5)\n'
                        f'    (connect_pads\n'
                        f'      (clearance 0)\n'
                        f'    )\n'
                        f'    (min_thickness 0.25)\n'
                        f'    (keepout\n'
                        f'      (tracks allowed)\n'
                        f'      (vias allowed)\n'
                        f'      (pads allowed)\n'
                        f'      (copperpour not_allowed)\n'
                        f'      (footprints allowed)\n'
                        f'    )\n'
                        f'    (fill\n'
                        f'      (thermal_gap 0.5)\n'
                        f'      (thermal_bridge_width 0.5)\n'
                        f'    )\n'
                        f'    (polygon\n'
                        f'      (pts\n'
                        f'        (xy {wx1:.2f} {wy1:.2f})\n'
                        f'        (xy {wx2:.2f} {wy1:.2f})\n'
                        f'        (xy {wx2:.2f} {wy2:.2f})\n'
                        f'        (xy {wx1:.2f} {wy2:.2f})\n'
                        f'      )\n'
                        f'    )\n'
                        f'  )'
                    )
        return blocks

    def _fill_zones_with_kicad(self, pcb_path: str):
        if not self.kicad_python:
            return False, 0, "KiCad bundled python.exe not found (open PCB in KiCad and press B to fill zones)."

        fill_script = (
            "import sys, pcbnew\n"
            "path = sys.argv[1]\n"
            "board = pcbnew.LoadBoard(path)\n"
            "filler = pcbnew.ZONE_FILLER(board)\n"
            "filler.Fill(board.Zones())\n"
            "pcbnew.SaveBoard(path, board)\n"
        )
        try:
            res = subprocess.run(
                [self.kicad_python, "-c", fill_script, pcb_path],
                cwd=os.path.dirname(pcb_path),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return False, 0, "Zone filler timed out after 60s."
        except Exception as e:
            return False, 0, f"Zone filler launch error: {e}"

        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()
            last_line = detail.splitlines()[-1] if detail else f"exit code {res.returncode}"
            return False, 0, f"Zone filler failed ({last_line}) — open PCB in KiCad and press B to fill."

        try:
            with open(pcb_path, "r", encoding="utf-8") as f:
                content = f.read()
            poly_count = content.count("(filled_polygon")
        except Exception as e:
            return False, 0, f"Could not verify filled zone polygons: {e}"

        if poly_count > 0:
            return True, poly_count, f"filled {poly_count} copper polygon(s)"
        return False, 0, "Zone filler ran, but no filled_polygon data was written (press B in KiCad to inspect)."

    # ==========================================================
    # COLLISION-FREE SILKSCREEN LABEL PLACEMENT
    # ==========================================================
    def _pick_ref_label_pos(self, comp: dict, layout: dict, title_box, placed_label_boxes: list):
        g = comp["geom"]
        bx0, by0, bx1, by1 = g["bbox"]
        if comp["footprint"].startswith("esp32"):
            return round((bx0 + bx1) / 2.0, 2), round((by0 + by1) / 2.0, 2)

        x0, y0 = layout["x0"], layout["y0"]
        x1, y1 = x0 + layout["width"], y0 + layout["height"]
        tw = max(1.8, len(comp["ref"]) * 0.85)
        th = 1.15

        candidates = [
            ((bx0 + bx1) / 2.0, by0 - 1.55),            # top
            ((bx0 + bx1) / 2.0, by1 + 1.55),            # bottom
            (bx0 - tw / 2.0 - 0.8, (by0 + by1) / 2.0),  # left
            (bx1 + tw / 2.0 + 0.8, (by0 + by1) / 2.0),  # right
        ]

        obstacles = [title_box] + list(placed_label_boxes)
        for hx, hy in layout["hole_offsets"]:
            obstacles.append((x0 + hx - 3.2, y0 + hy - 3.2, x0 + hx + 3.2, y0 + hy + 3.2))
        for other in layout["components"]:
            if other["idx"] == comp["idx"]:
                continue
            ob = other["geom"]["bbox"]
            obstacles.append((
                other["x"] + ob[0] - 0.4,
                other["y"] + ob[1] - 0.4,
                other["x"] + ob[2] + 0.4,
                other["y"] + ob[3] + 0.4,
            ))

        def overlaps(a, b):
            return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])

        for lx, ly in candidates:
            wx, wy = comp["x"] + lx, comp["y"] + ly
            lbox = (wx - tw / 2.0, wy - th / 2.0, wx + tw / 2.0, wy + th / 2.0)
            if lbox[0] < x0 + 1.2 or lbox[2] > x1 - 1.2 or lbox[1] < y0 + 1.2 or lbox[3] > y1 - 1.2:
                continue
            if not any(overlaps(lbox, obs) for obs in obstacles):
                placed_label_boxes.append(lbox)
                return round(lx, 2), round(ly, 2)

        fx, fy = candidates[0]
        placed_label_boxes.append((
            comp["x"] + fx - tw / 2.0,
            comp["y"] + fy - th / 2.0,
            comp["x"] + fx + tw / 2.0,
            comp["y"] + fy + th / 2.0,
        ))
        return round(fx, 2), round(fy, 2)

    # ==========================================================
    # KICAD 10 FILE WRITERS (.kicad_pro, .kicad_sch, .kicad_pcb)
    # ==========================================================
    def _write_kicad_project_files(
        self,
        slug: str,
        proj_dir: str,
        layout: dict,
        net_name_to_id: dict,
        segments: list,
        vias: list,
        add_gnd_pour: bool = True,
        pour_layers=("F.Cu", "B.Cu"),
    ):
        pro_path = os.path.join(proj_dir, f"{slug}.kicad_pro")
        sch_path = os.path.join(proj_dir, f"{slug}.kicad_sch")
        pcb_path = os.path.join(proj_dir, f"{slug}.kicad_pcb")

        pro_data = {
            "meta": {"filename": f"{slug}.kicad_pro", "version": 1},
            "board": {
                "design_settings": {
                    "rules": {
                        "min_clearance": 0.2,
                        "min_track_width": 0.2,
                        "min_via_diameter": 0.5,
                        "min_via_annular_width": 0.13,
                    }
                }
            },
        }
        with open(pro_path, "w", encoding="utf-8") as f:
            json.dump(pro_data, f, indent=2)

        root_sch_uuid = str(uuid.uuid4())
        lib_blocks = []
        inst_blocks = []
        wire_blocks = []
        label_blocks = []
        nc_blocks = []

        cur_sx = 45.72
        cur_sy = 40.64
        row_max_h = 0.0

        for comp in layout["components"]:
            ref = comp["ref"]
            val = comp["value"]
            fp_name = comp["geom"]["fp_name"]
            pads = comp["geom"]["pads"]
            n_pins = len(pads)

            short_sym = f"{ref}_{re.sub(r'[^a-zA-Z0-9_]', '_', val)[:16]}"
            sym_name = f"VECTOR:{short_sym}"

            left_n = (n_pins + 1) // 2
            right_n = n_pins - left_n
            rows = max(left_n, right_n, 2)
            half_w = 7.62 if n_pins >= 8 else 5.08
            half_h = _snap((rows * 2.54) / 2.0 + 1.27, GRID_MM)

            pin_defs = []
            pin_coords_local = {}
            for i, p in enumerate(pads):
                pnum = p["num"]
                pname = comp["pin_names"].get(pnum) or f"P{pnum}"
                if i < left_n:
                    ly = round((left_n - 1) * 1.27 - i * 2.54, 3)
                    lx = round(-(half_w + 2.54), 3)
                    ang = 0
                    side = "L"
                else:
                    ri = i - left_n
                    ly = round((right_n - 1) * 1.27 - ri * 2.54, 3)
                    lx = round(half_w + 2.54, 3)
                    ang = 180
                    side = "R"
                pin_coords_local[pnum] = (lx, ly, side)
                safe_pname = pname.replace('"', "")
                pin_defs.append(
                    f'      (pin passive line (at {lx:.2f} {ly:.2f} {ang}) (length 2.54)\n'
                    f'        (name "{safe_pname}" (effects (font (size 1.016 1.016))))\n'
                    f'        (number "{pnum}" (effects (font (size 1.016 1.016))))\n'
                    f'      )'
                )

            ref_prefix = re.sub(r"\d+$", "", ref) or "U"
            safe_val = val.replace('"', "")
            lib_blocks.append(
                f'    (symbol "{sym_name}" (pin_names (offset 1.016)) (exclude_from_sim no) (in_bom yes) (on_board yes)\n'
                f'      (property "Reference" "{ref_prefix}" (at 0 {half_h + 2.54:.2f} 0) (effects (font (size 1.27 1.27))))\n'
                f'      (property "Value" "{safe_val}" (at 0 {-(half_h + 2.54):.2f} 0) (effects (font (size 1.27 1.27))))\n'
                f'      (property "Footprint" "{fp_name}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
                f'      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
                f'      (symbol "{short_sym}_0_1"\n'
                f'        (rectangle (start {-half_w:.2f} {half_h:.2f}) (end {half_w:.2f} {-half_h:.2f})\n'
                f'          (stroke (width 0.254) (type default))\n'
                f'          (fill (type background))\n'
                f'        )\n'
                f'      )\n'
                f'      (symbol "{short_sym}_1_1"\n'
                + "\n".join(pin_defs) + "\n"
                f'      )\n'
                f'    )'
            )

            sym_total_w = (half_w + 15.24) * 2
            sym_total_h = (half_h + 7.62) * 2
            if cur_sx + sym_total_w / 2 > 265.0:
                cur_sx = 45.72
                cur_sy = _snap(cur_sy + row_max_h + 10.16, GRID_MM)
                row_max_h = 0.0

            sx = _snap(cur_sx + half_w + 10.16, GRID_MM)
            sy = _snap(cur_sy + half_h + 2.54, GRID_MM)
            cur_sx = _snap(sx + half_w + 17.78, GRID_MM)
            row_max_h = max(row_max_h, sym_total_h)

            pin_uuids = "\n".join(f'    (pin "{p["num"]}" (uuid "{uuid.uuid4()}"))' for p in pads)
            inst_blocks.append(
                f'  (symbol (lib_id "{sym_name}") (at {sx:.2f} {sy:.2f} 0) (unit 1)\n'
                f'    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)\n'
                f'    (uuid "{uuid.uuid4()}")\n'
                f'    (property "Reference" "{ref}" (at {sx:.2f} {sy - half_h - 2.54:.2f} 0) (effects (font (size 1.27 1.27))))\n'
                f'    (property "Value" "{safe_val}" (at {sx:.2f} {sy + half_h + 2.54:.2f} 0) (effects (font (size 1.27 1.27))))\n'
                f'    (property "Footprint" "{fp_name}" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
                f'    (property "Datasheet" "" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
                f'{pin_uuids}\n'
                f'    (instances (project "{slug}" (path "/{root_sch_uuid}" (reference "{ref}") (unit 1))))\n'
                f'  )'
            )

            for p in pads:
                pnum = p["num"]
                lx, ly, side = pin_coords_local[pnum]
                px = round(sx + lx, 2)
                py = round(sy - ly, 2)
                net_name = comp["nets"].get(pnum, "")
                if net_name:
                    ex = round(px - 5.08, 2) if side == "L" else round(px + 5.08, 2)
                    wire_blocks.append(
                        f'  (wire (pts (xy {px:.2f} {py:.2f}) (xy {ex:.2f} {py:.2f}))\n'
                        f'    (stroke (width 0) (type default))\n'
                        f'    (uuid "{uuid.uuid4()}")\n'
                        f'  )'
                    )
                    lbl_rot = 180 if side == "L" else 0
                    just = "right" if side == "L" else "left"
                    safe_net = net_name.replace('"', "")
                    label_blocks.append(
                        f'  (label "{safe_net}" (at {ex:.2f} {py:.2f} {lbl_rot}) (fields_autoplaced yes)\n'
                        f'    (effects (font (size 1.016 1.016)) (justify {just} bottom))\n'
                        f'    (uuid "{uuid.uuid4()}")\n'
                        f'  )'
                    )
                else:
                    nc_blocks.append(f'  (no_connect (at {px:.2f} {py:.2f}) (uuid "{uuid.uuid4()}"))')

        sch_content = (
            f'(kicad_sch\n'
            f'  (version 20231120)\n'
            f'  (generator "vector_pcb")\n'
            f'  (generator_version "2.8")\n'
            f'  (uuid "{root_sch_uuid}")\n'
            f'  (paper "A4")\n'
            f'  (title_block\n'
            f'    (title "{slug}")\n'
            f'    (comment 1 "Generated by V.E.C.T.O.R. KiCad 10 PCB Engine")\n'
            f'  )\n'
            f'  (lib_symbols\n' + "\n".join(lib_blocks) + '\n  )\n'
            + "\n".join(inst_blocks) + "\n"
            + "\n".join(wire_blocks) + "\n"
            + "\n".join(label_blocks) + "\n"
            + "\n".join(nc_blocks) + "\n"
            f'  (sheet_instances\n'
            f'    (path "/"\n'
            f'      (page "1")\n'
            f'    )\n'
            f'  )\n'
            f')\n'
        )
        with open(sch_path, "w", encoding="utf-8") as f:
            f.write(sch_content)

        x0, y0 = layout["x0"], layout["y0"]
        x1, y1 = round(x0 + layout["width"], 2), round(y0 + layout["height"], 2)

        net_lines = ['  (net 0 "")']
        for nname, nid in sorted(net_name_to_id.items(), key=lambda kv: kv[1]):
            safe_n = nname.replace('"', "")
            net_lines.append(f'  (net {nid} "{safe_n}")')

        edge_lines = [
            (x0, y0, x1, y0),
            (x1, y0, x1, y1),
            (x1, y1, x0, y1),
            (x0, y1, x0, y0),
        ]
        edge_blocks = [
            f'  (gr_line (start {ax:.2f} {ay:.2f}) (end {bx:.2f} {by:.2f}) '
            f'(stroke (width 0.15) (type solid)) (layer "Edge.Cuts") (uuid "{uuid.uuid4()}"))'
            for ax, ay, bx, by in edge_lines
        ]

        title_cx = (x0 + x1) / 2.0
        title_cy = y0 + 2.2
        title_hw = max(6.0, len(slug) * 0.72)
        title_box = (title_cx - title_hw, y0 + 0.8, title_cx + title_hw, y0 + 3.8)
        title_block = (
            f'  (gr_text "{slug}" (at {title_cx:.2f} {title_cy:.2f} 0) (layer "F.SilkS") (uuid "{uuid.uuid4()}")\n'
            f'    (effects (font (size 1.2 1.2) (thickness 0.20)))\n'
            f'  )'
        )

        fp_blocks = []
        for idx_h, (hx, hy) in enumerate(layout["hole_offsets"], start=1):
            mhx, mhy = round(x0 + hx, 2), round(y0 + hy, 2)
            fp_blocks.append(
                f'  (footprint "VECTOR:MountingHole_M3"\n'
                f'    (layer "F.Cu")\n'
                f'    (uuid "{uuid.uuid4()}")\n'
                f'    (at {mhx:.2f} {mhy:.2f})\n'
                f'    (property "Reference" "H{idx_h}" (at 0 -3.2 0) (layer "F.Fab") (hide yes) (uuid "{uuid.uuid4()}") (effects (font (size 0.8 0.8) (thickness 0.12))))\n'
                f'    (property "Value" "M3" (at 0 3.2 0) (layer "F.Fab") (hide yes) (uuid "{uuid.uuid4()}") (effects (font (size 0.8 0.8) (thickness 0.12))))\n'
                f'    (attr exclude_from_pos_files exclude_from_bom)\n'
                f'    (fp_circle (center 0 0) (end 2.6 0) (stroke (width 0.12) (type solid)) (fill none) (layer "F.SilkS") (uuid "{uuid.uuid4()}"))\n'
                f'    (fp_circle (center 0 0) (end 3.0 0) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd") (uuid "{uuid.uuid4()}"))\n'
                f'    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask") (uuid "{uuid.uuid4()}"))\n'
                f'  )'
            )

        placed_label_boxes = []
        for comp in layout["components"]:
            g = comp["geom"]
            ref = comp["ref"]
            safe_val = comp["value"].replace('"', "")
            bx0, by0, bx1, by1 = g["bbox"]
            ref_x, ref_y = self._pick_ref_label_pos(comp, layout, title_box, placed_label_boxes)
            val_x = round((bx0 + bx1) / 2.0, 2)
            val_y = round((by0 + by1) / 2.0 + 2.2, 2) if comp["footprint"].startswith("esp32") else round(by1 + 1.25, 2)

            lines = [
                f'  (footprint "{g["fp_name"]}"',
                f'    (layer "F.Cu")',
                f'    (uuid "{uuid.uuid4()}")',
                f'    (at {comp["x"]:.3f} {comp["y"]:.3f})',
                f'    (property "Reference" "{ref}" (at {ref_x:.2f} {ref_y:.2f} 0) (layer "F.SilkS") (uuid "{uuid.uuid4()}") (effects (font (size 0.85 0.85) (thickness 0.14))))',
                f'    (property "Value" "{safe_val}" (at {val_x:.2f} {val_y:.2f} 0) (layer "F.Fab") (uuid "{uuid.uuid4()}") (effects (font (size 0.8 0.8) (thickness 0.12))))',
                f'    (attr through_hole)',
            ]
            for sx1, sy1, sx2, sy2 in g["silk_rects"]:
                lines.append(
                    f'    (fp_rect (start {sx1:.2f} {sy1:.2f}) (end {sx2:.2f} {sy2:.2f}) '
                    f'(stroke (width 0.12) (type solid)) (fill none) (layer "F.SilkS") (uuid "{uuid.uuid4()}"))'
                )
            lines.append(
                f'    (fp_rect (start {bx0 - 0.3:.2f} {by0 - 0.3:.2f}) (end {bx1 + 0.3:.2f} {by1 + 0.3:.2f}) '
                f'(stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd") (uuid "{uuid.uuid4()}"))'
            )
            for p in g["pads"]:
                nname = comp["nets"].get(p["num"], "")
                nid = net_name_to_id.get(nname, 0)
                safe_pnet = nname.replace('"', "")
                net_clause = f' (net {nid} "{safe_pnet}")' if nid else ""
                lines.append(
                    f'    (pad "{p["num"]}" thru_hole {p["shape"]} (at {p["lx"]:.3f} {p["ly"]:.3f}) '
                    f'(size {p["size"]:.2f} {p["size"]:.2f}) (drill {p["drill"]:.2f}) '
                    f'(layers "*.Cu" "*.Mask"){net_clause} (uuid "{uuid.uuid4()}"))'
                )
            lines.append("  )")
            fp_blocks.append("\n".join(lines))

        seg_blocks = [
            f'  (segment (start {sx:.3f} {sy:.3f}) (end {ex:.3f} {ey:.3f}) '
            f'(width {tw:.2f}) (layer "{lay}") (net {nid}) (uuid "{uuid.uuid4()}"))'
            for sx, sy, ex, ey, tw, lay, nid in segments
        ]
        via_blocks = []
        for vx, vy, nid, is_pwr in vias:
            v_size = 0.75 if is_pwr else 0.60
            v_drill = 0.35 if is_pwr else 0.30
            via_blocks.append(
                f'  (via (at {vx:.3f} {vy:.3f}) (size {v_size:.2f}) (drill {v_drill:.2f}) '
                f'(layers "F.Cu" "B.Cu") (net {nid}) (uuid "{uuid.uuid4()}"))'
            )

        zone_blocks = []
        if add_gnd_pour:
            gnd_name, gnd_id = self._find_gnd_net(net_name_to_id)
            if gnd_id > 0:
                zone_blocks.extend(self._build_gnd_pour_blocks(
                    gnd_name=gnd_name,
                    gnd_id=gnd_id,
                    x0=x0,
                    y0=y0,
                    x1=x1,
                    y1=y1,
                    pour_layers=tuple(pour_layers or ("F.Cu", "B.Cu")),
                ))
        keepout_blocks = self._build_antenna_keepout_blocks(layout)

        pcb_content = (
            '(kicad_pcb\n'
            '  (version 20240108)\n'
            '  (generator "vector_pcb")\n'
            '  (generator_version "2.8")\n'
            '  (general\n'
            '    (thickness 1.6)\n'
            '    (legacy_teardrops no)\n'
            '  )\n'
            '  (paper "A4")\n'
            '  (layers\n'
            '    (0 "F.Cu" signal)\n'
            '    (31 "B.Cu" signal)\n'
            '    (32 "B.Adhes" user "B.Adhesive")\n'
            '    (33 "F.Adhes" user "F.Adhesive")\n'
            '    (34 "B.Paste" user)\n'
            '    (35 "F.Paste" user)\n'
            '    (36 "B.SilkS" user "B.Silkscreen")\n'
            '    (37 "F.SilkS" user "F.Silkscreen")\n'
            '    (38 "B.Mask" user)\n'
            '    (39 "F.Mask" user)\n'
            '    (44 "Edge.Cuts" user)\n'
            '    (46 "B.CrtYd" user "B.Courtyard")\n'
            '    (47 "F.CrtYd" user "F.Courtyard")\n'
            '    (48 "B.Fab" user)\n'
            '    (49 "F.Fab" user)\n'
            '  )\n'
            '  (setup\n'
            '    (stackup\n'
            '      (layer "F.SilkS" (type "Top Silk Screen"))\n'
            '      (layer "F.Paste" (type "Top Solder Paste"))\n'
            '      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01) (color "Green"))\n'
            '      (layer "F.Cu" (type "copper") (thickness 0.035))\n'
            '      (layer "dielectric 1" (type "core") (thickness 1.51) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))\n'
            '      (layer "B.Cu" (type "copper") (thickness 0.035))\n'
            '      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01) (color "Green"))\n'
            '      (layer "B.Paste" (type "Bottom Solder Paste"))\n'
            '      (layer "B.SilkS" (type "Bottom Silk Screen"))\n'
            '      (copper_finish "HASL with lead")\n'
            '      (dielectric_constraints no)\n'
            '    )\n'
            '    (pad_to_mask_clearance 0.05)\n'
            '    (allow_soldermask_bridges_in_footprints no)\n'
            '  )\n'
            + "\n".join(net_lines) + "\n"
            + "\n".join(edge_blocks) + "\n"
            + title_block + "\n"
            + "\n".join(fp_blocks) + "\n"
            + "\n".join(seg_blocks) + "\n"
            + "\n".join(via_blocks) + "\n"
            + ("\n".join(zone_blocks) + "\n" if zone_blocks else "")
            + ("\n".join(keepout_blocks) + "\n" if keepout_blocks else "")
            + ')\n'
        )
        with open(pcb_path, "w", encoding="utf-8") as f:
            f.write(pcb_content)

        return pro_path, sch_path, pcb_path, len(keepout_blocks) // 2

    # ==========================================================
    # 3D PREVIEW RENDERERS (TOP + BOTTOM SIDE-BY-SIDE)
    # ==========================================================
    def _render_side_preview(self, pcb_file: str, fab_dir: str, stem: str, side: str):
        proj_dir = os.path.dirname(pcb_file)
        png_path = os.path.join(fab_dir, f"{stem}_3d_{side}.png")
        p_code, _, p_err = self._run_cli(
            [
                "pcb", "render",
                "--side", side,
                "--background", "opaque",
                "--width", "1600",
                "--height", "1200",
                "-o", png_path,
                pcb_file,
            ],
            cwd=proj_dir,
        )
        if p_code == 0 and os.path.isfile(png_path):
            return png_path, ""

        note = f" ({side} 3D fallback: {p_err})" if p_err else f" ({side} 3D fallback)"
        svg_path = os.path.join(fab_dir, f"{stem}_{side}.svg")
        layers = "F.Cu,B.Cu,F.SilkS,Edge.Cuts" if side == "top" else "B.Cu,B.SilkS,Edge.Cuts"
        s_code, _, _ = self._run_cli(
            [
                "pcb", "export", "svg",
                "-o", svg_path,
                "-l", layers,
                "--black-and-white",
                "--page-size-mode", "2",
                pcb_file,
            ],
            cwd=proj_dir,
        )
        if s_code == 0 and os.path.isfile(svg_path):
            return svg_path, note
        return "", note

    def _write_3d_preview_html(self, fab_dir: str, stem: str, top_path: str, bottom_path: str) -> str:
        viewer_path = os.path.join(fab_dir, f"{stem}_3d_preview.html")
        safe_title = html.escape(stem)
        top_file = html.escape(os.path.basename(top_path), quote=True)
        bottom_file = html.escape(os.path.basename(bottom_path), quote=True)

        doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}_3d_preview — Top & Bottom 3D PCB</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 20px 24px 28px;
    background: #141413;
    color: #f0ece2;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }}
  header {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    border-bottom: 1px solid #2e2d29;
    padding-bottom: 12px;
    margin-bottom: 18px;
  }}
  h1 {{ margin: 0; font-size: 18px; font-weight: 600; color: #f0ece2; }}
  .badge {{ font-size: 12px; color: #2ebd70; letter-spacing: 0.03em; }}
  .grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(460px, 1fr));
    gap: 18px;
  }}
  .card {{
    background: #1e1e1c;
    border: 1px solid #2e2d29;
    border-radius: 10px;
    padding: 12px;
  }}
  .label {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 8px;
    font-size: 13px;
    font-weight: 600;
    color: #d65a3c;
  }}
  .label span {{ color: #8c877d; font-weight: 400; font-size: 12px; }}
  a img {{
    width: 100%;
    height: auto;
    display: block;
    border-radius: 6px;
    border: 1px solid #2e2d29;
    cursor: zoom-in;
  }}
</style>
</head>
<body>
  <header>
    <h1>{safe_title} — 3D PCB Preview</h1>
    <div class="badge">Click either view for full resolution</div>
  </header>
  <main class="grid">
    <section class="card">
      <div class="label">TOP SIDE <span>F.Cu · Silkscreen · Pads</span></div>
      <a href="{top_file}" target="_blank" rel="noopener">
        <img src="{top_file}" alt="{safe_title} top 3D view">
      </a>
    </section>
    <section class="card">
      <div class="label">BOTTOM SIDE <span>B.Cu · GND Copper Pour</span></div>
      <a href="{bottom_file}" target="_blank" rel="noopener">
        <img src="{bottom_file}" alt="{safe_title} bottom 3D view">
      </a>
    </section>
  </main>
</body>
</html>
"""
        try:
            with open(viewer_path, "w", encoding="utf-8") as f:
                f.write(doc)
            return viewer_path
        except Exception:
            return ""

    # ==========================================================
    # PUBLIC COMMANDS
    # ==========================================================
    def design_board(
        self,
        goal: str = "",
        project_name: str = "",
        board_width_mm: float = 0.0,
        board_height_mm: float = 0.0,
        blueprint: dict = None,
        auto_route: bool = True,
        open_preview: bool = True,
        open_in_kicad: bool = False,
        add_gnd_pour: bool = True,
        pour_layers=("F.Cu", "B.Cu"),
    ) -> str:
        if not self.kicad_cli:
            return "KiCad CLI was not found. Install KiCad 10 first."

        clean_goal = (goal or "").strip()
        if not blueprint and not clean_goal:
            return "Provide a circuit/PCB description (goal) so I can design the board."

        slug_src = project_name or clean_goal or "VECTOR_PCB"
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", slug_src).strip("_")[:34] or "VECTOR_PCB"
        proj_dir = os.path.join(self.pcb_root, slug)
        os.makedirs(proj_dir, exist_ok=True)

        if blueprint is None:
            if self.senses:
                self.senses.speak(f"Designing KiCad schematic and PCB blueprint for {slug}...")
            try:
                blueprint = self._generate_board_blueprint(clean_goal, board_width_mm, board_height_mm)
            except Exception as e:
                return f"Failed to generate PCB blueprint: {e}"

        hw_issues = self._validate_blueprint(blueprint, goal=clean_goal)
        layout = self._layout_components(blueprint, forced_w=board_width_mm, forced_h=board_height_mm)
        dangling_nets = self._find_dangling_nets_in_layout(layout)

        net_names = []
        for comp in layout["components"]:
            for n in comp["nets"].values():
                if n and n not in net_names:
                    net_names.append(n)
        net_name_to_id = {n: i + 1 for i, n in enumerate(net_names)}

        segments, vias, routed_links, total_links = ([], [], 0, 0)
        if auto_route:
            if self.senses:
                self.senses.speak(f"Placing {len(layout['components'])} parts and auto-routing 2-layer copper tracks...")
            segments, vias, routed_links, total_links = self._route_board(layout, net_name_to_id)

        active_layers = tuple(pour_layers or ("F.Cu", "B.Cu"))
        pro_path, sch_path, pcb_path, keepout_count = self._write_kicad_project_files(
            slug,
            proj_dir,
            layout,
            net_name_to_id,
            segments,
            vias,
            add_gnd_pour=add_gnd_pour,
            pour_layers=active_layers,
        )

        gnd_name, gnd_id = self._find_gnd_net(net_name_to_id)
        if add_gnd_pour and gnd_id > 0:
            if self.senses:
                self.senses.speak(f"Filling {gnd_name} copper pour on {' + '.join(active_layers)}...")
            filled_ok, _poly_count, fill_msg = self._fill_zones_with_kicad(pcb_path)
            status_tag = "filled" if filled_ok else "unfilled"
            ko_note = f" + {keepout_count} RF antenna keepout(s)" if keepout_count else ""
            pour_summary = f"GND Pour ({gnd_name} on {' + '.join(active_layers)}): {status_tag} — {fill_msg}{ko_note}"
        elif add_gnd_pour:
            pour_summary = "GND Pour: skipped (no GND net found in blueprint)"
        else:
            pour_summary = "GND Pour: disabled"

        erc_report = self.run_erc(sch_path)
        drc_report = self.run_drc(pcb_path)
        fab_report = self.export_fab(pcb_path, open_preview=open_preview, open_folder=open_preview)

        if open_in_kicad and self.kicad_gui:
            try:
                subprocess.Popen([self.kicad_gui, pro_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        erc_lines = [ln for ln in (erc_report or "").splitlines() if ln.strip()]
        drc_lines = [ln for ln in (drc_report or "").splitlines() if ln.strip()]
        erc_first = erc_lines[0] if erc_lines else "ERC done"
        drc_first = drc_lines[0] if drc_lines else "DRC done"

        error_details = []
        for report_lines in (erc_lines, drc_lines):
            if "Errors:" in report_lines:
                err_idx = report_lines.index("Errors:")
                for eln in report_lines[err_idx + 1:]:
                    if eln.startswith("- "):
                        error_details.append(f"  {eln}")
                    else:
                        break

        wide_pwr_segs = sum(1 for seg in segments if seg[4] >= 0.79)
        if hw_issues:
            hw_check_line = f"- Hardware Safety WARNING ({len(hw_issues)}): " + " | ".join(hw_issues[:3])
        else:
            hw_check_line = "- Hardware Safety: Clean (ESP32 pins, 3.3V analog guard, BEC isolation, & 0 dangling nets verified)"

        net_check_line = (
            f"- Net Check WARNING: {len(dangling_nets)} dangling 1-pin net(s) ({', '.join(dangling_nets[:10])})"
            if dangling_nets
            else f"- Net Check: Clean ({len(net_name_to_id)}/{len(net_name_to_id)} nets have 2+ pins, 0 dangling)"
        )

        summary_lines = [
            f"Designed populated KiCad 10 PCB '{slug}' ({layout['width']:.1f}mm x {layout['height']:.1f}mm, 2-layer FR4).",
            f"- Components placed: {len(layout['components'])} (+ {len(layout['hole_offsets'])} M3 mounting holes)",
            f"- Nets & Routing: {len(net_name_to_id)} nets, {routed_links}/{total_links} connections auto-routed ({len(segments)} tracks, {wide_pwr_segs} wide 0.80mm power segs, {len(vias)} vias)",
            net_check_line,
            hw_check_line,
            f"- {pour_summary}",
            f"- {erc_first}",
            f"- {drc_first}",
        ]
        if error_details:
            summary_lines.append("Error Details:\n" + "\n".join(error_details[:8]))
        summary_lines.append(f"- Project Folder: {proj_dir}")
        summary_lines.append(fab_report)
        return "\n".join(summary_lines)

    def create_project(
        self,
        project_name: str,
        board_width_mm: float = 50.0,
        board_height_mm: float = 40.0,
        open_in_kicad: bool = True,
    ) -> str:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (project_name or "VECTOR_Board").strip()).strip("_") or "VECTOR_Board"
        proj_dir = os.path.join(self.pcb_root, slug)
        os.makedirs(proj_dir, exist_ok=True)

        layout = self._layout_components({"components": [], "mounting_holes": False}, forced_w=board_width_mm, forced_h=board_height_mm)
        pro_path, sch_path, pcb_path, _ko = self._write_kicad_project_files(
            slug, proj_dir, layout, {}, [], [], add_gnd_pour=False
        )

        opened_note = ""
        if open_in_kicad and self.kicad_gui:
            try:
                subprocess.Popen([self.kicad_gui, pro_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                opened_note = "\n- Launched automatically in KiCad 10."
            except Exception:
                pass

        return (
            f"Created KiCad project '{slug}' ({layout['width']:.0f}mm x {layout['height']:.0f}mm 2-layer board with FR4 stackup) in {proj_dir}.\n"
            f"- Project: {pro_path}\n"
            f"- Schematic: {sch_path}\n"
            f"- PCB: {pcb_path}{opened_note}"
        )

    def run_erc(self, target_path: str) -> str:
        if not self.kicad_cli:
            return "KiCad CLI was not found. Install KiCad 10 first."

        sch_file = self._resolve_kicad_file(target_path, ".kicad_sch")
        if not sch_file:
            return f"Could not find a .kicad_sch schematic for '{target_path}'."

        if self.senses:
            self.senses.speak(f"Running KiCad Electrical Rule Check on {os.path.basename(sch_file)}...")

        report_path = os.path.splitext(sch_file)[0] + "_erc.json"
        code, out, err = self._run_cli(
            ["sch", "erc", "--format", "json", "--severity-all", "-o", report_path, sch_file],
            cwd=os.path.dirname(sch_file),
        )
        if not os.path.isfile(report_path):
            detail = " | ".join(x for x in (err, out) if x)
            return f"ERC failed to produce a report (code {code}): {detail}"

        try:
            with open(report_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            return f"ERC finished but could not parse JSON report ({report_path}): {e}"

        errors, warnings = [], []
        for sheet in data.get("sheets", []):
            for v in sheet.get("violations", []):
                sev = (v.get("severity") or "").lower()
                desc = v.get("description") or v.get("type") or "Rule violation"
                items = v.get("items") or []
                detail = items[0].get("description", "") if items else ""
                line = f"{desc}" + (f" -> {detail}" if detail else "")
                if sev == "error":
                    errors.append(line)
                elif sev == "warning":
                    warnings.append(line)

        if self.senses:
            self.senses.speak(f"ERC finished: {len(errors)} error(s), {len(warnings)} warning(s).")

        summary = [f"KiCad ERC complete for {os.path.basename(sch_file)}: {len(errors)} error(s), {len(warnings)} warning(s)."]
        if errors:
            summary.append("Errors:\n- " + "\n- ".join(errors[:8]))
        if warnings:
            summary.append("Warnings:\n- " + "\n- ".join(warnings[:6]))
        if not errors and not warnings:
            summary.append("Result: Clean pass with zero electrical rule violations.")
        summary.append(f"Full report: {report_path}")
        return "\n".join(summary)

    def run_drc(self, target_path: str) -> str:
        if not self.kicad_cli:
            return "KiCad CLI was not found. Install KiCad 10 first."

        pcb_file = self._resolve_kicad_file(target_path, ".kicad_pcb")
        if not pcb_file:
            return f"Could not find a .kicad_pcb board file for '{target_path}'."

        if self.senses:
            self.senses.speak(f"Running KiCad Design Rule Check on {os.path.basename(pcb_file)}...")

        report_path = os.path.splitext(pcb_file)[0] + "_drc.json"
        code, out, err = self._run_cli(
            ["pcb", "drc", "--format", "json", "--severity-all", "-o", report_path, pcb_file],
            cwd=os.path.dirname(pcb_file),
        )
        if not os.path.isfile(report_path):
            detail = " | ".join(x for x in (err, out) if x)
            return f"DRC failed to produce a report (code {code}): {detail}"

        try:
            with open(report_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            return f"DRC finished but could not parse JSON report ({report_path}): {e}"

        errors, warnings = [], []
        for bucket in ("violations", "unconnected_items", "schematic_parity"):
            for v in data.get(bucket, []):
                sev = (v.get("severity") or "").lower()
                desc = v.get("description") or v.get("type") or bucket
                items = v.get("items") or []
                detail = items[0].get("description", "") if items else ""
                line = f"{desc}" + (f" -> {detail}" if detail else "")
                if sev == "error":
                    errors.append(line)
                elif sev == "warning":
                    warnings.append(line)

        if self.senses:
            self.senses.speak(f"DRC finished: {len(errors)} error(s), {len(warnings)} warning(s).")

        summary = [f"KiCad DRC complete for {os.path.basename(pcb_file)}: {len(errors)} error(s), {len(warnings)} warning(s)."]
        if errors:
            summary.append("Errors:\n- " + "\n- ".join(errors[:8]))
        if warnings:
            summary.append("Warnings:\n- " + "\n- ".join(warnings[:6]))
        if not errors and not warnings:
            summary.append("Result: Clean pass with zero PCB rule violations.")
        summary.append(f"Full report: {report_path}")
        return "\n".join(summary)

    def export_fab(self, target_path: str, open_preview: bool = True, open_folder: bool = True) -> str:
        if not self.kicad_cli:
            return "KiCad CLI was not found. Install KiCad 10 first."

        pcb_file = self._resolve_kicad_file(target_path, ".kicad_pcb")
        if not pcb_file:
            return f"Could not find a .kicad_pcb board file for '{target_path}'."

        proj_dir = os.path.dirname(pcb_file)
        stem = os.path.splitext(os.path.basename(pcb_file))[0]
        fab_dir = os.path.join(proj_dir, "fab_output")
        gerber_dir = os.path.join(fab_dir, "gerbers")
        os.makedirs(gerber_dir, exist_ok=True)

        if self.senses:
            self.senses.speak(f"Exporting Gerbers, drill files, and Top + Bottom 3D previews for {stem}...")

        g_code, _g_out, g_err = self._run_cli(
            [
                "pcb", "export", "gerbers",
                "-o", gerber_dir,
                "-l", "F.Cu,B.Cu,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts",
                pcb_file,
            ],
            cwd=proj_dir,
        )
        if g_code != 0:
            return f"Gerber export failed: {g_err}"

        d_code, _d_out, d_err = self._run_cli(
            [
                "pcb", "export", "drill",
                "-o", gerber_dir,
                "--format", "excellon",
                "--excellon-units", "mm",
                pcb_file,
            ],
            cwd=proj_dir,
        )

        zip_path = os.path.join(fab_dir, f"{stem}_gerbers.zip")
        exported_files = []
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname in sorted(os.listdir(gerber_dir)):
                fpath = os.path.join(gerber_dir, fname)
                if os.path.isfile(fpath):
                    zf.write(fpath, arcname=fname)
                    exported_files.append(fname)

        bom_path = ""
        sch_file = os.path.splitext(pcb_file)[0] + ".kicad_sch"
        if os.path.isfile(sch_file):
            cand_bom = os.path.join(fab_dir, f"{stem}_bom.csv")
            b_code, _, _ = self._run_cli(["sch", "export", "bom", "-o", cand_bom, sch_file], cwd=proj_dir)
            if b_code == 0 and os.path.isfile(cand_bom):
                bom_path = cand_bom

        top_path, top_note = self._render_side_preview(pcb_file, fab_dir, stem, "top")
        bottom_path, bottom_note = self._render_side_preview(pcb_file, fab_dir, stem, "bottom")

        combined_html = ""
        if top_path and bottom_path:
            combined_html = self._write_3d_preview_html(fab_dir, stem, top_path, bottom_path)

        if open_preview:
            if combined_html:
                self._open_preview_cleanly(combined_html, wide=True)
            elif top_path:
                self._open_preview_cleanly(top_path)
            elif bottom_path:
                self._open_preview_cleanly(bottom_path)
        if open_folder:
            self._open_folder_cleanly(fab_dir)

        lines = [
            f"Fabrication package exported for '{stem}' ({len(exported_files)} Gerber/drill files).",
            f"- Gerber + Drill ZIP: {zip_path}",
        ]
        if d_code != 0:
            lines.append(f"- Drill note: {d_err}")
        if bom_path:
            lines.append(f"- BOM CSV: {bom_path}")
        if top_path:
            lines.append(f"- Top 3D Preview: {top_path}{top_note}")
        if bottom_path:
            lines.append(f"- Bottom 3D Preview: {bottom_path}{bottom_note}")
        if combined_html:
            lines.append(f"- Combined Viewer Opened: {combined_html}")
        lines.append(
            "Reminder: Verify physical ESP32 row width (25.4mm wide vs 22.86mm narrow), "
            "component polarity, and clearances in KiCad before ordering."
        )
        return "\n".join(lines)

    def open_project(self, target_path: str) -> str:
        for ext in (".kicad_pro", ".kicad_pcb", ".kicad_sch"):
            found = self._resolve_kicad_file(target_path, ext)
            if found:
                try:
                    if self.kicad_gui:
                        subprocess.Popen([self.kicad_gui, found], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    else:
                        os.startfile(found)
                    return f"Opened '{found}' in KiCad."
                except Exception as e:
                    return f"Could not open '{found}': {e}"
        return f"No KiCad project or board matched '{target_path}'."


if __name__ == "__main__":
    pcb = VectorPCB()
    print("Detected KiCad CLI:", pcb.kicad_cli or "NOT FOUND")
    print("Detected KiCad Python:", pcb.kicad_python or "NOT FOUND")
    print("Detected Preview Viewer:", pcb.viewer_browser or "Windows Default")
    print("KiCad Version:", pcb.get_version())

    # Hardware-hardened Quad_FC_Shield:
    # - PWM1..4 on clean non-strapping, non-boot-glitch GPIOs (D25, D26, D27, D13)
    # - J7 (5V_BEC_IN) feeds 5V alone; ESC M1..M4 pin 2 omitted to prevent BEC fighting
    # - Automatic RF copper keepout under ESP32 antenna + 0.80mm power traces
    quad_fc_blueprint = {
        "board_width_mm": 74.0,
        "board_height_mm": 56.0,
        "mounting_holes": True,
        "components": [
            {
                "ref": "U1",
                "value": "ESP32_30PIN",
                "footprint": "esp32_30pin",
                "x_mm": 10.16,
                "y_mm": 7.62,
                "rotation": 90,
                "pin_names": {
                    "1": "EN", "2": "VP", "3": "VN", "4": "D34", "5": "D35",
                    "6": "D32", "7": "D33", "8": "D25", "9": "D26", "10": "D27",
                    "11": "D14", "12": "D12", "13": "D13", "14": "GND", "15": "5V",
                    "16": "3V3", "17": "GND", "18": "D15", "19": "D2", "20": "D4",
                    "21": "RX2", "22": "TX2", "23": "D5", "24": "D18", "25": "D19",
                    "26": "D21", "27": "RX0", "28": "TX0", "29": "D22", "30": "D23",
                },
                "nets": {
                    "14": "GND", "15": "5V", "16": "3V3", "17": "GND",
                    "21": "CRSF_RX", "22": "CRSF_TX",
                    "26": "SDA", "29": "SCL",
                    "8": "PWM1", "9": "PWM2", "10": "PWM3", "13": "PWM4",
                },
            },
            {
                "ref": "J1",
                "value": "MPU6050",
                "footprint": "header_1x8",
                "x_mm": 55.88,
                "y_mm": 10.16,
                "rotation": 270,
                "pin_names": {"1": "VCC", "2": "GND", "3": "SCL", "4": "SDA", "5": "XDA", "6": "XCL", "7": "AD0", "8": "INT"},
                "nets": {"1": "3V3", "2": "GND", "3": "SCL", "4": "SDA"},
            },
            {
                "ref": "J2",
                "value": "ESC_M1",
                "footprint": "header_1x3",
                "x_mm": 10.16,
                "y_mm": 45.72,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V_NC", "3": "GND"},
                "nets": {"1": "PWM1", "3": "GND"},
            },
            {
                "ref": "J3",
                "value": "ESC_M2",
                "footprint": "header_1x3",
                "x_mm": 22.86,
                "y_mm": 45.72,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V_NC", "3": "GND"},
                "nets": {"1": "PWM2", "3": "GND"},
            },
            {
                "ref": "J4",
                "value": "ESC_M3",
                "footprint": "header_1x3",
                "x_mm": 35.56,
                "y_mm": 45.72,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V_NC", "3": "GND"},
                "nets": {"1": "PWM3", "3": "GND"},
            },
            {
                "ref": "J5",
                "value": "ESC_M4",
                "footprint": "header_1x3",
                "x_mm": 48.26,
                "y_mm": 45.72,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V_NC", "3": "GND"},
                "nets": {"1": "PWM4", "3": "GND"},
            },
            {
                "ref": "J6",
                "value": "ELRS_CRSF",
                "footprint": "header_1x4",
                "x_mm": 63.5,
                "y_mm": 15.24,
                "rotation": 270,
                "pin_names": {"1": "5V", "2": "GND", "3": "TX", "4": "RX"},
                "nets": {"1": "5V", "2": "GND", "3": "CRSF_RX", "4": "CRSF_TX"},
            },
            {
                "ref": "J7",
                "value": "5V_BEC_IN",
                "footprint": "terminal_2pin",
                "x_mm": 58.42,
                "y_mm": 40.64,
                "rotation": 0,
                "pin_names": {"1": "5V", "2": "GND"},
                "nets": {"1": "5V", "2": "GND"},
            },
            {
                "ref": "R1",
                "value": "330R",
                "footprint": "resistor_tht",
                "x_mm": 12.70,
                "y_mm": 38.10,
                "rotation": 0,
                "pin_names": {"1": "1", "2": "2"},
                "nets": {"1": "5V", "2": "LED_A"},
            },
            {
                "ref": "D1",
                "value": "PWR_LED",
                "footprint": "led_tht",
                "x_mm": 27.94,
                "y_mm": 38.10,
                "rotation": 0,
                "pin_names": {"1": "A", "2": "K"},
                "nets": {"1": "LED_A", "2": "GND"},
            },
            {
                "ref": "C1",
                "value": "100uF",
                "footprint": "capacitor_tht",
                "x_mm": 38.10,
                "y_mm": 38.10,
                "rotation": 0,
                "pin_names": {"1": "+", "2": "-"},
                "nets": {"1": "5V", "2": "GND"},
            },
        ],
    }

    print("\n--- Building Hardware-Hardened Quad_FC_Shield ---")
    print(pcb.design_board(
        project_name="Quad_FC_Shield",
        blueprint=quad_fc_blueprint,
        auto_route=True,
        open_preview=True,
        open_in_kicad=False,
        add_gnd_pour=True,
        pour_layers=("F.Cu", "B.Cu"),
    ))