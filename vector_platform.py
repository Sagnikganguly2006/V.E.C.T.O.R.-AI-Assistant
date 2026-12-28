"""Cross-platform OS helpers for V.E.C.T.O.R. (Windows + Linux)."""

import ctypes
import glob
import os
from pathlib import Path
import shutil
import subprocess
import sys

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
VK_ESCAPE = 0x1B

_USER32 = ctypes.windll.user32 if IS_WINDOWS else None


def get_desktop_path() -> str:
    """Returns the current user's Desktop path."""
    return str(Path.home() / "Desktop")


def open_path(target_path: str) -> bool:
    """Opens a file, folder, or URI with the OS default handler."""
    target = str(target_path)
    try:
        if IS_WINDOWS:
            os.startfile(target)  # type: ignore[attr-defined]
            return True
        if IS_LINUX:
            subprocess.Popen(
                ["xdg-open", target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
    except Exception:
        return False
    return False


def find_app_browser() -> str | None:
    """Finds a Chromium-based browser supporting --app= mode."""
    if IS_WINDOWS:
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
        return None

    for cmd in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "brave-browser",
        "microsoft-edge",
    ):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def find_browser() -> str | None:
    """Finds any supported desktop browser executable."""
    app_browser = find_app_browser()
    if app_browser:
        return app_browser
    if IS_LINUX:
        for cmd in ("vivaldi", "firefox", "librewolf"):
            found = shutil.which(cmd)
            if found:
                return found
    return None


def open_in_app_window(target_path: str) -> bool:
    """Opens a local HTML/image/plot file in a chromeless app window, or default viewer."""
    browser = find_app_browser()
    if browser:
        try:
            resolved = Path(target_path).resolve()
            uri = resolved.as_uri() if resolved.exists() else str(target_path)
            kwargs = {} if IS_WINDOWS else {"start_new_session": True}
            subprocess.Popen(
                [browser, f"--app={uri}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **kwargs,
            )
            return True
        except Exception:
            pass
    return open_path(target_path)


def find_kicad_tool(tool_name: str) -> str | None:
    """Finds kicad-cli, kicad GUI, or Python with pcbnew on Windows or Linux."""
    if IS_WINDOWS:
        patterns = [
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "KiCad", "*", "bin", tool_name),
            os.path.join(r"C:\Program Files\KiCad", "*", "bin", tool_name),
            os.path.join(r"C:\Program Files (x86)\KiCad", "*", "bin", tool_name),
        ]
        matches = []
        for pat in patterns:
            matches.extend(glob.glob(pat))
        for path in sorted(matches, reverse=True):
            if os.path.isfile(path):
                return path
        return shutil.which(tool_name)

    base = tool_name[:-4] if tool_name.lower().endswith(".exe") else tool_name
    if base.lower() in ("python", "python3"):
        # Use system python3 so Debian's apt-installed pcbnew module is available.
        if os.path.isfile("/usr/bin/python3"):
            return "/usr/bin/python3"
        return shutil.which("python3")
    return shutil.which(base)


def get_ltspice_prefix() -> str:
    """Returns the Wine prefix directory used for LTspice on Linux."""
    return os.environ.get("LTSPICE_WINEPREFIX", str(Path.home() / ".ltspice"))


def find_ltspice() -> str | None:
    """Finds the LTspice executable on Windows or inside Linux Wine prefixes."""
    if IS_WINDOWS:
        candidates = [
            os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Programs\ADI\LTspice\LTspice.exe"),
            r"C:\Program Files\ADI\LTspice\LTspice.exe",
            r"C:\Program Files\LTC\LTspiceXVII\XVIIx64.exe",
            r"C:\Program Files (x86)\LTC\LTspiceIV\scad3.exe",
        ]
        for path in candidates:
            if path and os.path.isfile(path):
                return path
        return None

    prefixes = [get_ltspice_prefix(), str(Path.home() / ".wine")]
    rel_paths = [
        ("drive_c", "Program Files", "ADI", "LTspice", "LTspice.exe"),
        ("drive_c", "Program Files", "LTC", "LTspiceXVII", "XVIIx64.exe"),
        ("drive_c", "Program Files (x86)", "LTC", "LTspiceIV", "scad3.exe"),
    ]
    for prefix in prefixes:
        for parts in rel_paths:
            candidate = os.path.join(prefix, *parts)
            if os.path.isfile(candidate):
                return candidate
    return None


def build_ltspice_command(ltspice_exe: str, args: list[str]) -> tuple[list[str], dict[str, str] | None]:
    """Builds the subprocess command and env dict to run LTspice natively or via Wine."""
    if IS_WINDOWS:
        return [ltspice_exe, *args], None
    wine_bin = shutil.which("wine") or "wine"
    env = os.environ.copy()
    env["WINEPREFIX"] = get_ltspice_prefix()
    env["WINEDEBUG"] = "-all"
    return [wine_bin, ltspice_exe, *args], env


def find_trash_tool() -> str | None:
    """Returns the available Linux CLI trash helper, if any."""
    if not IS_LINUX:
        return None
    for cmd in ("gio", "trash-put"):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def move_to_trash(target_path: str) -> tuple[bool, str]:
    """Moves a file or folder to the OS Trash / Recycle Bin."""
    target = Path(target_path)
    if not target.exists():
        return False, "File or folder does not exist."

    if IS_WINDOWS:
        safe = str(target).replace("'", "''")
        method = "DeleteDirectory" if target.is_dir() else "DeleteFile"
        ps_script = (
            "Add-Type -AssemblyName Microsoft.VisualBasic; "
            f"[Microsoft.VisualBasic.FileIO.FileSystem]::{method}('{safe}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
        )
        res = subprocess.run(["powershell", "-Command", ps_script], capture_output=True, text=True)
        if res.returncode == 0:
            return True, f"Moved {target.name} to the Recycle Bin."
        return False, res.stderr.strip() or "PowerShell Recycle Bin move failed."

    tool = find_trash_tool()
    if tool and os.path.basename(tool) == "gio":
        res = subprocess.run([tool, "trash", str(target)], capture_output=True, text=True)
        if res.returncode == 0:
            return True, f"Moved {target.name} to Trash."
    elif tool:
        res = subprocess.run([tool, str(target)], capture_output=True, text=True)
        if res.returncode == 0:
            return True, f"Moved {target.name} to Trash."

    # Pure-Python fallback into the standard Linux Trash folder.
    trash_files = Path.home() / ".local" / "share" / "Trash" / "files"
    trash_files.mkdir(parents=True, exist_ok=True)
    dest = trash_files / target.name
    counter = 1
    while dest.exists():
        dest = trash_files / f"{target.stem}_{counter}{target.suffix}"
        counter += 1
    shutil.move(str(target), str(dest))
    return True, f"Moved {target.name} to Trash."


def find_terminal() -> str | None:
    """Finds a graphical terminal emulator for running generated scripts."""
    if IS_WINDOWS:
        return "cmd.exe"
    for cmd in ("gnome-terminal", "x-terminal-emulator", "kgx", "ptyxis", "konsole", "xfce4-terminal", "xterm"):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def get_vscode_cmd() -> str | None:
    """Finds the VS Code CLI executable."""
    found = shutil.which("code")
    if found:
        return found
    if IS_WINDOWS:
        for path in (
            os.path.join(os.environ.get("LocalAppData", ""), r"Programs\Microsoft VS Code\Code.exe"),
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), r"Microsoft VS Code\Code.exe"),
            os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), r"Microsoft VS Code\Code.exe"),
        ):
            if path and os.path.isfile(path):
                return path
    return None


def is_escape_pressed() -> bool:
    """Checks if Escape is pressed (global check on Windows; safe no-op on Linux)."""
    if _USER32 is None:
        return False
    try:
        return bool(_USER32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
    except Exception:
        return False


def launch_in_terminal(shell_cmd: str, cwd: str) -> bool:
    """Launches a command in a new Linux terminal window that stays open after exit."""
    term = find_terminal()
    if not term:
        return False
    wrapped = f'{shell_cmd}; echo ""; read -n 1 -s -r -p "Press any key to close..."'
    base = os.path.basename(term)
    if base in ("gnome-terminal", "kgx", "ptyxis"):
        cmd = [term, "--", "bash", "-lc", wrapped]
    else:
        cmd = [term, "-e", "bash", "-lc", wrapped]
    subprocess.Popen(cmd, cwd=cwd, start_new_session=True)
    return True


def find_vosk_model_dir() -> str | None:
    """Finds a local Vosk English model directory for offline Linux wake-word."""
    env_dir = os.environ.get("VECTOR_VOSK_MODEL", "").strip()
    candidates = [
        env_dir,
        str(Path.home() / ".cache" / "vector-vosk" / "vosk-model-small-en-us-0.15"),
        str(Path.home() / ".local" / "share" / "vosk" / "model"),
    ]
    for cand in candidates:
        if cand and os.path.isdir(cand):
            return cand
    return None


def wait_for_linux_wake_word(
    sample_rate: int = 16000,
    phrases: tuple[str, ...] = ("hey vector", "hello vector", "wake up vector", "okay vector", "vector"),
    on_status=None,
) -> str:
    """Blocks until a wake phrase is heard via Vosk, or returns 'unavailable:...'."""
    model_dir = find_vosk_model_dir()
    if not model_dir:
        return "unavailable:vosk model not found"
    try:
        import json as _json
        import sounddevice as _sd
        from vosk import KaldiRecognizer, Model, SetLogLevel
    except Exception as exc:
        return f"unavailable:{exc}"

    try:
        SetLogLevel(-1)
        model = Model(model_dir)
        grammar = _json.dumps([*phrases, "[unk]"])
        rec = KaldiRecognizer(model, float(sample_rate), grammar)

        def _emit(msg: str):
            if callable(on_status):
                try:
                    on_status(msg)
                except Exception:
                    pass

        with _sd.RawInputStream(
            samplerate=sample_rate,
            blocksize=4000,
            dtype="int16",
            channels=1,
        ) as stream:
            _emit("READY")
            while True:
                data, overflowed = stream.read(4000)
                if overflowed:
                    continue
                raw = bytes(data)
                if rec.AcceptWaveform(raw):
                    text = (_json.loads(rec.Result()).get("text") or "").strip().lower()
                    if any(p in text for p in phrases):
                        _emit("WAKE")
                        return "voice"
                else:
                    partial = (_json.loads(rec.PartialResult()).get("partial") or "").strip().lower()
                    if any(p in partial for p in phrases):
                        _emit("WAKE")
                        return "voice"
    except Exception as exc:
        return f"unavailable:{exc}"
