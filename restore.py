#!/usr/bin/env python3
"""
Universal Restore Tool - Import
Restores data exported by migrate.py
Features: GUI, sync, network, Chrome, AD, AI reporting
"""

import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from tkinter import *
from tkinter import ttk, messagebox, filedialog
from pathlib import Path
from common import (
    get_script_dir, setup_directories, setup_logging, create_log_function,
    checked_directory, validate_copy, sync_copy, calculate_sha256, load_config, save_config, IS_WINDOWS, IS_MAC
)

# --- Setup ---
SCRIPT_DIR = get_script_dir()
DATA_DIR = SCRIPT_DIR / "Data"
CONFIG_FILE = SCRIPT_DIR / "restore_config.json"


# Initialize log function (will be updated when GUI is created)
log = None

DATA_ROOT = None

# --- Config ---
def load_restore_config():
    default_config = {"source_os": "", "items": {}}
    return load_config(CONFIG_FILE, default_config)

config = load_restore_config()

def save_restore_config():
    config["source_os"] = source_var.get()
    config["items"] = {key: var.get() for key, var in item_vars.items()}
    save_config(CONFIG_FILE, config, log)

# --- Detect Source OS ---
def detect_source():
    win = DATA_DIR / "Windows"
    mac = DATA_DIR / "Mac"
    if (win / "UserFiles").exists():
        return "Windows"
    elif (mac / "UserFiles").exists():
        return "Mac"
    return ""

# --- Integrity Verification ---
def verify_all_files():
    log("Starting pre-restore integrity check...")
    baseline_file = Path(DATA_ROOT) / "hashes.json"
    if not baseline_file.exists():
        log("No integrity baseline found. Skipping file verification.", "warning")
        return True
    try:
        import json
        expected_hashes = json.load(open(baseline_file))
        log(f"Found baseline for {len(expected_hashes)} files. Verifying...")
        passed = True
        for rel_path, expected in expected_hashes.items():
            full_path = DATA_ROOT / rel_path.replace(chr(92), "/")
            if not full_path.resolve().is_relative_to(DATA_ROOT.resolve()):
                raise ValueError("Invalid baseline path")
            if not full_path.exists():
                log(f"❌ Missing file: {rel_path}", "error")
                passed = False
                continue
            actual = calculate_sha256(full_path)
            if not actual:
                log(f"❌ Read failed: {rel_path}", "error")
                passed = False
                continue
            if actual.lower() != expected.lower():
                log(f"❌ CORRUPTED: {rel_path}", "error")
                log(f"   Expected: {expected[:16]}...", "error")
                log(f"   Actual:   {actual[:16]}...", "error")
                passed = False
        if passed:
            log("✅ All migrated files are intact.", "info")
        else:
            log("❌ One or more files are missing or corrupted!", "error")
        return passed
    except Exception as e:
        log(f"Verification failed: {e}", "error")
        return False
def verify_disk_image():
    image_dir = Path(DATA_ROOT) / "DiskImage"
    if not image_dir.exists():
        log("No disk image found. Skipping image verification.")
        return True
    verified = True
    for img in image_dir.iterdir():
        if img.suffix.lower() not in {".img", ".gz", ".vhd", ".vhdx", ".dmg"}:
            continue
        if not img.is_file():
            continue
        hash_file = img.with_suffix(img.suffix + ".sha256")
        if not hash_file.exists():
            log(f"No hash file for {img.name}. Cannot verify.", "warning")
            continue
        expected = hash_file.read_text().split()[0].strip()
        actual = calculate_sha256(img)
        if not actual:
            log(f"❌ Read failed: {img.name}", "error")
            verified = False
            continue
        if actual.lower() == expected.lower():
            log(f"✅ {img.name} — OK")
        else:
            log(f"❌ {img.name} — CORRUPTED!", "error")
            verified = False
    return verified

# --- AI Summary Generator ---
def generate_ai_summary(log_text, is_export=False):
    try:
        exe = SCRIPT_DIR / "Assets" / "llama" / ("llama-mac" if IS_MAC else "llama.exe")
        model = SCRIPT_DIR / "Assets" / "llama" / "model.gguf"

        if not exe.exists():
            raise FileNotFoundError("llama executable not found")
        if not model.exists():
            raise FileNotFoundError("model.gguf not found")

        action = "migration" if is_export else "restore"
        prompt = f"Summarize {action} process: {log_text[-2000:]}. Keep it professional and user-friendly."

        cmd = [
            str(exe), "--model", str(model),
            "--prompt", prompt,
            "--n-predict", "150",
            "--temp", "0.3",
            "--threads", "6"
        ]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        output = result.stdout.strip()

        if output and len(output) > 50:
            return output.split("Prompt:")[-1].strip()[:500]
        else:
            raise Exception("LLM returned no meaningful output")

    except Exception as e:
        log(f"Local LLM failed: {e}. Using smart template.", "warning")

    # Fallback Template
    has_files = "User files restored" in log_text
    has_appdata = "AppData / Preferences restored" in log_text
    has_wifi = "Wi-Fi profiles imported" in log_text
    has_chrome = "Chrome installed" in log_text
    has_errors = "error" in log_text.lower()

    summary = "The data restore was completed successfully. "
    items = []
    if has_files: items.append("your personal files")
    if has_appdata: items.append("application settings")
    if has_wifi: items.append("Wi-Fi network profiles")
    if has_chrome: items.append("Google Chrome")

    if items:
        summary += "We restored " + ", ".join(items[:-1])
        if len(items) > 1:
            summary += f", and {items[-1]}"
        else:
            summary += f" {items[-1]}"
        summary += ". "

    if has_wifi:
        summary += "Your Wi-Fi networks are ready for automatic connection. "
    if has_chrome:
        summary += "Chrome is installed for a consistent browsing experience. "
    if has_errors:
        summary += "There were some errors — please check the log. "
    else:
        summary += "No issues were detected during the transfer. "
    summary += "You can now log in and continue working as before."
    return summary

# --- Generate HTML Report ---
def generate_report(is_export=False):
    try:
        from datetime import datetime
        report_dir = SCRIPT_DIR / "Reports"
        report_dir.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        user = os.getlogin()
        mode = "migration" if is_export else "restore"
        report_path = report_dir / f"{mode}_{user}_{timestamp}.html"

        log_text = ""
        if Path(log_path).exists():
            log_text = Path(log_path).read_text().replace('\n', '<br>')

        ai_summary = generate_ai_summary(log_text, is_export=is_export)

        html = f"""<!DOCTYPE html>
<html>
<head>
    <title>{mode.title()} Report</title>
    <style>
        body {{ font-family: Arial, sans-serif; margin: 40px; }}
        h1, h2 {{ color: #2c3e50; }}
        .summary {{ background: #f8f9fa; padding: 15px; border-radius: 8px; }}
        pre {{ background: #f4f4f4; padding: 10px; border-radius: 5px; overflow: auto; }}
        .success {{ color: green; }}
        .error {{ color: red; }}
        table {{ width: 100%; border-collapse: collapse; margin: 20px 0; }}
        th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
        th {{ background: #007BFF; color: white; }}
    </style>
</head>
<body>
    <h1>📊 {mode.title().replace('I', 'I')} Report</h1>
    <div class="summary">
        <p><strong>User:</strong> {user}</p>
        <p><strong>Date:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
        <p><strong>Status:</strong> <span class="success">✅ Completed Successfully</span></p>
    </div>
    <h2>🤖 AI-Powered Summary</h2>
    <p>{ai_summary}</p>
    <h2>📋 Summary</h2>
    <table>
        <tr><th>Task</th><th>Status</th></tr>
        <tr><td>User Files</td><td>✅ {'Restored' if item_vars['Files'].get() else 'Skipped'}</td></tr>
        <tr><td>AppData / Preferences</td><td>✅ {'Restored' if item_vars['AppData'].get() else 'Skipped'}</td></tr>
        <tr><td>Settings (Registry/Plist)</td><td>✅ {'Applied' if item_vars['Settings'].get() else 'Skipped'}</td></tr>
        <tr><td>Wallpaper</td><td>✅ {'Applied' if item_vars['Wallpaper'].get() else 'Skipped'}</td></tr>
        <tr><td>Wi-Fi Profiles</td><td>✅ {'Imported' if item_vars['WiFi'].get() else 'Skipped'}</td></tr>
        <tr><td>Mail Data</td><td>✅ {'Restored' if item_vars['Mail'].get() else 'Skipped'}</td></tr>
        <tr><td>Network Settings</td><td>✅ {'Applied' if item_vars['Network'].get() else 'Skipped'}</td></tr>
        <tr><td>Google Chrome</td><td>✅ {'Installed' if item_vars['Chrome'].get() else 'Skipped'}</td></tr>
        <tr><td>Active Directory</td><td>✅ {'Joined' if item_vars['AD'].get() else 'Skipped'}</td></tr>
    </table>
    <h2>📝 Full Log</h2>
    <pre>{log_text}</pre>
</body>
</html>"""

        Path(report_path).write_text(html, encoding='utf-8')
        log(f"📊 Report generated: {report_path}")
        return report_path

    except Exception as e:
        log(f"Report generation failed: {e}", "error")
        return None

# --- Restore Functions ---
def recovery_name(path):
    return re.search(r"\.(prev|incoming)-\d{8}-\d{6}-[a-f0-9]{32}$", path.name)
def restore_plan(source, home, selected):
    # Merge broad folders by file so unselected data and unrelated files survive.
    actions = []
    def copy(src, dest, whole=False):
        if recovery_name(src):
            return
        directory = checked_directory(src)
        if not src.resolve().is_relative_to(source.resolve()):
            raise ValueError(f"Source escapes migration data: {src}")
        if dest.is_relative_to(home) and not dest.resolve().is_relative_to(home.resolve()):
            raise ValueError(f"Redirected destination: {dest}")
        validate_copy(src, dest)
        if source.resolve().is_relative_to(dest.resolve()) or dest.resolve().is_relative_to(source.resolve()):
            raise ValueError(f"Destination overlaps migration data: {dest}")
        if dest.exists() and directory != dest.is_dir():
            raise ValueError(f"File/directory conflict: {dest}")
        if directory and not whole:
            children = list(src.iterdir())
            for child in children:
                copy(child, dest / child.name)
            if children or dest.exists():
                return
        mode = "Replace (keep .prev-*)" if dest.exists() else "Create"
        actions.append((f"{mode}: {src} -> {dest}", apply_copy, (src, dest)))
    def command(description, *args):
        actions.append((description, run_command, args))
    if selected & {"Files", "Desktop"}:
        folder = source / "UserFiles"
        if folder.exists() and checked_directory(folder):
            for item in folder.iterdir():
                name = item.name.casefold()
                if name in {"appdata", "library", "local settings"}:
                    continue
                if ("Desktop" if name == "desktop" else "Files") in selected:
                    copy(item, home / item.name)
    if "AppData" in selected and IS_WINDOWS:
        for name, key in (("Roaming", "APPDATA"), ("Local", "LOCALAPPDATA")):
            folder = source / "AppData" / name
            if folder.exists() and checked_directory(folder):
                for item in folder.iterdir():
                    dest = Path(os.environ[key]) / item.name
                    if item.name.casefold() == "microsoft" and checked_directory(item):
                        for child in item.iterdir():
                            if child.name.casefold() not in {"outlook", "windows"}:
                                copy(child, dest / child.name)
                    else:
                        copy(item, dest)
    if IS_MAC:
        for key, name in (("AppData", "Preferences"), ("Settings", "PlistSettings")):
            if key in selected:
                for plist in (source / name).glob("*.plist"):
                    if not recovery_name(plist):
                        copy(plist, home / "Library" / "Preferences" / plist.name)
    registry = source / "UserRegistry.reg"
    if "Settings" in selected and IS_WINDOWS and registry.is_file():
        command(f"Import {registry} into Windows registry", "reg", "import", str(registry))
    wallpaper = source / "Wallpaper.jpg"
    if "Wallpaper" in selected and wallpaper.is_file():
        if IS_WINDOWS:
            dest = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Themes/TranscodedWallpaper"
            copy(wallpaper, dest)
            command(f"Set HKCU desktop wallpaper to {dest}", "reg", "add", r"HKCU\Control Panel\Desktop",
                    "/v", "Wallpaper", "/t", "REG_SZ", "/d", str(dest), "/f")
            command("Refresh desktop", "rundll32.exe", "user32.dll,UpdatePerUserSystemParameters")
        elif IS_MAC:
            dest = home / "Pictures/Migrated-Wallpaper.jpg"
            copy(wallpaper, dest)
            command(f"Set Finder desktop picture to {dest}", "osascript", "-e",
                    'on run argv\ntell application "Finder" to set desktop picture to POSIX file (item 1 of argv)\nend run', str(dest))
    if "Mail" in selected:
        if IS_WINDOWS and (source / "OutlookData").is_dir():
            copy(source / "OutlookData", Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Outlook", whole=True)
        elif IS_MAC and (source / "MailData").is_dir():
            copy(source / "MailData", home / "Library/Containers/com.apple.mail/Data", whole=True)
    if "WiFi" in selected:
        if IS_WINDOWS:
            for xml in (source / "WiFiProfiles").glob("*.xml"):
                command(f"Import {xml} for all Windows users", "netsh", "wlan", "add", "profile", f"filename={xml}", "user=all")
        elif IS_MAC and (source / "WiFiProfiles.txt").is_file():
            profiles = source / "WiFiProfiles.txt"
            command(f"Import {profiles} into network settings", "networksetup", "-import", str(profiles))
    if "Network" in selected:
        hosts = source / "Network/hosts"
        if hosts.is_file():
            copy(hosts, Path("C:/Windows/System32/drivers/etc/hosts" if IS_WINDOWS else "/etc/hosts"))
        drives = source / "Network/MappedDrives.txt"
        if drives.is_file():
            for share in re.findall(r'\\\\\S+' if IS_WINDOWS else r'smb://\S+', drives.read_text())[:3]:
                if IS_WINDOWS:
                    command(f"Map {share} to Z:", "net", "use", "Z:", share, "/persistent:yes")
                elif IS_MAC:
                    command(f"Mount {share} in Finder", "open", share)
    if "Chrome" in selected:
        target = Path(os.environ["PROGRAMFILES"]) / "Google/Chrome/Application/chrome.exe" if IS_WINDOWS else Path("/Applications/Google Chrome.app")
        if not target.exists():
            actions.append((f"Install Chrome from Assets or Google via temporary storage -> {target}", install_chrome, ()))
    profile = source / "ActiveDirectory/AD_Profile.txt"
    if "AD" in selected and IS_WINDOWS and profile.is_file():
        actions.append((f"Join this computer to the domain in {profile}", join_domain, ()))
    return actions
def apply_copy(src, dest):
    sync_copy(src, dest, log)


def run_command(*args):
    subprocess.run(args, check=True, timeout=30)
def install_chrome():
    if not item_vars["Chrome"].get():
        return
    log("Installing Google Chrome...")
    try:
        if IS_WINDOWS:
            chrome_path = Path(os.environ["PROGRAMFILES"]) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if chrome_path.exists():
                log("Chrome already installed.")
                return
            assets = SCRIPT_DIR / "Assets"
            installer = assets / "Chrome-Windows.exe"
            if not installer.exists():
                url = "https://dl.google.com/chrome/install/latest/chrome_installer.exe"
                installer = Path(tempfile.gettempdir()) / "chrome_installer.exe"
                log("Downloading Chrome...")
                urllib.request.urlretrieve(url, installer)
            log("Installing...")
            subprocess.run([str(installer), '/quiet', '/install'], check=True, timeout=300)
            if "temp" in str(installer):
                installer.unlink(missing_ok=True)
        elif IS_MAC:
            chrome_path = Path("/Applications/Google Chrome.app")
            if chrome_path.exists():
                log("Chrome already installed.")
                return
            assets = SCRIPT_DIR / "Assets"
            dmg = assets / "Chrome-Mac.dmg"
            if not dmg.exists():
                url = "https://dl.google.com/chrome/mac/universal/stable/GGRM/googlechrome.dmg"
                dmg = Path(tempfile.gettempdir()) / "GoogleChrome.dmg"
                log("Downloading Chrome DMG...")
                urllib.request.urlretrieve(url, dmg)
            mount_point = Path("/Volumes/Google Chrome")
            subprocess.run(['hdiutil', 'attach', str(dmg), '-mountpoint', str(mount_point), '-quiet'], check=True, timeout=30)
            app_src = mount_point / "Google Chrome.app"
            try:
                sync_copy(app_src, chrome_path, log)
            finally:
                subprocess.run(['hdiutil', 'detach', str(mount_point), '-quiet'], check=True, timeout=10)
            if "temp" in str(dmg):
                dmg.unlink()
        log("✅ Chrome installed.")
    except Exception as e:
        raise RuntimeError(f"Chrome install failed: {e}") from e

def join_domain():
    if not item_vars["AD"].get():
        return
    log("Joining Active Directory domain...")
    ad_dir = Path(DATA_ROOT) / "ActiveDirectory"
    if not ad_dir.exists():
        log("No AD profile found.", "warning")
        return
    try:
        if IS_WINDOWS:
            profile_file = ad_dir / "AD_Profile.txt"
            if not profile_file.exists():
                log("AD profile missing.", "error")
                return
            content = profile_file.read_text()
            domain_line = [l for l in content.splitlines() if "Domain:" in l]
            if not domain_line:
                log("Domain not found in profile.", "error")
                return
            domain = domain_line[0].split(":", 1)[1].strip()
            username = os.getlogin()
            def prompt_creds():
                win = Toplevel(root)
                win.title("Domain Join")
                Label(win, text=f"Joining domain: {domain}").pack(pady=10)
                Label(win, text="Domain Admin Username:").pack()
                user_var = StringVar()
                Entry(win, textvariable=user_var, width=30).pack()
                Label(win, text="Password:").pack()
                pass_var = StringVar()
                Entry(win, textvariable=pass_var, width=30, show="*").pack()
                submitted = [None]
                def submit():
                    submitted[0] = (user_var.get(), pass_var.get())
                    win.destroy()
                Button(win, text="Join Domain", command=submit).pack(pady=10)
                root.wait_window(win)
                return submitted[0]
            creds = prompt_creds()
            if not creds:
                log("Domain join cancelled.", "warning")
                return
            admin_user, admin_pass = creds
            log("Joining domain...")
            ps_script = f'''
            $securePassword = ConvertTo-SecureString "{admin_pass}" -AsPlainText -Force
            $credential = New-Object System.Management.Automation.PSCredential("{admin_user}", $securePassword)
            Add-Computer -DomainName "{domain}" -Credential $credential -Restart:$false
            '''
            result = subprocess.run([
                'powershell', '-Command', ps_script
            ], capture_output=True, text=True)
            if result.returncode == 0:
                log(f"✅ Joined domain: {domain}. Reboot to apply.")
            else:
                raise RuntimeError("Domain join failed")
    except Exception as e:
        raise RuntimeError(f"Domain join failed: {e}") from e

# --- Start Restore ---
def start_restore():
    global DATA_ROOT, LOGS_DIR, REPORTS_DIR, log_path, log
    source = DATA_ROOT or DATA_DIR / source_var.get()
    try:
        if not source.is_dir():
            raise FileNotFoundError(source)
        selected = {key for key, var in item_vars.items() if var.get()}
        actions = restore_plan(source, Path.home(), selected)
        log(f"Plan from {source} (Files excludes Desktop, AppData and Library):")
        for description, _, _ in actions:
            log(description)
        if not actions:
            log("No matching data selected. Nothing changed.")
            return
        log(f"Also save {CONFIG_FILE}, a log under {SCRIPT_DIR / 'Logs'} and report under {SCRIPT_DIR / 'Reports'}.")
        if dry_run.get():
            log("Dry run only. Nothing changed.")
            return
        if not messagebox.askyesno("Confirm restore", f"Apply {len(actions)} actions from {source}?\n"
                                   "Review the log first. Replacements retain .prev-* backups. "
                                   "Earlier actions and system changes are not rolled back on failure.", default="no"):
            return
        dry_run.set(True)
        DATA_ROOT = source
        if not verify_all_files() or not verify_disk_image():
            raise ValueError("Integrity verification failed")
        _, LOGS_DIR, REPORTS_DIR = setup_directories(SCRIPT_DIR)
        log_path = setup_logging(LOGS_DIR, "restore")
        log = create_log_function(text_widget, root)
        save_restore_config()
        for description, action, args in actions:
            log(description)
            action(*args)
        report = generate_report(is_export=False)
        messagebox.showinfo("Success", f"Restore complete!\nReport: {report}\nRestart recommended.")
    except Exception as e:
        log(f"Restore failed: {e}", "error")
        messagebox.showerror("Error", f"Restore failed: {e}")
    finally:
        log = create_log_function(text_widget, root, persist=False)

# --- GUI ---
if __name__ == "__main__":
    root = Tk()
    root.title("Restore Tool [Import]")
    root.geometry("1000x700")
    root.resizable(True, True)

    # Configure grid
    root.grid_columnconfigure(0, weight=1)
    root.grid_columnconfigure(1, weight=2)
    root.grid_rowconfigure(0, weight=0)
    root.grid_rowconfigure(1, weight=1)

    # --- Title ---
    Label(root, text="Universal Restore Tool", font=("Helvetica", 16, "bold")).grid(row=0, column=0, columnspan=2, pady=10, sticky="ew")

    # --- Main Frame ---
    main_frame = Frame(root)
    main_frame.grid(row=1, column=0, columnspan=2, padx=20, pady=10, sticky="nsew")
    main_frame.grid_columnconfigure(0, weight=1)
    main_frame.grid_columnconfigure(1, weight=2)
    main_frame.grid_rowconfigure(0, weight=1)

    # --- Left Panel ---
    left_frame = LabelFrame(main_frame, text=" Configuration ", padx=10, pady=10)
    left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 5))

    # Auto-detect
    detected = detect_source()
    Label(left_frame, text=f"Auto-detected: {detected or 'None'}", fg="green" if detected else "red").grid(row=0, column=0, columnspan=3, sticky=W, pady=(0,10))

    # Source Selection
    Label(left_frame, text="Source System", font=("Helvetica", 10, "bold")).grid(row=1, column=0, columnspan=2, sticky=W, pady=(0,5))
    source_var = StringVar(value=detected or "Windows")
    Radiobutton(left_frame, text="Windows", variable=source_var, value="Windows").grid(row=2, column=0, sticky=W)
    Radiobutton(left_frame, text="macOS", variable=source_var, value="Mac").grid(row=3, column=0, sticky=W)

    source_var.trace_add("write", lambda *_: setattr(sys.modules[__name__], "DATA_ROOT", None))

    def select_custom():
        path = filedialog.askdirectory(title="Select Migration Data Folder")
        if path:
            p = Path(path)
            if "Windows" in str(p):
                source_var.set("Windows")
            elif "Mac" in str(p):
                source_var.set("Mac")
            global DATA_ROOT
            DATA_ROOT = p
            log(f"Custom source: {p}")

    Button(left_frame, text="Browse Folder", command=select_custom).grid(row=4, column=0, pady=5, sticky=W)
    Button(left_frame, text="Apply Selection", command=lambda: setattr(sys.modules[__name__], 'DATA_ROOT', DATA_DIR / source_var.get())).grid(row=5, column=0, columnspan=3, pady=10, sticky=W)

    # Items to Restore
    Label(left_frame, text="Items to Restore", font=("Helvetica", 10, "bold")).grid(row=6, column=0, columnspan=2, sticky=W, pady=(10,5))
    item_vars = {
        "Files": BooleanVar(value=True),
        "Desktop": BooleanVar(value=False),
        "AppData": BooleanVar(value=False),
        "Settings": BooleanVar(value=False),
        "Wallpaper": BooleanVar(value=False),
        "WiFi": BooleanVar(value=False),
        "Mail": BooleanVar(value=False),
        "Network": BooleanVar(value=False),
        "Chrome": BooleanVar(value=False),
        "AD": BooleanVar(value=False),
    }
    for i, (key, var) in enumerate(item_vars.items(), start=7):
        Checkbutton(left_frame, text=key.replace("Chrome", "Install Google Chrome").replace("AD", "Join Active Directory"), variable=var).grid(row=i, column=0, columnspan=2, sticky=W)

    dry_run = BooleanVar(value=True)
    Checkbutton(left_frame, text="Dry run (preview only)", variable=dry_run).grid(row=len(item_vars)+7, column=0, sticky=W)
    Button(left_frame, text="Preview / Restore", command=start_restore,
           bg="green", fg="white", font=("Helvetica", 11, "bold"), height=2).grid(row=len(item_vars)+8, column=0, columnspan=2, pady=(20,10), sticky=EW)

    # Exit Button
    Button(left_frame, text="Exit", command=root.quit, font=("Helvetica", 10)).grid(row=len(item_vars)+9, column=0, columnspan=2, pady=(0,0), sticky=EW)

    # --- Right Panel: Log Output ---
    right_frame = LabelFrame(main_frame, text=" Log Output ", padx=10, pady=10)
    right_frame.grid(row=0, column=1, sticky="nsew", padx=(5,0))
    right_frame.grid_rowconfigure(0, weight=1)
    right_frame.grid_columnconfigure(0, weight=1)

    scrollbar = Scrollbar(right_frame)
    scrollbar.grid(row=0, column=1, sticky=NS)

    text_widget = Text(right_frame, yscrollcommand=scrollbar.set, state="disabled", font=("Courier", 9))
    text_widget.grid(row=0, column=0, sticky="nsew")
    scrollbar.config(command=text_widget.yview)

    # Initialize the log function now that GUI is created
    log = create_log_function(text_widget, root, persist=False)

    # Expand
    left_frame.grid_rowconfigure(len(item_vars)+10, weight=1)
    left_frame.grid_columnconfigure(0, weight=1)

    root.mainloop()