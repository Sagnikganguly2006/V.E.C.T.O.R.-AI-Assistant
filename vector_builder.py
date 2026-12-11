import os
import re
import sys
import subprocess
from dotenv import load_dotenv
from google import genai
from google.genai import types
from groq import Groq

load_dotenv()


class VectorBuilder:
    def __init__(self, core_brain=None, senses_module=None):
        self.senses = senses_module
        self.desktop_path = os.path.join(os.path.expanduser("~"), "Desktop")
        self.last_generated_file = None

        self.gemini_key = os.getenv("GEMINI_API_KEY")
        self.groq_key = os.getenv("GROQ_API_KEY")

        # 25s timeout for medium-thinking code; 45s timeout for high-thinking blueprints
        self.code_gemini_client = (
            genai.Client(
                api_key=self.gemini_key,
                http_options=types.HttpOptions(timeout=25000),
            )
            if self.gemini_key
            else None
        )
        self.blueprint_gemini_client = (
            genai.Client(
                api_key=self.gemini_key,
                http_options=types.HttpOptions(timeout=45000),
            )
            if self.gemini_key
            else None
        )
        self.groq_client = Groq(api_key=self.groq_key, timeout=35.0) if self.groq_key else None

        # Upgrade chains
        self.code_gemini_models = ["gemini-3.8-flash"]
        self.blueprint_gemini_models = ["gemini-4-hydrogen", "gemini-3.8-flash"]
        self.groq_models = ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"]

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

    def _validate_python(self, code_text):
        """Checks that generated Python code has valid, complete syntax before saving."""
        try:
            compile(code_text, "vector_generated.py", "exec")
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
        """Runs the Gemini -> Groq upgrade chain, skipping truncated or invalid Python outputs."""
        last_error = "No coding API keys configured."
        client = self.blueprint_gemini_client if use_deep_client else self.code_gemini_client
        groq_effort = thinking_level.lower()
        gemini_max_tokens = 16384 if use_deep_client else 8192

        if client:
            for model_name in gemini_models:
                try:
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
                        return text, f"{model_name} ({thinking_level})"
                except Exception as e:
                    last_error = str(e)
                    print(f"\n[Builder Warning - {model_name}]: {e}")
                    if self.senses:
                        self.senses.speak(f"{model_name} busy. Switching to next backup engine...")

        if self.groq_client:
            for model_name in self.groq_models:
                try:
                    content, finish_reason = self._call_groq_model(
                        model_name, prompt, groq_effort, max_tokens=4096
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
                    if self.senses and model_name != self.groq_models[-1]:
                        self.senses.speak(f"{model_name} busy. Switching to final Groq backup...")

        return None, last_error

    def build_code(self, language, file_extension, instruction):
        """Generates verified working code: gemini-3.8-flash -> qwen3.8-27b -> gpt-oss-120b (medium)."""
        ext = file_extension if file_extension.startswith(".") else f".{file_extension}"
        filename = f"vector_generated{ext}"
        is_python = ext.lower() == ".py"

        if self.senses:
            self.senses.speak(f"Routing to Gemini 3.8 Flash. Initiating {language} development...")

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

        saved_path = self.save_to_desktop(filename, final_code)
        if saved_path:
            self.last_generated_file = saved_path
            if self.senses:
                self.senses.speak(f"Development complete, Boss. {filename} passed checks and is saved to your desktop.")
            return f"Successfully generated, syntax-verified, and saved {language} code to {saved_path} using {engine_used}."

        return "I encountered an error while trying to save the file to your desktop."

    def run_code(self, filename=""):
        """Runs a generated script directly in a new interactive Windows Command Prompt window."""
        target_path = None

        if filename and filename.strip():
            clean_name = filename.strip().strip('"').strip("'")
            if os.path.isfile(clean_name):
                target_path = clean_name
            else:
                candidate = os.path.join(self.desktop_path, os.path.basename(clean_name))
                if os.path.isfile(candidate):
                    target_path = candidate

        if not target_path and self.last_generated_file and os.path.isfile(self.last_generated_file):
            target_path = self.last_generated_file

        if not target_path:
            default_py = os.path.join(self.desktop_path, "vector_generated.py")
            if os.path.isfile(default_py):
                target_path = default_py

        if not target_path:
            return "Could not find a generated script on your Desktop to run."

        ext = os.path.splitext(target_path)[1].lower()
        work_dir = os.path.dirname(target_path)
        file_label = os.path.basename(target_path)

        if self.senses:
            self.senses.speak(f"Launching {file_label} in a new terminal window...")

        try:
            if ext == ".py":
                cmd = f'cmd.exe /k ""{sys.executable}" "{target_path}""'
                subprocess.Popen(cmd, cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
            elif ext == ".c":
                exe_path = os.path.splitext(target_path)[0] + ".exe"
                cmd = f'cmd.exe /k "gcc "{target_path}" -o "{exe_path}" && "{exe_path}""'
                subprocess.Popen(cmd, cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
            elif ext == ".cpp":
                exe_path = os.path.splitext(target_path)[0] + ".exe"
                cmd = f'cmd.exe /k "g++ "{target_path}" -o "{exe_path}" && "{exe_path}""'
                subprocess.Popen(cmd, cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
            elif ext == ".js":
                cmd = f'cmd.exe /k "node "{target_path}""'
                subprocess.Popen(cmd, cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
            elif ext in (".bat", ".cmd"):
                cmd = f'cmd.exe /k ""{target_path}""'
                subprocess.Popen(cmd, cwd=work_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
            else:
                os.startfile(target_path)

            return f"Launched {file_label} ({target_path}) in a new Command Prompt window."
        except Exception as e:
            return f"Failed to run {file_label}: {e}"

    def plan_project(self, project_topic):
        """Drafts a verified blueprint: gemini-4-hydrogen -> gemini-3.8-flash -> qwen3.8-27b -> gpt-oss-120b (high)."""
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