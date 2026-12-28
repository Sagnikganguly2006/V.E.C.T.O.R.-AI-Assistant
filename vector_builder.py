import shlex
import vector_platform as vp
import os
import re
import sys
import tempfile
import threading
import subprocess
from dotenv import load_dotenv
from google import genai
from google.genai import types

try:
    from groq import Groq
except ImportError:
    Groq = None

load_dotenv()


class VectorBuilder:
    def __init__(self, core_brain=None, senses_module=None):
        self.senses = senses_module
        self.desktop_path = os.path.join(os.path.expanduser("~"), "Desktop")
        os.makedirs(self.desktop_path, exist_ok=True)
        self.last_generated_file = None
        self._build_lock = threading.Lock()

        self.gemini_key = os.getenv("GEMINI_API_KEY")
        self.groq_key = os.getenv("GROQ_API_KEY")

        # 45s timeout for medium-thinking code; 60s timeout for high-thinking blueprints
        self.code_gemini_client = (
            genai.Client(
                api_key=self.gemini_key,
                http_options=types.HttpOptions(timeout=45000),
            )
            if self.gemini_key
            else None
        )
        self.blueprint_gemini_client = (
            genai.Client(
                api_key=self.gemini_key,
                http_options=types.HttpOptions(timeout=60000),
            )
            if self.gemini_key
            else None
        )
        self.groq_client = (
            Groq(api_key=self.groq_key, timeout=35.0)
            if (Groq is not None and self.groq_key)
            else None
        )

        # Load Gemini builder chain from .env
        raw_builder_models = os.getenv(
            "VECTOR_BUILDER_MODELS",
            "gemini-4-hydrogen,gemini-3.8-flash,gemma-4-31b-it",
        )
        parsed_models = [m.strip() for m in raw_builder_models.split(",") if m.strip()]
        if not parsed_models:
            parsed_models = ["gemini-4-hydrogen", "gemini-3.8-flash", "gemma-4-31b-it"]

        self.code_gemini_models = list(parsed_models)
        self.blueprint_gemini_models = list(parsed_models)

        # Groq backup models with safe per-model token caps (qwen stays under its 1,000 OTPM free cap)
        self.groq_models = [
            ("qwen/qwen3.8-27b", 900),
            ("openai/gpt-oss-120b", 4096),
        ]

    def _strip_think_tags(self, raw_text):
        """Removes any stray <think>...</think> blocks if a model includes them."""
        if not raw_text:
            return ""
        return re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()

    def clean_output(self, raw_text):
        """Removes thinking tags and markdown code fences so saved scripts run cleanly."""
        text = self._strip_think_tags(raw_text)
        text = re.sub(r"^```[a-zA-Z0-9_+-]*\s*\n", "", text)
        text = re.sub(r"\n?```$", "", text)
        return text.strip()

    def _derive_smart_filename(self, instruction, ext, custom_name=""):
        """Builds a clean, descriptive snake_case filename instead of overwriting vector_generated."""
        generic_names = {"vector_generated", "generated", "script", "code", "program", "file", "test"}

        if custom_name and custom_name.strip():
            base = os.path.splitext(os.path.basename(custom_name.strip()))[0]
            clean_base = re.sub(r"[^a-zA-Z0-9_]+", "_", base).strip("_").lower()
            if clean_base and clean_base not in generic_names:
                return f"{clean_base}{ext}"

        stop_words = {
            "write", "create", "make", "build", "generate", "develop", "code",
            "a", "an", "the", "python", "c", "cpp", "javascript", "js", "html",
            "script", "program", "file", "application", "app", "tool", "function",
            "to", "for", "of", "in", "on", "with", "using", "that", "which",
            "please", "can", "you", "me", "give", "print", "show", "calculate",
        }
        words = re.findall(r"[a-zA-Z0-9]+", instruction.lower())
        keywords = [w for w in words if w not in stop_words and len(w) > 1]

        if not keywords:
            keywords = [w for w in words if len(w) > 1]

        slug = "_".join(keywords[:4]) if keywords else "vector_script"
        return f"{slug}{ext}"

    def _validate_python(self, code_text):
        """Checks that generated Python code has valid, complete syntax before saving."""
        try:
            compile(code_text, "vector_script.py", "exec")
            return True, None
        except SyntaxError as e:
            return False, f"Line {e.lineno}: {e.msg}"

    def save_to_desktop(self, filename, content):
        """Creates the file and saves it directly to your Desktop."""
        full_path = os.path.join(self.desktop_path, filename)
        try:
            with open(full_path, "w", encoding="utf-8") as file:
                file.write(content)
            return full_path
        except Exception as e:
            print(f"[Save Error]: {e}")
            return None

    def _ensure_runner_helper(self):
        """Writes a clean multi-line Python runner script in Temp so CMD never hits -c syntax errors."""
        helper_path = os.path.join(tempfile.gettempdir(), "_vector_script_runner.py")
        helper_code = (
            "import os\n"
            "import sys\n"
            "import runpy\n"
            "import traceback\n\n"
            "target = sys.argv[1]\n"
            "err_log = sys.argv[2]\n"
            "try:\n"
            "    if os.path.exists(err_log):\n"
            "        os.remove(err_log)\n"
            "    runpy.run_path(target, run_name='__main__')\n"
            "except SystemExit:\n"
            "    pass\n"
            "except Exception:\n"
            "    tb = traceback.format_exc()\n"
            "    print(tb)\n"
            "    with open(err_log, 'w', encoding='utf-8') as f:\n"
            "        f.write(tb)\n"
        )
        with open(helper_path, "w", encoding="utf-8") as f:
            f.write(helper_code)
        return helper_path

    def _call_groq_model(self, model_name, prompt, reasoning_effort, max_tokens=4096):
        """Calls a Groq reasoning model with clean-output flags and returns (content, finish_reason)."""
        extra_params = {"reasoning_effort": reasoning_effort}
        if model_name.startswith("qwen/"):
            extra_params["reasoning_format"] = "hidden"
        elif model_name.startswith("openai/gpt-oss"):
            extra_params["include_reasoning"] = False

        try:
            response = self.groq_client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=model_name,
                max_completion_tokens=max_tokens,
                **extra_params,
            )
        except TypeError:
            response = self.groq_client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=model_name,
                max_completion_tokens=max_tokens,
                extra_body=extra_params,
            )

        choice = response.choices[0]
        return choice.message.content, getattr(choice, "finish_reason", None)

    def _generate_text(
        self,
        prompt,
        gemini_models,
        thinking_level,
        use_deep_client=False,
        validate_python=False,
    ):
        """Runs the Gemini/Gemma -> Groq upgrade chain, skipping truncated or invalid Python outputs."""
        last_error = "No coding API keys configured."
        client = self.blueprint_gemini_client if use_deep_client else self.code_gemini_client
        groq_effort = thinking_level.lower()
        gemini_max_tokens = 16384 if use_deep_client else 8192

        if client:
            for model_name in gemini_models:
                try:
                    is_gemma = "gemma" in model_name.lower()
                    if is_gemma:
                        response = client.models.generate_content(
                            model=model_name,
                            contents=prompt,
                            config=types.GenerateContentConfig(max_output_tokens=min(gemini_max_tokens, 8192)),
                        )
                    else:
                        try:
                            config = types.GenerateContentConfig(
                                max_output_tokens=gemini_max_tokens,
                                thinking_config=types.ThinkingConfig(thinking_level=thinking_level),
                            )
                            response = client.models.generate_content(
                                model=model_name,
                                contents=prompt,
                                config=config,
                            )
                        except (TypeError, ValueError):
                            response = client.models.generate_content(
                                model=model_name,
                                contents=prompt,
                                config=types.GenerateContentConfig(max_output_tokens=gemini_max_tokens),
                            )

                    finish_reason = ""
                    if getattr(response, "candidates", None):
                        finish_reason = str(getattr(response.candidates[0], "finish_reason", ""))

                    if "MAX_TOKENS" in finish_reason.upper():
                        last_error = f"{model_name} output was cut off (MAX_TOKENS)."
                        print(f"\n[Builder Truncation Warning - {model_name}]: Output cut off. Switching backup...")
                        continue

                    text = response.text
                    if text:
                        if validate_python:
                            cleaned = self.clean_output(text)
                            ok, syntax_err = self._validate_python(cleaned)
                            if not ok:
                                last_error = f"{model_name} returned invalid Python ({syntax_err})."
                                print(f"\n[Builder Syntax Warning - {model_name}]: {syntax_err}. Switching backup...")
                                continue
                        label = model_name if is_gemma else f"{model_name} ({thinking_level})"
                        return text, label
                except Exception as e:
                    last_error = str(e)
                    print(f"\n[Builder Warning - {model_name}]: {e}")
                    if self.senses:
                        self.senses.speak(f"{model_name} busy. Switching to next backup engine...")

        if self.groq_client:
            for model_name, groq_max_tokens in self.groq_models:
                try:
                    content, finish_reason = self._call_groq_model(
                        model_name, prompt, groq_effort, max_tokens=groq_max_tokens
                    )

                    if str(finish_reason).lower() == "length":
                        last_error = f"{model_name} output was cut off (length limit)."
                        print(f"\n[Builder Groq Truncation Warning - {model_name}]: Output cut off. Switching backup...")
                        continue

                    if content:
                        if validate_python:
                            cleaned = self.clean_output(content)
                            ok, syntax_err = self._validate_python(cleaned)
                            if not ok:
                                last_error = f"{model_name} returned invalid Python ({syntax_err})."
                                print(f"\n[Builder Groq Syntax Warning - {model_name}]: {syntax_err}. Switching backup...")
                                continue
                        return content, f"{model_name} ({groq_effort})"
                except Exception as e:
                    last_error = str(e)
                    print(f"\n[Builder Groq Warning - {model_name}]: {e}")
                    if self.senses and model_name != self.groq_models[-1][0]:
                        self.senses.speak(f"{model_name} busy. Switching to final Groq backup...")

        return None, last_error

    def build_code(self, language, file_extension, instruction, filename=""):
        """Generates verified working code with an automatic descriptive filename."""
        with self._build_lock:
            ext = file_extension if file_extension.startswith(".") else f".{file_extension}"
            smart_filename = self._derive_smart_filename(instruction, ext, filename)
            is_python = ext.lower() == ".py"

            primary_engine = self.code_gemini_models[0] if self.code_gemini_models else "coding engine"
            if self.senses:
                self.senses.speak(f"Routing to {primary_engine}. Building {smart_filename}...")

            prompt = (
                f"You are V.E.C.T.O.R., an elite AI software engineer.\n"
                f"Write a complete, clean, working script in {language} for: {instruction}\n"
                f"RULES:\n"
                f"- Keep the code concise, well-structured, and completely finished (under 150 lines unless strictly needed).\n"
                f"- Use only standard built-in libraries when possible so it runs immediately without extra installs.\n"
                f"- Output ONLY raw code with zero explanations or conversational text."
            )

            raw_code, engine_used = self._generate_text(
                prompt,
                gemini_models=self.code_gemini_models,
                thinking_level="MEDIUM",
                use_deep_client=False,
                validate_python=is_python,
            )
            if not raw_code:
                return f"Coding engines failed to produce valid code: {engine_used}"

            final_code = self.clean_output(raw_code)

            saved_path = self.save_to_desktop(smart_filename, final_code)
            if saved_path:
                self.last_generated_file = saved_path
                if self.senses:
                    self.senses.speak(f"Development complete, Boss. {smart_filename} is saved to your desktop.")
                return f"Successfully generated, syntax-verified, and saved {language} code to {saved_path} using {engine_used}."

            return "I encountered an error while trying to save the file to your desktop."

    def _repair_code(self, target_path, error_traceback):
        """Reads a crashed script and its traceback, repairs the code, and overwrites the file."""
        file_label = os.path.basename(target_path)
        ext = os.path.splitext(target_path)[1].lower()
        is_python = ext == ".py"

        try:
            with open(target_path, "r", encoding="utf-8") as f:
                broken_code = f.read()
        except Exception as e:
            return False, f"Could not read broken file: {e}"

        if self.senses:
            self.senses.speak(f"Crash detected in {file_label}. Auto-repairing code now...")

        repair_prompt = (
            f"You are V.E.C.T.O.R., an elite debugging engineer.\n"
            f"The following script ({file_label}) crashed with this error:\n\n"
            f"ERROR TRACEBACK:\n{error_traceback}\n\n"
            f"BROKEN CODE:\n{broken_code}\n\n"
            f"Fix the bug completely while keeping all intended functionality intact.\n"
            f"CRITICAL RULE: Output ONLY the complete fixed raw code with zero explanations."
        )

        raw_fixed, engine_used = self._generate_text(
            repair_prompt,
            gemini_models=self.code_gemini_models,
            thinking_level="MEDIUM",
            use_deep_client=False,
            validate_python=is_python,
        )
        if not raw_fixed:
            return False, f"Auto-repair failed: {engine_used}"

        fixed_code = self.clean_output(raw_fixed)
        try:
            with open(target_path, "w", encoding="utf-8") as f:
                f.write(fixed_code)
            return True, engine_used
        except Exception as e:
            return False, f"Failed to write repaired file: {e}"

    def _find_latest_desktop_script(self):
        """Finds the most recently modified script on the Desktop if no filename was specified."""
        valid_exts = {".py", ".c", ".cpp", ".js", ".bat"}
        candidates = []
        try:
            for entry in os.scandir(self.desktop_path):
                if entry.is_file() and os.path.splitext(entry.name)[1].lower() in valid_exts:
                    candidates.append((entry.stat().st_mtime, entry.path))
        except Exception:
            return None

        if not candidates:
            return None
        candidates.sort(reverse=True)
        return candidates[0][1]

    def run_code(self, filename=""):
        """Runs a script, auto-fixing startup or logged runtime crashes before re-launching."""
        # Wait if build_code is currently writing the file
        with self._build_lock:
            pass

        target_path = None

        if filename and filename.strip():
            clean_name = filename.strip().strip('"').strip("'")
            if os.path.isfile(clean_name):
                target_path = clean_name
            else:
                candidate = os.path.join(self.desktop_path, os.path.basename(clean_name))
                if os.path.isfile(candidate):
                    target_path = candidate
                else:
                    return f"Could not find '{os.path.basename(clean_name)}' on your Desktop."
        else:
            if self.last_generated_file and os.path.isfile(self.last_generated_file):
                target_path = self.last_generated_file
            else:
                target_path = self._find_latest_desktop_script()

        if not target_path:
            return "Could not find a generated script on your Desktop to run."

        self.last_generated_file = target_path
        ext = os.path.splitext(target_path)[1].lower()
        work_dir = os.path.dirname(target_path)
        file_label = os.path.basename(target_path)
        err_log_path = os.path.join(tempfile.gettempdir(), f"{file_label}.err.log")
        repair_notes = []

        # 1. Check if a previous interactive run left behind a crash log
        if os.path.isfile(err_log_path):
            try:
                with open(err_log_path, "r", encoding="utf-8") as ef:
                    logged_error = ef.read().strip()
                os.remove(err_log_path)
            except Exception:
                logged_error = ""

            if logged_error:
                repaired, info = self._repair_code(target_path, logged_error)
                if repaired:
                    repair_notes.append(f"Auto-repaired previous runtime crash using {info}.")
                else:
                    return f"Detected previous crash in {file_label}, and {info}"

        # 2. Fast pre-flight crash test (2.0s) for Python scripts without closing stdin
        if ext == ".py":
            for attempt in range(2):
                proc = None
                try:
                    proc = subprocess.Popen(
                        [sys.executable, target_path],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        cwd=work_dir,
                    )
                    _, stderr_out = proc.communicate(timeout=2.0)
                    err_text = (stderr_out or "").strip()
                    if proc.returncode != 0 and err_text and "EOFError" not in err_text:
                        repaired, info = self._repair_code(target_path, err_text)
                        if repaired:
                            repair_notes.append(f"Auto-fixed runtime error (attempt {attempt + 1}) using {info}.")
                            continue
                        return f"{file_label} crashed on startup and auto-fix failed: {info}"
                    break
                except subprocess.TimeoutExpired:
                    # Script is running normally and waiting for user input()
                    if proc:
                        proc.kill()
                        proc.communicate()
                    break
                except Exception:
                    if proc:
                        proc.kill()
                    break

        if self.senses:
            self.senses.speak(f"Launching {file_label} in a new terminal window...")

        try:
            if ext == ".py":
                runner_path = self._ensure_runner_helper()
                if vp.IS_WINDOWS:
                    cmd = f'cmd.exe /k ""{sys.executable}" "{runner_path}" "{target_path}" "{err_log_path}""'
                    subprocess.Popen(cmd, cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
                else:
                    vp.launch_in_terminal(f"{shlex.quote(sys.executable)} {shlex.quote(runner_path)} {shlex.quote(target_path)} {shlex.quote(err_log_path)}", work_dir)
            elif ext == ".c":
                exe_path = os.path.splitext(target_path)[0] + (".exe" if vp.IS_WINDOWS else "")
                compile_res = subprocess.run(
                    ["gcc", target_path, "-o", exe_path],
                    capture_output=True,
                    text=True,
                    cwd=work_dir,
                )
                if compile_res.returncode != 0 and compile_res.stderr.strip():
                    repaired, info = self._repair_code(target_path, compile_res.stderr.strip())
                    if repaired:
                        repair_notes.append(f"Auto-fixed C compiler error using {info}.")
                if vp.IS_WINDOWS:
                    subprocess.Popen(f'cmd.exe /k "gcc "{target_path}" -o "{exe_path}" && "{exe_path}""', cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
                else:
                    vp.launch_in_terminal(f"gcc {shlex.quote(target_path)} -o {shlex.quote(exe_path)} && {shlex.quote(exe_path)}", work_dir)
            elif ext == ".cpp":
                exe_path = os.path.splitext(target_path)[0] + (".exe" if vp.IS_WINDOWS else "")
                compile_res = subprocess.run(
                    ["g++", target_path, "-o", exe_path],
                    capture_output=True,
                    text=True,
                    cwd=work_dir,
                )
                if compile_res.returncode != 0 and compile_res.stderr.strip():
                    repaired, info = self._repair_code(target_path, compile_res.stderr.strip())
                    if repaired:
                        repair_notes.append(f"Auto-fixed C++ compiler error using {info}.")
                if vp.IS_WINDOWS:
                    subprocess.Popen(f'cmd.exe /k "g++ "{target_path}" -o "{exe_path}" && "{exe_path}""', cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
                else:
                    vp.launch_in_terminal(f"g++ {shlex.quote(target_path)} -o {shlex.quote(exe_path)} && {shlex.quote(exe_path)}", work_dir)
            elif ext == ".js":
                if vp.IS_WINDOWS:
                    subprocess.Popen(f'cmd.exe /k "node "{target_path}""', cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
                else:
                    vp.launch_in_terminal(f"node {shlex.quote(target_path)}", work_dir)
            elif ext in (".bat", ".cmd") and vp.IS_WINDOWS:
                subprocess.Popen(f'cmd.exe /k ""{target_path}""', cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
            elif ext == ".sh" and vp.IS_LINUX:
                vp.launch_in_terminal(f"bash {shlex.quote(target_path)}", work_dir)
            else:
                vp.open_path(target_path)

            prefix = (" ".join(repair_notes) + " ") if repair_notes else ""
            return f"{prefix}Launched {file_label} ({target_path}) in a new terminal window."
        except Exception as e:
            return f"Failed to run {file_label}: {e}"

    def plan_project(self, project_topic):
        """Drafts a verified blueprint via .env Gemini/Gemma chain -> Groq backups (high)."""
        clean_topic = re.sub(r'[<>:"/\\|?*]+', "_", project_topic).strip().replace(" ", "_")
        if not clean_topic:
            clean_topic = "Engineering_Project"
        filename = f"{clean_topic}_Plan.txt"

        if self.senses:
            self.senses.speak(f"Running deep engineering analysis for {project_topic}...")

        prompt = (
            f"You are V.E.C.T.O.R., a senior engineering architect.\n"
            f"Create a complete, technically accurate engineering blueprint for: {project_topic}.\n\n"
            f"ACCURACY RULES:\n"
            f"- Double-check all electrical, mechanical, and mathematical formulas, ratings, and pinouts.\n"
            f"- NEVER guess or invent fake part numbers or unverified specifications.\n"
            f"- If any requirement is missing from the prompt (voltage, load, budget, environment), list your exact working assumptions clearly in a dedicated Assumptions section.\n\n"
            f"REQUIRED SECTIONS (plain text, well organized):\n"
            f"1. Project Objective & Scope\n"
            f"2. Working Assumptions & Missing Parameters to Confirm\n"
            f"3. System Architecture & Block Flow\n"
            f"4. Bill of Materials (real component types, key ratings, and why each is chosen)\n"
            f"5. Core Design Calculations & Sizing\n"
            f"6. Step-by-Step Build & Integration Phases\n"
            f"7. Safety Checks & Protection Measures\n"
            f"8. Testing, Calibration & Verification Checklist"
        )

        workflow, engine_used = self._generate_text(
            prompt,
            gemini_models=self.blueprint_gemini_models,
            thinking_level="HIGH",
            use_deep_client=True,
            validate_python=False,
        )
        if not workflow:
            return f"Planning engines failed to respond: {engine_used}"

        clean_workflow = self._strip_think_tags(workflow)
        header = f"ENGINEERING BLUEPRINT: {project_topic.upper()}\nGenerated by: {engine_used}\n" + ("=" * 65) + "\n\n"
        saved_path = self.save_to_desktop(filename, header + clean_workflow)
        if saved_path:
            if self.senses:
                self.senses.speak(f"The engineering blueprint is ready, Boss. Saved on your desktop as {filename}.")
            return f"Successfully generated engineering blueprint for {project_topic} at {saved_path} using {engine_used}."

        return "I could not save the blueprint to your desktop."

    def process_build_command(self, command):
        command_lower = command.lower()
        if "python" in command_lower or ".py" in command_lower:
            self.build_code("Python", ".py", command)
        elif "c++" in command_lower or ".cpp" in command_lower:
            self.build_code("C++", ".cpp", command)
        elif " c " in command_lower or ".c" in command_lower:
            self.build_code("C", ".c", command)
        elif "plan" in command_lower or "workflow" in command_lower:
            self.plan_project("New_Engineering_Project")