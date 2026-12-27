import glob
import heapq
import html
import json
import math
import os
from pathlib import Path
import re
import subprocess
import uuid
import zipfile
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

GRID_MM = 2.54
ROUTE_GRID_MM = 1.27


def _load_model_list(env_key: str, default_csv: str) -> list:
    raw = os.getenv(env_key, default_csv)
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or [m.strip() for m in default_csv.split(",") if m.strip()]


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


class VectorPCB:
    """
    Offline KiCad 10 schematic & PCB design engine powered by Gemini + kicad-cli.
    Generates populated KiCad schematics and 2-layer auto-routed PCBs with a full
    1.6mm FR4 stackup, GND copper pours (filled via KiCad's bundled pcbnew),
    runs ERC/DRC, exports Gerbers + BOM, and auto-opens Top + Bottom 3D previews.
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
            for i in range(15):
                add_pad(i + 1, 0.0, i * 2.54, shape="rect" if i == 0 else "circle")
            for i in range(15):
                add_pad(16 + i, 25.4, (14 - i) * 2.54, shape="circle")
            silk_rects.append((-1.4, -1.6, 26.8, 14 * 2.54 + 1.6))
            silk_rects.append((1.6, -1.6, 23.8, 14 * 2.54 + 1.6))
        elif ft in ("esp32_38pin", "esp32_38"):
            for i in range(19):
                add_pad(i + 1, 0.0, i * 2.54, shape="rect" if i == 0 else "circle")
            for i in range(19):
                add_pad(20 + i, 25.4, (18 - i) * 2.54, shape="circle")
            silk_rects.append((-1.4, -1.6, 26.8, 18 * 2.54 + 1.6))
            silk_rects.append((1.6, -1.6, 23.8, 18 * 2.54 + 1.6))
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

        rot_rects = []
        for x1, y1, x2, y2 in silk_rects:
            pts = [_rot_pt(x1, y1, rotation), _rot_pt(x2, y1, rotation), _rot_pt(x2, y2, rotation), _rot_pt(x1, y2, rotation)]
            xs = [pt[0] for pt in pts]
            ys = [pt[1] for pt in pts]
            rot_rects.append((min(xs), min(ys), max(xs), max(ys)))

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
        rot_rects = [(round(x1 + shift_x, 3), round(y1 + shift_y, 3), round(x2 + shift_x, 3), round(y2 + shift_y, 3)) for x1, y1, x2, y2 in rot_rects]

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
            "bbox": bbox,
            "width": round(bbox[2] - bbox[0], 3),
            "height": round(bbox[3] - bbox[1], 3),
        }

    # ==========================================================
    # AI CIRCUIT & LAYOUT BLUEPRINT GENERATOR
    # ==========================================================
    def _query_llm_json(self, prompt: str, system_instruction: str) -> dict:
        if not self.client:
            raise RuntimeError("GEMINI_API_KEY missing in .env.")
        last_err = None
        for model_name in self.models:
            try:
                resp = self.client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        temperature=0.15,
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
                continue
        raise RuntimeError(f"All PCB blueprint models failed: {last_err}")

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
            '      "nets": {"14": "GND", "15": "5V", "26": "SDA", "29": "SCL"}\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "ALLOWED FOOTPRINT NAMES (use ONLY these exact strings):\n"
            "- esp32_30pin (30-pin DevKit: pins 1-15 left [1=EN,2=VP,3=VN,4=D34,5=D35,6=D32,7=D33,8=D25,9=D26,10=D27,11=D14,12=D12,13=D13,14=GND,15=VIN], pins 16-30 right [16=3V3,17=GND,18=D15,19=D2,20=D4,21=RX2,22=TX2,23=D5,24=D18,25=D19,26=D21,27=RX0,28=TX0,29=D22,30=D23])\n"
            "- esp32_38pin\n"
            "- header_1x2, header_1x3, header_1x4, header_1x6, header_1x8, header_1x10 (up to header_1x24)\n"
            "- header_2x3, header_2x4, header_2x5 (up to header_2x20)\n"
            "- resistor_tht, capacitor_tht, led_tht, diode_tht, button_tht\n"
            "- terminal_2pin, terminal_3pin, to220, dip_8, dip_14, dip_16\n\n"
            "PLACEMENT & WIRING RULES:\n"
            "1. Use clean net names like '5V', '3V3', 'GND', 'SDA', 'SCL', 'PWM1', 'PWM2', 'TX', 'RX', 'LED_A'. Every net MUST appear on at least 2 pins so real copper traces get routed.\n"
            "2. Keep x_mm and y_mm inside the board (at least 6mm from edges) and space components apart so they do not overlap.\n"
            "3. rotation must be 0, 90, 180, or 270.\n"
            "4. For a 30-pin ESP32 on a landscape board (width > height), rotation=90 lays it horizontally so other connectors fit comfortably beside or below it.\n"
            "5. Always include decoupling capacitor(s) or a power indicator LED + current-limiting resistor if appropriate for a clean real-world board."
        )
        size_hint = ""
        if width_mm > 0 and height_mm > 0:
            size_hint = f"\nUse board_width_mm={width_mm} and board_height_mm={height_mm} (increase slightly ONLY if components physically cannot fit)."
        prompt = f"Design a complete, practical PCB blueprint for:\n{goal}{size_hint}\nReturn ONLY raw JSON."
        return self._query_llm_json(prompt, system_instruction)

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
            margin = 5.08
            bx0, by0, bx1, by1 = geom["bbox"]
            cand_list = [(_snap(req_rx, GRID_MM), _snap(req_ry, GRID_MM))]
            max_rx = board_w - margin - geom["width"]
            max_ry = board_h - margin - geom["height"]
            if max_rx < margin or max_ry < margin:
                return None

            gy_vals = []
            cy = margin
            while cy <= max_ry + 0.01:
                gy_vals.append(_snap(cy, GRID_MM))
                cy += GRID_MM
            gx_vals = []
            cx = margin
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
                if rx < margin - 0.1 or ry < margin - 0.1:
                    continue
                if rx + geom["width"] > board_w - margin + 0.1 or ry + geom["height"] > board_h - margin + 0.1:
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
                h = _snap(max(h + 12.70, geom["height"] + 12.70), ROUTE_GRID_MM)
                hole_offsets = [(4.0, 4.0), (w - 4.0, 4.0), (4.0, h - 4.0), (w - 4.0, h - 4.0)] if mounting_holes else []
                spot = try_place(geom, req_rx, req_ry, w, h)
            if spot is None:
                wx, wy = round(x0 + 6.35, 3), round(y0 + 6.35, 3)
                bx0, by0, bx1, by1 = geom["bbox"]
                box = (wx + bx0, wy + by0, wx + bx1, wy + by1)
            else:
                wx, wy, box = spot

            occupied_boxes.append(box)
            nets_map = {str(k): str(v).strip() for k, v in (comp.get("nets") or {}).items() if str(v).strip()}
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

        for gx in range(nx):
            hard_blocked.add((gx, 0))
            hard_blocked.add((gx, ny - 1))
        for gy in range(ny):
            hard_blocked.add((0, gy))
            hard_blocked.add((nx - 1, gy))

        for hx, hy in layout["hole_offsets"]:
            hcx, hcy = x0 + hx, y0 + hy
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
                if p.get("large"):
                    # Guard all 8 surrounding cells (sides + diagonal corners) against foreign tracks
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
            max_exp = 14000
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

        segments = []
        vias = []
        routed_links = 0
        total_links = 0

        id_to_name = {v: k for k, v in net_name_to_id.items()}
        power_keywords = ("gnd", "5v", "3v3", "3.3v", "vcc", "vin", "vbat", "vdd")
        net_order = sorted(
            [nid for nid, plist in net_pads.items() if len(plist) >= 2],
            key=lambda nid: (1 if id_to_name.get(nid, "").lower() in power_keywords else 0, len(net_pads[nid])),
        )

        for nid in net_order:
            nname = id_to_name.get(nid, "")
            is_power = nname.lower() in power_keywords
            track_w = 0.35 if is_power else 0.25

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

                seg_start = path[0]
                prev = path[0]
                curr_dir = None
                for node in path[1:]:
                    if node[2] != prev[2]:
                        if (seg_start[0], seg_start[1]) != (prev[0], prev[1]):
                            sx, sy = to_world(seg_start[0], seg_start[1])
                            ex, ey = to_world(prev[0], prev[1])
                            segments.append((sx, sy, ex, ey, track_w, "F.Cu" if prev[2] == 0 else "B.Cu", nid))
                        vx, vy = to_world(node[0], node[1])
                        vias.append((vx, vy, nid))
                        occ[0][(node[0], node[1])] = nid
                        occ[1][(node[0], node[1])] = nid
                        seg_start = node
                        curr_dir = None
                    else:
                        step_dir = (node[0] - prev[0], node[1] - prev[1])
                        if curr_dir is not None and step_dir != curr_dir:
                            sx, sy = to_world(seg_start[0], seg_start[1])
                            ex, ey = to_world(prev[0], prev[1])
                            segments.append((sx, sy, ex, ey, track_w, "F.Cu" if prev[2] == 0 else "B.Cu", nid))
                            seg_start = prev
                        curr_dir = step_dir
                    prev = node

                if (seg_start[0], seg_start[1]) != (prev[0], prev[1]):
                    sx, sy = to_world(seg_start[0], seg_start[1])
                    ex, ey = to_world(prev[0], prev[1])
                    segments.append((sx, sy, ex, ey, track_w, "F.Cu" if prev[2] == 0 else "B.Cu", nid))

        return segments, vias, routed_links, total_links

    # ==========================================================
    # GND COPPER POUR HELPERS (ZONE GENERATION + NATIVE FILL)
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
            f'  (generator_version "2.3")\n'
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

        title_block = (
            f'  (gr_text "{slug}" (at {(x0 + x1) / 2:.2f} {y0 + 2.0:.2f} 0) (layer "F.SilkS") (uuid "{uuid.uuid4()}")\n'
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

        for comp in layout["components"]:
            g = comp["geom"]
            ref = comp["ref"]
            safe_val = comp["value"].replace('"', "")
            bx0, by0, bx1, by1 = g["bbox"]
            ref_x = round((bx0 + bx1) / 2.0, 2)
            if comp["footprint"].startswith("esp32"):
                ref_y = round((by0 + by1) / 2.0, 2)
                val_y = round((by0 + by1) / 2.0 + 2.2, 2)
            else:
                ref_y = round(by0 - 1.25, 2)
                val_y = round(by1 + 1.25, 2)

            lines = [
                f'  (footprint "{g["fp_name"]}"',
                f'    (layer "F.Cu")',
                f'    (uuid "{uuid.uuid4()}")',
                f'    (at {comp["x"]:.3f} {comp["y"]:.3f})',
                f'    (property "Reference" "{ref}" (at {ref_x:.2f} {ref_y:.2f} 0) (layer "F.SilkS") (uuid "{uuid.uuid4()}") (effects (font (size 0.85 0.85) (thickness 0.14))))',
                f'    (property "Value" "{safe_val}" (at {ref_x:.2f} {val_y:.2f} 0) (layer "F.Fab") (uuid "{uuid.uuid4()}") (effects (font (size 0.8 0.8) (thickness 0.12))))',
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
                net_clause = f' (net {nid} "{nname.replace(chr(34), "")}")' if nid else ""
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
        via_blocks = [
            f'  (via (at {vx:.3f} {vy:.3f}) (size 0.60) (drill 0.30) '
            f'(layers "F.Cu" "B.Cu") (net {nid}) (uuid "{uuid.uuid4()}"))'
            for vx, vy, nid in vias
        ]

        zone_blocks = []
        if add_gnd_pour:
            gnd_name, gnd_id = self._find_gnd_net(net_name_to_id)
            if gnd_id > 0:
                zone_blocks = self._build_gnd_pour_blocks(
                    gnd_name=gnd_name,
                    gnd_id=gnd_id,
                    x0=x0,
                    y0=y0,
                    x1=x1,
                    y1=y1,
                    pour_layers=tuple(pour_layers or ("F.Cu", "B.Cu")),
                )

        pcb_content = (
            '(kicad_pcb\n'
            '  (version 20240108)\n'
            '  (generator "vector_pcb")\n'
            '  (generator_version "2.3")\n'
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
            + ')\n'
        )
        with open(pcb_path, "w", encoding="utf-8") as f:
            f.write(pcb_content)

        return pro_path, sch_path, pcb_path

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
<title>{safe_title} — Top & Bottom 3D Preview</title>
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

        layout = self._layout_components(blueprint, forced_w=board_width_mm, forced_h=board_height_mm)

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
        pro_path, sch_path, pcb_path = self._write_kicad_project_files(
            slug,
            proj_dir,
            layout,
            net_name_to_id,
            segments,
            vias,
            add_gnd_pour=add_gnd_pour,
            pour_layers=active_layers,
        )

        # Fill GND copper pour zones using KiCad's native pcbnew engine before DRC/exports
        gnd_name, gnd_id = self._find_gnd_net(net_name_to_id)
        if add_gnd_pour and gnd_id > 0:
            if self.senses:
                self.senses.speak(f"Filling {gnd_name} copper pour on {' + '.join(active_layers)}...")
            filled_ok, _poly_count, fill_msg = self._fill_zones_with_kicad(pcb_path)
            status_tag = "filled" if filled_ok else "unfilled"
            pour_summary = f"GND Pour ({gnd_name} on {' + '.join(active_layers)}): {status_tag} — {fill_msg}"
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

        summary_lines = [
            f"Designed populated KiCad 10 PCB '{slug}' ({layout['width']:.1f}mm x {layout['height']:.1f}mm, 2-layer FR4).",
            f"- Components placed: {len(layout['components'])} (+ {len(layout['hole_offsets'])} M3 mounting holes)",
            f"- Nets & Routing: {len(net_name_to_id)} nets, {routed_links}/{total_links} connections auto-routed ({len(segments)} tracks, {len(vias)} vias)",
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
        pro_path, sch_path, pcb_path = self._write_kicad_project_files(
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
            "Reminder: Review power trace widths (especially 5V/BEC rails), clearances, mounting holes, "
            "and ESP32 Wi-Fi antenna keepout area in KiCad before ordering."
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

    quad_fc_blueprint = {
        "board_width_mm": 74.0,
        "board_height_mm": 54.0,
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
                    "11": "PWM1", "12": "PWM2", "13": "PWM3", "10": "PWM4",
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
                "y_mm": 43.18,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V", "3": "GND"},
                "nets": {"1": "PWM1", "2": "5V", "3": "GND"},
            },
            {
                "ref": "J3",
                "value": "ESC_M2",
                "footprint": "header_1x3",
                "x_mm": 22.86,
                "y_mm": 43.18,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V", "3": "GND"},
                "nets": {"1": "PWM2", "2": "5V", "3": "GND"},
            },
            {
                "ref": "J4",
                "value": "ESC_M3",
                "footprint": "header_1x3",
                "x_mm": 35.56,
                "y_mm": 43.18,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V", "3": "GND"},
                "nets": {"1": "PWM3", "2": "5V", "3": "GND"},
            },
            {
                "ref": "J5",
                "value": "ESC_M4",
                "footprint": "header_1x3",
                "x_mm": 48.26,
                "y_mm": 43.18,
                "rotation": 0,
                "pin_names": {"1": "SIG", "2": "5V", "3": "GND"},
                "nets": {"1": "PWM4", "2": "5V", "3": "GND"},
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
                "y_mm": 38.1,
                "rotation": 0,
                "pin_names": {"1": "5V", "2": "GND"},
                "nets": {"1": "5V", "2": "GND"},
            },
            {
                "ref": "R1",
                "value": "330R",
                "footprint": "resistor_tht",
                "x_mm": 22.86,
                "y_mm": 17.78,
                "rotation": 0,
                "pin_names": {"1": "1", "2": "2"},
                "nets": {"1": "5V", "2": "LED_A"},
            },
            {
                "ref": "D1",
                "value": "PWR_LED",
                "footprint": "led_tht",
                "x_mm": 35.56,
                "y_mm": 17.78,
                "rotation": 0,
                "pin_names": {"1": "A", "2": "K"},
                "nets": {"1": "LED_A", "2": "GND"},
            },
            {
                "ref": "C1",
                "value": "100uF",
                "footprint": "capacitor_tht",
                "x_mm": 22.86,
                "y_mm": 25.4,
                "rotation": 0,
                "pin_names": {"1": "+", "2": "-"},
                "nets": {"1": "5V", "2": "GND"},
            },
        ],
    }

    print("\n--- Building Populated Quad_FC_Shield (GND Pour + Top/Bottom 3D Preview) ---")
    print(pcb.design_board(
        project_name="Quad_FC_Shield",
        blueprint=quad_fc_blueprint,
        auto_route=True,
        open_preview=True,
        open_in_kicad=False,
        add_gnd_pour=True,
        pour_layers=("F.Cu", "B.Cu"),
    ))