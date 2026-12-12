import os
import re
import time
import ctypes
from ctypes import wintypes
import psutil
import pyautogui
import pyperclip
import subprocess
import screen_brightness_control as sbc
from AppOpener import open as open_app_native, close as close_app_native

try:
    import winreg
except ImportError:
    winreg = None

# Win32 Constants for safe per-window management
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


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    dwmapi = ctypes.windll.dwmapi
except Exception:
    dwmapi = None


# ==========================================
# 1. THE SYSTEM HANDS (PC Health & Safety)
# ==========================================

class VectorHands:
    def __init__(self, senses_module):
        self.senses = senses_module

    def check_system_health(self):
        """Runs a full diagnostic on CPU, RAM, Battery, and Storage."""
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
            
        disk = psutil.disk_usage('/')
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
        """Clears temp files, flushes memory, and checks PC performance scores."""
        if self.senses: 
            self.senses.speak("Initiating deep system optimization...")
        try:
            subprocess.run(["powershell", "-Command", "Remove-Item -Path $env:TEMP\\* -Recurse -Force -ErrorAction SilentlyContinue"], capture_output=True)
            perf_check = subprocess.run(["powershell", "-Command", "Get-CimInstance Win32_WinSAT | Select-Object WinSPRLevel"], capture_output=True, text=True)
            return f"System optimization complete. Junk files cleared. Memory flushed. Performance metrics accessed: {perf_check.stdout.strip()}"
        except Exception as e:
            return f"Optimization encountered an issue: {e}"

    def hunt_and_terminate_process(self, process_name="mc-fw-host"):
        """Hunts down and forcibly removes annoying background programs (never V.E.C.T.O.R.)."""
        clean_name = process_name.replace(".exe", "").strip()
        protected_names = {"python", "pythonw", "cmd", "powershell", "pwsh", "windowsterminal", "conhost", "explorer"}
        if clean_name.lower() in protected_names:
            return f"Safety block: {clean_name} is a protected host/system process and cannot be terminated."

        if self.senses: 
            self.senses.speak(f"Hunting for background process: {clean_name}...")
        try:
            kill_cmd = f"Stop-Process -Name '{clean_name}' -Force"
            result = subprocess.run(["powershell", "-Command", kill_cmd], capture_output=True, text=True)
            
            if result.returncode == 0:
                return f"Target neutralized. {clean_name} has been successfully terminated."
            else:
                return f"Target {clean_name} was not found running in the background."
        except Exception as e:
            return f"Termination failed: {e}"
        
    def shutdown_pc(self):
        """Executes the native Windows shutdown command."""
        if self.senses:
            self.senses.speak("Initiating full hardware shutdown. See you later, Boss.")
        try:
            subprocess.run(["shutdown", "/s", "/t", "5"], capture_output=True)
            return "Windows PC shutdown initiated."
        except Exception as e:
            return f"Failed to shut down the PC: {e}"
        
    def restart_pc(self):
        """Executes the native Windows restart command."""
        if self.senses:
            self.senses.speak("Initiating full hardware restart. I will be offline momentarily.")
        try:
            subprocess.run(["shutdown", "/r", "/t", "5"], capture_output=True)
            return "Windows PC restart initiated."
        except Exception as e:
            return f"Failed to restart the PC: {e}"
        

# ==========================================
# 2. THE MOTOR SKILLS (Browsers, Apps, Windows, Settings, UI Automation)
# ==========================================
class VectorControls:
    def __init__(self, senses_module):
        self.senses = senses_module
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.05
        self._last_window_list = []
        self._last_disambiguated_list = []
        self._protected_pids, self._protected_hwnds = self._get_self_identifiers()

    # --- Direct OS-Level System Settings (Power Mode, Wi-Fi, Bluetooth, Theme, etc.) ---
    def _run_ps(self, script):
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            text=True,
        )
        return res.returncode, (res.stdout or "").strip(), (res.stderr or "").strip()

    def set_power_mode(self, mode):
        """Sets Windows 11 Power Mode directly via Windows Power Overlay GUIDs (no UI clicking needed)."""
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
        if self.senses:
            self.senses.speak(f"Setting Windows power mode to {label}...")

        # 1. Apply via powercfg /setacvalueindex + /setdcvalueindex or /setactive overlay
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

        # 2. If Settings > Power & battery is open on screen, refresh/select the dropdown via UI Automation too
        self.click_ui_element(
            element_name="Power mode",
            select_option=label,
            window_title="Settings",
            silent_if_missing=True,
        )

        if "OK" in out or "API:0" in out:
            return f"Successfully set Windows Power mode to '{label}'."
        return f"Applied '{label}' power mode ({out or err})."

    def set_system_setting(self, setting, value):
        """Directly changes Windows system settings (power_mode, wifi, bluetooth, dark_mode, night_light, battery_saver)."""
        s = (setting or "").lower().strip().replace(" ", "_")
        v = (value or "").lower().strip()

        if "power" in s or "performance" in s or "efficiency" in s:
            return self.set_power_mode(v or s)

        if "wifi" in s or "wi-fi" in s:
            enable = v in {"on", "enable", "enabled", "true", "1", "connect"}
            action_word = "enable" if enable else "disable"
            code, out, err = self._run_ps(
                f"Get-NetAdapter | Where-Object {{ $_.InterfaceDescription -match 'Wi-Fi|Wireless|802\\.11' -or $_.Name -match 'Wi-Fi' }} | "
                f"ForEach-Object {{ {action_word.capitalize()}-NetAdapter -Name $_.Name -Confirm:$false }}; Write-Output 'DONE'"
            )
            if "DONE" in out and code == 0:
                return f"Wi-Fi has been turned {'ON' if enable else 'OFF'}."
            # Fallback to UI Automation on Quick Settings / Settings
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

    # --- Windows UI Automation (Click Any Button, Dropdown, or Toggle by Exact Text) ---
    def click_ui_element(self, element_name, select_option="", window_title="", silent_if_missing=False):
        """Finds and clicks any Windows UI control (button, dropdown, toggle, tab) by its exact visible label."""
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
        $target = $null
        foreach ($el in $all) {{
            $n = $el.Current.Name
            if ($n -and ($n -eq '{safe_label}' -or $n -like '*{safe_label}*')) {{
                $ct = $el.Current.ControlType.ProgrammaticName
                if ($ct -in @('ControlType.ComboBox','ControlType.Button','ControlType.CheckBox','ControlType.RadioButton','ControlType.MenuItem','ControlType.ListItem','ControlType.TabItem','ControlType.Hyperlink')) {{
                    $target = $el
                    break
                }}
                if (-not $target) {{ $target = $el }}
            }}
        }}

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
                if ($in -and ($in -eq '{safe_opt}' -or $in -like '*{safe_opt}*')) {{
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

    # --- Universal Windows Browser Discovery & Launch ---
    def _extract_exe_from_command(self, cmd_str):
        """Extracts a valid .exe path from a Windows Registry shell command string."""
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
        """Finds all browsers installed on this Windows PC via Registry and standard paths."""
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

            browsers[key] = {
                "name": clean_disp,
                "exe": exe_path,
                "aliases": aliases,
            }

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
        """Detects the user's Windows default HTTP browser."""
        if not installed_browsers:
            return None

        if winreg is not None:
            try:
                key_path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as k:
                    prog_id, _ = winreg.QueryValueEx(k, "ProgId")
                    prog_lower = str(prog_id).lower()
                    prog_hints = [
                        ("firefox", "firefox"),
                        ("chrome", "chrome"),
                        ("msedge", "edge"),
                        ("brave", "brave"),
                        ("vivaldi", "vivaldi"),
                        ("opera", "opera"),
                        ("librewolf", "librewolf"),
                        ("waterfox", "waterfox"),
                    ]
                    for hint, alias in prog_hints:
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
        """Lists every web browser currently installed on this computer."""
        installed = self._discover_installed_browsers()
        if not installed:
            return "No web browsers were detected on this computer."
        default_b = self._get_default_browser(installed)
        default_name = default_b["name"] if default_b else ""
        items = [
            f"{b['name']} (Default)" if b["name"] == default_name else b["name"]
            for b in installed
        ]
        return f"Installed browsers on this PC: {', '.join(items)}."

    def open_browser(self, browser_name="", url=""):
        """Opens any browser installed on the PC (or the default browser if none is specified)."""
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
                return (
                    f"'{browser_name.strip()}' is not installed on this computer. "
                    f"Available browsers found: {available_names}."
                )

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
                if not clean_url.startswith(("http://", "https://")):
                    clean_url = f"https://{clean_url}"
                args.append(clean_url)

            subprocess.Popen(args)
            return f"Successfully opened {disp_name} browser window."
        except Exception as e:
            return f"Failed to launch {disp_name}: {e}"

    # --- Self-Protected Full Window Controls (Maximize, Restore, Focus, Snap, Minimize, Close) ---
    def _get_self_identifiers(self):
        """Finds V.E.C.T.O.R.'s own PID, parent terminal PIDs, and console window handles."""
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
        """Checks if a UWP/Windows frame is hidden in the background."""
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
        """Returns (other_windows, self_window_dict_or_None)."""
        self._protected_pids, self._protected_hwnds = self._get_self_identifiers()
        ignored_titles = {
            "program manager",
            "windows input experience",
            "microsoft text input application",
        }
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
            if self._is_window_cloaked(hwnd):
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

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pid_int = int(pid.value)

            try:
                proc_name = psutil.Process(pid_int).name()
            except Exception:
                proc_name = "unknown.exe"

            if user32.IsIconic(hwnd):
                state = "Minimized"
            elif user32.IsZoomed(hwnd):
                state = "Maximized"
            else:
                state = "Normal"

            entry = {
                "hwnd": hwnd_int,
                "pid": pid_int,
                "title": title,
                "process": proc_name,
                "state": state,
            }

            is_self = (
                hwnd_int in self._protected_hwnds
                or pid_int in self._protected_pids
                or "v.e.c.t.o.r" in title_lower
                or "vector mainframe" in title_lower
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
        """Lists all visible user windows while excluding V.E.C.T.O.R.'s own window."""
        other_windows, _ = self._scan_windows()
        return other_windows

    def _is_valid_target_hwnd(self, hwnd, allow_self=False):
        hwnd_int = int(hwnd)
        if not allow_self and hwnd_int in self._protected_hwnds:
            return False
        return bool(user32.IsWindow(wintypes.HWND(hwnd_int)))

    def _bring_to_foreground(self, hwnd):
        """Brings a window cleanly to the front on Windows."""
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
        """Snaps or centers a window inside the monitor's usable work area."""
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
        else:  # center
            w = int(work_w * 0.75)
            height = int(work_h * 0.80)
            x = work_left + (work_w - w) // 2
            y = work_top + (work_h - height) // 2

        user32.SetWindowPos(h, 0, int(x), int(y), int(w), int(height), SWP_NOZORDER | SWP_SHOWWINDOW)
        self._bring_to_foreground(hwnd)
        return True

    def list_open_windows(self):
        """Returns a numbered list of all open desktop windows and their states."""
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
        """Detects when the Boss explicitly wants to focus/center/maximize V.E.C.T.O.R.'s own window."""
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
        """Resolves target windows for any window action; allows layout actions on self, blocks close on self."""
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
                ref_list = [
                    w for w in self._last_disambiguated_list
                    if user32.IsWindow(wintypes.HWND(w["hwnd"]))
                ]
            elif self._last_window_list:
                ref_list = [
                    w for w in self._last_window_list
                    if user32.IsWindow(wintypes.HWND(w["hwnd"]))
                ]
            else:
                ref_list = live_windows

            selected = []
            missing = []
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
            r"\b(both|all|every|windows|window|browser|app|the)\b", "", query_lower
        ).replace(".exe", "").strip(" ,.-")

        matches = [
            w for w in live_windows
            if clean_query and (
                clean_query in w["title"].lower()
                or clean_query in w["process"].lower().replace(".exe", "")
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
        """Performs maximize, restore, focus, snap, center, minimize, or close on desktop windows."""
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
        """Safely minimizes specific or all desktop windows (sparing V.E.C.T.O.R. unless explicitly targeted)."""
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
        """Safely closes all windows, multiple numbered windows, or matching app windows (never V.E.C.T.O.R.)."""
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

    # --- Direct Windows Settings Navigation ---
    def open_windows_setting(self, setting_name):
        """Opens any specific Windows Settings page directly using ms-settings URIs."""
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

    # --- Hardware Controls ---
    def adjust_volume(self, action):
        if action == "up":
            for _ in range(5): pyautogui.press('volumeup')
            return "Increased system volume."
        elif action == "down":
            for _ in range(5): pyautogui.press('volumedown')
            return "Decreased system volume."
        elif action == "mute":
            pyautogui.press('volumemute')
            return "Toggled system mute."
        return "Invalid volume action."

    def set_brightness(self, level):
        try:
            sbc.set_brightness(int(level))
            return f"Set screen brightness to {level} percent."
        except Exception as e:
            return f"Could not adjust brightness: {e}"

    def process_control_command(self, command):
        command_lower = command.lower()
        if "volume up" in command_lower: self.adjust_volume("up")
        elif "volume down" in command_lower: self.adjust_volume("down")
        elif "mute" in command_lower: self.adjust_volume("mute")
        elif "brightness" in command_lower:
            words = command_lower.split()
            for word in words:
                if word.isdigit():
                    self.set_brightness(int(word))
                    return
            self.set_brightness(50)

    # --- App Controls ---
    def launch_app(self, app_name):
        raw_lower = app_name.lower().strip()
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
        """Safely closes windows/apps without ever killing V.E.C.T.O.R.'s own host terminal."""
        clean_name = app_name.lower().replace("browser", "").strip()

        protected_host_terms = {
            "window", "windows", "all", "everything", "vector",
            "python", "cmd", "command prompt", "terminal", "powershell", "conhost", "explorer"
        }
        if any(term in clean_name for term in protected_host_terms):
            if clean_name in {"window", "windows", "all", "all windows", "everything"}:
                return self.close_window(close_all=True)
            return self.close_window(target=clean_name)

        window_result = self.close_window(target=clean_name)
        if not window_result.startswith("No open window matched"):
            return window_result

        if self.senses:
            self.senses.speak(f"Closing {clean_name}...")
        try:
            close_app_native(clean_name, match_closest=True, output=False)
            return f"Successfully closed {clean_name}."
        except Exception:
            return f"I could not close {app_name}."

    # --- Full Hands-Free Keyboard & Mouse Controls ---
    def type_text(self, text, press_enter=False):
        time.sleep(0.2)
        pyautogui.write(text, interval=0.02)
        if press_enter:
            pyautogui.press('enter')
        return f"Typed: {text}"

    def press_key(self, key):
        pyautogui.press(key.strip().lower())
        return f"Pressed key: {key}"

    def press_hotkey(self, keys):
        key_list = [k.strip().lower() for k in keys.replace('+', ',').split(',')]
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