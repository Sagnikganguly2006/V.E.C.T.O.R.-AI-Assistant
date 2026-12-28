import os
import re
import subprocess
import textwrap
import time
from pathlib import Path
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from dotenv import load_dotenv
from google import genai
from google.genai import types

try:
    from PyLTSpice import RawRead
except ImportError:
    try:
        from spicelib import RawRead
    except ImportError:
        RawRead = None

load_dotenv()


def _load_model_list(env_key: str, default_csv: str) -> list:
    raw = os.getenv(env_key, default_csv)
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or [m.strip() for m in default_csv.split(",") if m.strip()]


def _format_plot_title(title: str, max_width: int = 62) -> str:
    clean = re.sub(r"\s+", " ", (title or "Circuit")).strip()
    if len(clean) > 90:
        clean = clean[:87].rsplit(" ", 1)[0] + "..."
    return textwrap.fill(clean, width=max_width)


class VectorSpice:
    """
    Offline datasheet-level circuit simulation engine powered by LTspice + PyLTSpice.
    Supports transient (.tran), AC Bode (.ac), DC sweep (.dc), noise (.noise),
    and temperature sweeps (.step temp) with automatic netlist repair and clean plotting.
    """

    def __init__(self, senses_module=None):
        self.senses = senses_module
        self.sim_root = os.path.join(os.path.expanduser("~"), "Desktop", "VECTOR_Simulations")
        os.makedirs(self.sim_root, exist_ok=True)

        self.ltspice_exe = self._find_ltspice()
        self.viewer_browser = self._find_viewer_browser()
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
            "VECTOR_SPICE_MODELS",
            "gemini-3.1-flash-lite,gemma-4-31b-it,gemma-4-26b-a4b-it",
        )

    def _find_ltspice(self) -> str:
        candidates = [
            os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Programs\ADI\LTspice\LTspice.exe"),
            r"C:\Program Files\ADI\LTspice\LTspice.exe",
            r"C:\Program Files\LTC\LTspiceXVII\XVIIx64.exe",
            r"C:\Program Files (x86)\LTC\LTspiceIV\scad3.exe",
        ]
        for path in candidates:
            if path and os.path.isfile(path):
                return path
        return ""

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

    def _open_plot_cleanly(self, plot_path: str) -> None:
        if not plot_path or not os.path.isfile(plot_path):
            return
        try:
            if self.viewer_browser:
                file_uri = Path(plot_path).resolve().as_uri()
                subprocess.Popen(
                    [self.viewer_browser, f"--app={file_uri}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                os.startfile(plot_path)
        except Exception:
            try:
                os.startfile(plot_path)
            except Exception:
                pass

    def _read_text_safely(self, path: str) -> str:
        if not path or not os.path.isfile(path):
            return ""
        raw_bytes = open(path, "rb").read()
        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw_bytes.decode("utf-16", errors="ignore")
        for enc in ("utf-8", "cp1252", "latin-1"):
            try:
                return raw_bytes.decode(enc)
            except Exception:
                continue
        return raw_bytes.decode("utf-8", errors="ignore")

    def _clean_netlist(self, text: str, title: str = "VECTOR_Sim") -> str:
        clean = (text or "").strip()
        fenced = re.search(r"```(?:spice|cir|net|text)?\s*([\s\S]*?)```", clean, re.IGNORECASE)
        if fenced:
            clean = fenced.group(1).strip()

        lines = [ln.rstrip() for ln in clean.splitlines() if ln.strip()]
        if not lines:
            return ""
        if not lines[0].startswith("*"):
            lines.insert(0, f"* {title}")
        if not any(ln.strip().lower() == ".end" for ln in lines):
            lines.append(".end")
        return "\n".join(lines) + "\n"

    def _query_llm(self, prompt: str, system_instruction: str) -> str:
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
                            temperature=0.1,
                        ),
                    )
                    if resp.text and resp.text.strip():
                        return resp.text.strip()
                except Exception as err:
                    last_err = err
                    err_low = str(err).lower()
                    if any(tok in err_low for tok in transient_markers) and retry_idx < 2:
                        wait_s = 2 * (retry_idx + 1)
                        if self.senses:
                            self.senses.speak(f"Model {model_name} busy; retrying in {wait_s}s...")
                        time.sleep(wait_s)
                        continue
                    break
        raise RuntimeError(f"All SPICE generation models failed: {last_err}")

    def _generate_netlist(self, goal: str, error_feedback: str = "", previous_netlist: str = "") -> str:
        system_instruction = (
            "You are an expert Electrical Engineer writing clean, runnable LTspice (.cir) netlists.\n"
            "STRICT RULES:\n"
            "1. Output ONLY the raw SPICE netlist text (no explanations or markdown outside the netlist).\n"
            "2. Line 1 MUST start with '* ' as a title comment. Final line MUST be '.end'.\n"
            "3. Ground node MUST be named '0'. Use descriptive node names like 'in', 'out', 'vcc', 'mid'.\n"
            "4. Use built-in LTspice syntax and standard models that always exist without external files:\n"
            "   - Diodes: e.g. D1 in out D1N4148 with '.model D1N4148 D(Is=2.52n Rs=0.568 N=1.752 Cjo=4p M=0.4 tt=20n)'\n"
            "   - NPN/PNP BJTs: define explicit '.model 2N2222 NPN(Is=14.34f Bf=255.9 Vaf=74.03)'\n"
            "   - MOSFETs: define explicit '.model IRF540N VDMOS(Rg=3 Vto=4 Rd=44m Rs=10m Kp=30)'\n"
            "   - Op-amps: use a realistic voltage-controlled macromodel or clean finite-gain/rail-limited subcircuit so simulation NEVER fails on missing library files.\n"
            "5. Analysis directives:\n"
            "   - Transient: '.tran <stop>' (e.g. '.tran 0 2m 0 1u')\n"
            "   - AC / Bode / Resonance: include 'AC 1' on the input source and '.ac dec 200 <fstart> <fstop>'\n"
            "   - Temperature / Thermal test: add '.step temp 25 85 30' (or requested temps)\n"
            "   - Noise analysis: '.noise V(out) V1 dec 100 10 1Meg'\n"
            "6. Add useful '.meas' statements when helpful (e.g. Vout peak-to-peak, RMS current, power dissipation).\n"
            "7. Avoid floating nodes (every node needs a DC path to ground 0)."
        )

        if error_feedback and previous_netlist:
            prompt = (
                f"ORIGINAL GOAL: {goal}\n\n"
                f"PREVIOUS NETLIST THAT FAILED IN LTSPICE:\n{previous_netlist}\n\n"
                f"LTSPICE ERROR LOG:\n{error_feedback}\n\n"
                "Fix every error and return ONLY the corrected raw LTspice netlist."
            )
        else:
            prompt = f"Write a complete, self-contained LTspice (.cir) netlist for this request:\n{goal}"

        raw_out = self._query_llm(prompt, system_instruction)
        return self._clean_netlist(raw_out, title=goal[:60])

    def _parse_log_info(self, log_text: str) -> dict:
        fatal_lines = []
        measurements = []
        step_labels = []

        for line in log_text.splitlines():
            s = line.strip()
            low = s.lower()
            if any(k in low for k in ("fatal error", "unknown subcircuit", "can't find definition", "singular matrix", "syntax error", "missing node")):
                fatal_lines.append(s)
            elif low.startswith(".step "):
                step_labels.append(s.replace(".step ", "").strip())
            elif re.match(r"^[a-zA-Z0-9_]+:\s+.+=", s):
                measurements.append(s)

        return {
            "fatal_errors": fatal_lines,
            "measurements": measurements[:12],
            "step_labels": step_labels,
        }

    def _pick_default_traces(self, all_traces: list, requested_traces=None) -> list:
        axis_names = {"time", "frequency", "freq"}
        available = [t for t in all_traces if t.lower() not in axis_names]
        if not available:
            return []

        if requested_traces:
            picked = []
            for req in requested_traces:
                rlow = req.strip().lower()
                match = next((t for t in available if t.lower() == rlow), None)
                if not match:
                    match = next((t for t in available if rlow in t.lower()), None)
                if match and match not in picked:
                    picked.append(match)
            if picked:
                return picked[:4]

        priority = []
        for pattern in ("v(out)", "v(vout)", "v(in)", "v(vin)", "onoise_spectrum", "i(r1)", "i(l1)", "i(c1)"):
            m = next((t for t in available if t.lower() == pattern), None)
            if m and m not in priority:
                priority.append(m)

        for t in available:
            if t.lower().startswith("v(") and t not in priority:
                priority.append(t)
        for t in available:
            if t not in priority:
                priority.append(t)
        return priority[:3]

    def _analyze_and_plot(self, raw_path: str, log_info: dict, plot_path: str, title: str, requested_traces=None) -> dict:
        if RawRead is None:
            return {"summary": "PyLTSpice is not installed; cannot parse .raw waveforms.", "plot_path": ""}

        raw = RawRead(raw_path)
        plot_name = (raw.get_plot_name() or "").lower()
        trace_names = list(raw.get_trace_names())
        steps = list(raw.get_steps()) or [0]
        chosen = self._pick_default_traces(trace_names, requested_traces)
        step_labels = log_info.get("step_labels", [])
        safe_title = _format_plot_title(title)

        is_ac = "ac analysis" in plot_name or (trace_names and trace_names[0].lower() == "frequency" and "noise" not in plot_name)
        is_noise = "noise" in plot_name

        stats_lines = []
        plt.style.use("dark_background")

        if is_ac and chosen:
            fig, (ax_mag, ax_ph) = plt.subplots(2, 1, figsize=(10, 6.8), sharex=True)
            fig.suptitle(f"LTspice AC Bode Analysis: {safe_title}", fontsize=11.5, fontweight="bold", y=0.97)

            for tname in chosen:
                tr = raw.get_trace(tname)
                for s_idx in steps:
                    freq = np.real(raw.get_axis(s_idx))
                    wave = tr.get_wave(s_idx)
                    mag_db = 20.0 * np.log10(np.maximum(np.abs(wave), 1e-15))
                    phase_deg = np.angle(wave, deg=True)
                    lbl = f"{tname}" + (f" ({step_labels[s_idx]})" if s_idx < len(step_labels) else (f" [step {s_idx}]" if len(steps) > 1 else ""))

                    ax_mag.semilogx(freq, mag_db, label=lbl, linewidth=1.8)
                    ax_ph.semilogx(freq, phase_deg, label=lbl, linewidth=1.4)

                    peak_i = int(np.argmax(mag_db))
                    peak_db = float(mag_db[peak_i])
                    peak_f = float(freq[peak_i])
                    stats_lines.append(f"{lbl}: peak = {peak_db:.2f} dB at {peak_f:.2f} Hz")

            ax_mag.set_ylabel("Magnitude (dB)")
            ax_mag.grid(True, which="both", alpha=0.25)
            ax_mag.legend(loc="best", fontsize=8)
            ax_ph.set_ylabel("Phase (deg)")
            ax_ph.set_xlabel("Frequency (Hz)")
            ax_ph.grid(True, which="both", alpha=0.25)
            if len(steps) > 1 or len(chosen) > 1:
                ax_ph.legend(loc="best", fontsize=8)
            fig.tight_layout(rect=[0.0, 0.0, 1.0, 0.91])
            fig.savefig(plot_path, dpi=150, bbox_inches="tight", pad_inches=0.14)
            plt.close(fig)

        elif is_noise and chosen:
            fig, ax = plt.subplots(figsize=(10, 5.4))
            fig.suptitle(f"LTspice Noise Spectral Density: {safe_title}", fontsize=11.5, fontweight="bold", y=0.97)

            for tname in chosen:
                tr = raw.get_trace(tname)
                for s_idx in steps:
                    freq = np.real(raw.get_axis(s_idx))
                    wave = np.abs(tr.get_wave(s_idx))
                    lbl = f"{tname}" + (f" ({step_labels[s_idx]})" if s_idx < len(step_labels) else "")
                    ax.loglog(freq, np.maximum(wave, 1e-18), label=lbl, linewidth=1.8)
                    stats_lines.append(f"{lbl}: max = {np.max(wave):.3e} V/rtHz, min = {np.min(wave):.3e} V/rtHz")

            ax.set_xlabel("Frequency (Hz)")
            ax.set_ylabel("Noise Density (V/√Hz)")
            ax.grid(True, which="both", alpha=0.25)
            ax.legend(loc="best", fontsize=8)
            fig.tight_layout(rect=[0.0, 0.0, 1.0, 0.91])
            fig.savefig(plot_path, dpi=150, bbox_inches="tight", pad_inches=0.14)
            plt.close(fig)

        else:
            n_sub = max(1, len(chosen))
            fig, axes = plt.subplots(n_sub, 1, figsize=(10, 3.0 * n_sub + 1.2), sharex=True)
            if n_sub == 1:
                axes = [axes]
            fig.suptitle(f"LTspice Simulation: {safe_title}", fontsize=11.5, fontweight="bold", y=0.97)
            x_label = trace_names[0] if trace_names else "X"

            for ax, tname in zip(axes, chosen):
                tr = raw.get_trace(tname)
                for s_idx in steps:
                    xdata = np.real(raw.get_axis(s_idx))
                    ydata = np.real(tr.get_wave(s_idx))
                    lbl = f"{tname}" + (f" ({step_labels[s_idx]})" if s_idx < len(step_labels) else (f" [step {s_idx}]" if len(steps) > 1 else ""))
                    ax.plot(xdata, ydata, label=lbl, linewidth=1.7)

                    ymin = float(np.min(ydata))
                    ymax = float(np.max(ydata))
                    yrms = float(np.sqrt(np.mean(np.square(ydata))))
                    unit = "V" if tname.lower().startswith("v(") else ("A" if tname.lower().startswith("i(") else "")
                    stats_lines.append(f"{lbl}: min={ymin:.4g}{unit}, max={ymax:.4g}{unit}, RMS={yrms:.4g}{unit}")

                ax.set_ylabel(tname)
                ax.grid(True, alpha=0.25)
                ax.legend(loc="best", fontsize=8)

            axes[-1].set_xlabel(f"{x_label} (s)" if x_label.lower() == "time" else x_label)
            fig.tight_layout(rect=[0.0, 0.0, 1.0, 0.91])
            fig.savefig(plot_path, dpi=150, bbox_inches="tight", pad_inches=0.14)
            plt.close(fig)

        return {
            "plot_name": plot_name,
            "trace_names": trace_names,
            "steps": len(steps),
            "stats": stats_lines[:10],
            "plot_path": plot_path if os.path.isfile(plot_path) else "",
        }

    def run_simulation(
        self,
        goal: str = "",
        netlist: str = "",
        project_name: str = "",
        traces=None,
        open_plot: bool = True,
        open_in_ltspice: bool = False,
    ) -> str:
        if not self.ltspice_exe:
            return "LTspice.exe was not found. Install LTspice first via: winget install -e --id AnalogDevices.LTspice"
        if RawRead is None:
            return "PyLTSpice is not installed. Run: pip install PyLTSpice matplotlib numpy"

        clean_goal = (goal or "").strip()
        raw_netlist = (netlist or "").strip()
        if not clean_goal and not raw_netlist:
            return "Provide either a circuit description (goal) or a raw SPICE netlist."

        slug_src = project_name or clean_goal or "spice_sim"
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", slug_src).strip("_")[:32] or "spice_sim"
        run_dir = os.path.join(self.sim_root, f"{slug}_{time.strftime('%H%M%S')}")
        os.makedirs(run_dir, exist_ok=True)
        cir_path = os.path.join(run_dir, f"{slug}.cir")
        raw_path = os.path.join(run_dir, f"{slug}.raw")
        log_path = os.path.join(run_dir, f"{slug}.log")
        plot_path = os.path.join(run_dir, f"{slug}_plot.png")

        if self.senses:
            self.senses.speak(f"Preparing LTspice simulation for {slug}...")

        try:
            current_netlist = (
                self._clean_netlist(raw_netlist, title=slug)
                if raw_netlist
                else self._generate_netlist(clean_goal)
            )
        except Exception as e:
            return f"Failed to generate LTspice netlist: {e}"

        max_attempts = 2 if not raw_netlist else 1
        log_info = {"fatal_errors": [], "measurements": [], "step_labels": []}

        for attempt in range(1, max_attempts + 1):
            with open(cir_path, "w", encoding="utf-8") as f:
                f.write(current_netlist)

            if self.senses:
                self.senses.speak(f"Running LTspice batch engine (attempt {attempt}/{max_attempts})...")

            try:
                subprocess.run(
                    [self.ltspice_exe, "-b", cir_path],
                    cwd=run_dir,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            except subprocess.TimeoutExpired:
                return f"LTspice timed out after 60s. Netlist saved at: {cir_path}"
            except Exception as e:
                return f"Failed to launch LTspice: {e}"

            log_text = self._read_text_safely(log_path)
            log_info = self._parse_log_info(log_text)

            if os.path.isfile(raw_path) and not log_info["fatal_errors"]:
                break

            if attempt < max_attempts:
                err_msg = "\n".join(log_info["fatal_errors"]) or log_text[-800:] or "No .raw output file created."
                if self.senses:
                    self.senses.speak("LTspice flagged a netlist error. Auto-repairing and retrying...")
                try:
                    current_netlist = self._generate_netlist(
                        clean_goal,
                        error_feedback=err_msg,
                        previous_netlist=current_netlist,
                    )
                except Exception as repair_err:
                    return f"LTspice error and auto-repair failed: {repair_err}"
            else:
                err_summary = "; ".join(log_info["fatal_errors"]) or "No .raw file produced."
                return f"LTspice simulation failed: {err_summary}. Check log: {log_path}"

        try:
            parsed = self._analyze_and_plot(
                raw_path=raw_path,
                log_info=log_info,
                plot_path=plot_path,
                title=clean_goal[:60] or slug,
                requested_traces=traces,
            )
        except Exception as e:
            return f"LTspice ran and produced {raw_path}, but reading/plotting failed: {e}"

        if open_plot and parsed.get("plot_path"):
            self._open_plot_cleanly(parsed["plot_path"])
        if open_in_ltspice:
            try:
                subprocess.Popen([self.ltspice_exe, cir_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        lines = [
            f"LTspice simulation complete ({parsed.get('plot_name', 'SPICE')}, {parsed.get('steps', 1)} step(s)).",
            f"Files saved in: {run_dir}",
        ]
        if parsed.get("stats"):
            lines.append("Key Results:\n- " + "\n- ".join(parsed["stats"]))
        if log_info.get("measurements"):
            lines.append("SPICE Measurements (.meas):\n- " + "\n- ".join(log_info["measurements"]))
        if parsed.get("plot_path"):
            lines.append(f"Graph opened: {parsed['plot_path']}")
        return "\n".join(lines)


if __name__ == "__main__":
    engine = VectorSpice()
    print("Detected LTspice:", engine.ltspice_exe or "NOT FOUND")
    print("Detected Plot Viewer:", engine.viewer_browser or "Windows Default")
    sample_rlc = """* Series RLC AC Bode & Resonance Check (100 Ohm, 10 mH, 100 nF)
V1 in 0 AC 1
R1 in n1 100
L1 n1 n2 10m
C1 n2 0 100n
.ac dec 200 100 100k
.end
"""
    print(engine.run_simulation(
        goal="Series RLC Resonance Bode Plot",
        netlist=sample_rlc,
        project_name="RLC_Resonance_Test",
        traces=["V(n2)", "I(R1)"],
        open_plot=True,
    ))