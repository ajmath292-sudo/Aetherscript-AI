"""
AetherScript Clap Controller
============================
Independent background program. It does NOT import or modify AetherScript AI.

  double clap  -> starts AetherScript AI   (if the controller did not start one)
  double clap  -> closes AetherScript AI   (only the process this controller started)

Command line:
  (no arguments)        run silently in the background
  --calibrate           show live microphone levels + clap detection (for tuning)
  --install-startup     start automatically when you sign in to Windows (no admin needed)
  --uninstall-startup   remove the automatic start
"""

import argparse
import ctypes
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from logging.handlers import RotatingFileHandler

import numpy as np


# =====================================================
# SETTINGS  (tune these on the demo laptop with --calibrate)
# =====================================================

APP_EXE_NAME = "AetherScript_AI.exe"       # packaged application
APP_DEV_SCRIPT = "gesture.py"      # used only when testing from source (not packaged)
APP_WINDOW_TITLE = "AetherScript AI"       # the OpenCV window title of the app
APP_WINDOW_CLASS = "Main HighGUI class"    # OpenCV window class (so a folder named "AetherScript AI" is never mistaken for the app)

MIC_DEVICE = None              # None = Windows default microphone. Or a number / name part from --list-devices
SAMPLE_RATE = 16000
BLOCK_MS = 20                  # analysis block length

CLAP_THRESHOLD = 0.07          # minimum peak level of a clap (0.0 - 1.0). Lower = more sensitive
ONSET_RATIO = 4.0              # clap must be this many times louder than the background noise
CREST_MIN = 2.2                # peak / average level: claps are "spiky", steady sounds are not
DECAY_RATIO = 0.35             # after a clap the level must fall below this fraction ...
MAX_CLAP_BLOCKS = 6            # ... within this many blocks (6 x 20 ms = 120 ms), else it is speech/noise

MIN_CLAP_INTERVAL = 0.15       # seconds: ignore echoes / one loud sound counted twice
DOUBLE_CLAP_WINDOW = 0.80      # seconds: maximum time between clap 1 and clap 2
CONFIRM_QUIET = 0.40           # seconds of silence required after clap 2 (a 3rd clap = applause -> cancel)

COOLDOWN = 4.0                 # seconds ignored after a successful open / close
POST_LAUNCH_COOLDOWN = 6.0     # extra quiet time after opening (the app speaks loudly at start)
NOISE_ALPHA = 0.02             # how fast the background-noise estimate adapts

GRACEFUL_CLOSE_TIMEOUT = 8.0   # seconds to let the app quit by itself (q key) before force-closing it
ENABLE_BEEP = False            # True = short beep when a double clap is accepted

STARTUP_VALUE_NAME = "AetherScriptClapController"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MUTEX_NAME = "Local\\AetherScriptClapControllerMutex"


# =====================================================
# PATHS / LOGGING
# =====================================================

FROZEN = getattr(sys, "frozen", False)

if FROZEN:
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

log = logging.getLogger("clapctl")


def setup_logging(console=False):

    log.setLevel(logging.DEBUG if console else logging.INFO)
    fmt = logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S")

    folders = [BASE_DIR, os.path.join(os.environ.get("LOCALAPPDATA", BASE_DIR), "AetherScript")]

    for folder in folders:

        try:
            os.makedirs(folder, exist_ok=True)
            handler = RotatingFileHandler(
                os.path.join(folder, "controller.log"),
                maxBytes=500000, backupCount=2, encoding="utf-8"
            )
            handler.setFormatter(fmt)
            log.addHandler(handler)
            break
        except Exception:
            continue

    if console:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(fmt)
        log.addHandler(handler)


def attach_console():

    # The packaged controller has no console. For --calibrate, open one.
    if sys.stdout is None:
        ctypes.windll.kernel32.AllocConsole()
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        sys.stderr = sys.stdout


def message_box(text, title="AetherScript Clap Controller"):

    ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)


# =====================================================
# WINDOWS HELPERS (processes, windows, single instance)
# =====================================================

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
WM_CHAR = 0x0102


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def snapshot_processes():

    """{pid: (parent_pid, exe_name)} of every running process."""

    result = {}

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)

    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)

    try:

        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))

        while ok:

            result[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)

            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))

    finally:
        kernel32.CloseHandle(snap)

    return result


def process_tree(root_pid, procs=None):

    """root_pid + all of its descendants (children, grandchildren ...)."""

    procs = procs if procs is not None else snapshot_processes()

    tree = {root_pid}
    changed = True

    while changed:

        changed = False

        for pid, (parent, _) in procs.items():

            if parent in tree and pid not in tree:
                tree.add(pid)
                changed = True

    return tree


def find_app_windows():

    """[(hwnd, pid)] of every AetherScript AI camera window."""

    found = []

    def callback(hwnd, _lparam):

        length = user32.GetWindowTextLengthW(hwnd)

        if length > 0:

            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)

            if title.value == APP_WINDOW_TITLE:

                cls = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls, 256)

                if cls.value == APP_WINDOW_CLASS:

                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    found.append((hwnd, pid.value))

        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)

    return found


def acquire_single_instance():

    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)

    if ctypes.get_last_error() == 183:     # ERROR_ALREADY_EXISTS
        return None

    return handle


def force_kill_tree(pid):

    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        creationflags=CREATE_NO_WINDOW
    )


def beep():

    if not ENABLE_BEEP:
        return

    def _beep():
        try:
            import winsound
            winsound.Beep(1000, 120)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


# =====================================================
# CLAP DETECTION
# =====================================================

class ClapDetector:

    """Feed it 20 ms audio blocks. Calls on_double() on a clean double clap.

    A sound is a clap only if it is loud, much louder than the room, spiky,
    and dies away within ~120 ms (speech and music do not)."""

    def __init__(self, on_double):

        self.on_double = on_double

        self.noise = 0.01
        self.state = "idle"          # idle -> event -> idle   (or reject while a long sound plays)
        self.onset_time = 0.0
        self.onset_rms = 0.0
        self.loud_blocks = 0

        self.first_clap = None
        self.last_clap = -10.0
        self.pending_until = None    # second clap seen; waiting for silence before firing
        self.ignore_until = 0.0

    def ignore_for(self, seconds):

        self.ignore_until = max(self.ignore_until, time.monotonic() + seconds)

    def _reset_attempt(self):

        self.first_clap = None
        self.pending_until = None

    def _clap(self, clap_time):

        if clap_time - self.last_clap < MIN_CLAP_INTERVAL:
            log.debug("clap ignored (too close to the previous one: echo)")
            return

        self.last_clap = clap_time

        if self.pending_until is not None:

            log.info("third clap detected -> cancelled (applause, not a double clap)")
            self._reset_attempt()
            self.ignore_for(1.5)
            return

        if self.first_clap is None or clap_time - self.first_clap > DOUBLE_CLAP_WINDOW:

            self.first_clap = clap_time
            log.info("clap 1")
            return

        log.info("clap 2 (%.2f s after clap 1)", clap_time - self.first_clap)

        self.pending_until = time.monotonic() + CONFIRM_QUIET

    def process(self, block, now):

        if self.pending_until is not None and now >= self.pending_until:

            self._reset_attempt()
            self.ignore_for(COOLDOWN)

            log.info("DOUBLE CLAP accepted")
            beep()

            try:
                self.on_double()
            except Exception as e:
                log.error("double-clap action failed: %r", e)

            return

        peak = float(np.max(np.abs(block))) if len(block) else 0.0
        rms = float(np.sqrt(np.mean(np.square(block)))) if len(block) else 0.0

        if self.state == "idle":

            if rms < self.noise * 3:
                self.noise = max(0.002, (1 - NOISE_ALPHA) * self.noise + NOISE_ALPHA * rms)

            if now < self.ignore_until:
                return

            crest = peak / max(rms, 1e-6)

            if (peak >= CLAP_THRESHOLD
                    and rms >= self.noise * ONSET_RATIO
                    and crest >= CREST_MIN):

                self.state = "event"
                self.onset_time = now
                self.onset_rms = rms
                self.loud_blocks = 1

        elif self.state == "event":

            if rms < self.onset_rms * DECAY_RATIO:

                self.state = "idle"
                self._clap(self.onset_time)

            else:

                self.loud_blocks += 1

                if self.loud_blocks > MAX_CLAP_BLOCKS:

                    log.debug("sound rejected (too long for a clap: speech / music / noise)")
                    self.state = "reject"

        elif self.state == "reject":

            if rms < max(self.noise * 2.5, 0.01):
                self.state = "idle"


class AudioMonitor:

    """Reads the microphone. Re-opens it automatically if it stops or is unplugged."""

    def __init__(self, detector, meter=None):

        self.detector = detector
        self.meter = meter

    def run(self):

        import sounddevice as sd

        blocksize = int(SAMPLE_RATE * BLOCK_MS / 1000)

        while True:

            try:

                audio_queue = queue.Queue(maxsize=300)

                def callback(indata, frames, time_info, status):

                    try:
                        audio_queue.put_nowait((time.monotonic(), indata[:, 0].copy()))
                    except queue.Full:
                        pass

                with sd.InputStream(
                    device=MIC_DEVICE,
                    samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                    blocksize=blocksize, callback=callback
                ):

                    log.info("microphone listening")

                    last_block = time.monotonic()

                    while True:

                        try:
                            now, block = audio_queue.get(timeout=1.0)
                        except queue.Empty:

                            if time.monotonic() - last_block > 5:
                                raise RuntimeError("no audio received for 5 seconds")

                            continue

                        last_block = now

                        if self.meter:
                            self.meter(block, now, self.detector)

                        self.detector.process(block, now)

            except Exception as e:

                log.error("microphone problem: %r - retrying in 3 s", e)

                time.sleep(3)


# =====================================================
# APPLICATION CONTROL
# =====================================================

def find_app_command():

    """Returns ([command...], working_directory) or None."""

    parent = os.path.dirname(BASE_DIR)

    folders = [
        os.path.join(BASE_DIR, "App"),
        os.path.join(parent, "App"),
        os.path.join(BASE_DIR, "AetherScript_AI"),
        os.path.join(parent, "AetherScript_AI"),
        BASE_DIR,
    ]

    for folder in folders:

        exe = os.path.join(folder, APP_EXE_NAME)

        if os.path.isfile(exe):
            return [exe], folder

    if not FROZEN:

        script = os.path.join(BASE_DIR, APP_DEV_SCRIPT)

        if os.path.isfile(script):

            python = sys.executable

            if python.lower().endswith("pythonw.exe"):
                python = python[:-len("pythonw.exe")] + "python.exe"

            return [python, script], BASE_DIR

    return None


class AppController:

    def __init__(self, detector):

        self.detector = detector
        self.proc = None
        self.busy = False
        self.lock = threading.Lock()

    def on_double_clap(self):

        threading.Thread(target=self._toggle, daemon=True).start()

    def _toggle(self):

        with self.lock:

            if self.busy:
                return

            self.busy = True

        try:

            running = self.proc is not None and self.proc.poll() is None

            if self.proc is not None and not running:

                log.info("AetherScript AI is no longer running (exit code %s)", self.proc.returncode)
                self.proc = None

            if running:
                self._close()
            else:
                self._launch()

        except Exception as e:

            log.error("toggle failed: %r", e)

        finally:

            self.busy = False

    def _launch(self):

        windows = find_app_windows()

        if windows:
            log.info("AetherScript AI is already open (started by someone else) - not starting a second copy")
            return

        found = find_app_command()

        if found is None:
            log.error("cannot find %s - expected next to the controller in an 'App' folder", APP_EXE_NAME)
            return

        command, folder = found

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"      # safe printing of Tamil / Hindi / Japanese in the app log

        log_path = os.path.join(folder, "AetherScript_app.log")

        try:
            app_log = open(log_path, "wb")
        except Exception:
            app_log = subprocess.DEVNULL

        log.info("starting AetherScript AI: %s  (working folder: %s)", command, folder)

        self.proc = subprocess.Popen(
            command,
            cwd=folder,                      # the app reads contacts.txt / whatsapp profile from the working folder
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=app_log,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW
        )

        if app_log is not subprocess.DEVNULL:
            app_log.close()

        log.info("AetherScript AI started, PID %d", self.proc.pid)

        self.detector.ignore_for(POST_LAUNCH_COOLDOWN)

    def _close(self):

        proc = self.proc
        pid = proc.pid

        log.info("closing AetherScript AI (PID %d)", pid)

        procs_before = snapshot_processes()
        tree_before = {p: procs_before[p][1] for p in process_tree(pid, procs_before) if p in procs_before}

        deadline = time.monotonic() + GRACEFUL_CLOSE_TIMEOUT
        next_key = 0.0

        while proc.poll() is None and time.monotonic() < deadline:

            if time.monotonic() >= next_key:

                # the app's own quit path: its main loop ends when it receives the 'q' key
                for hwnd, window_pid in find_app_windows():

                    if window_pid in tree_before:
                        user32.PostMessageW(hwnd, WM_CHAR, ord("q"), 0)

                next_key = time.monotonic() + 1.5

            time.sleep(0.2)

        if proc.poll() is None:

            log.warning("app did not quit by itself - force closing ONLY PID %d and its children", pid)

            force_kill_tree(pid)

            try:
                proc.wait(timeout=5)
            except Exception:
                pass

        else:

            log.info("app closed normally")

            # clean up anything the app left behind (e.g. chromedriver / its own Chrome)
            time.sleep(2)

            now_procs = snapshot_processes()

            for old_pid, old_name in tree_before.items():

                if old_pid != pid and old_pid in now_procs and now_procs[old_pid][1] == old_name:

                    log.info("cleaning leftover process %s (PID %d)", old_name, old_pid)
                    force_kill_tree(old_pid)

        self.proc = None

        self.detector.ignore_for(COOLDOWN)

        log.info("AetherScript AI closed")


# =====================================================
# WINDOWS STARTUP (current user only, no admin rights)
# =====================================================

def startup_command_list():

    if FROZEN:
        return [os.path.abspath(sys.executable)]

    python = sys.executable

    if python.lower().endswith("python.exe"):
        python = python[:-len("python.exe")] + "pythonw.exe"

    return [python, os.path.abspath(__file__)]


def install_startup():

    import winreg

    parts = startup_command_list()
    command = " ".join('"%s"' % p for p in parts)

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, STARTUP_VALUE_NAME, 0, winreg.REG_SZ, command)

    # start it right now too (a second copy exits by itself)
    subprocess.Popen(
        parts, cwd=BASE_DIR, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    )

    message_box(
        "Installed.\n\nThe Clap Controller is now running in the background and "
        "will start automatically every time you sign in to Windows.\n\n"
        "Double clap to open or close AetherScript AI."
    )


def uninstall_startup():

    import winreg

    try:

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, STARTUP_VALUE_NAME)

        text = ("Removed from Windows startup.\n\nA controller that is running right now "
                "keeps running until you sign out or end 'AetherScript_Clap_Controller.exe' "
                "in Task Manager.")

    except FileNotFoundError:

        text = "It was not installed in Windows startup."

    message_box(text)


# =====================================================
# CALIBRATION
# =====================================================

def run_calibration():

    attach_console()
    setup_logging(console=True)

    print()
    print("=== CALIBRATION ===  (Ctrl+C to stop)")
    print("Clap twice, talk, play sound from the app, tap the table ...")
    print("Lines show: peak level / average level / background noise")
    print("A real double clap prints  'DOUBLE CLAP accepted'.  No application is opened in this mode.")
    print()

    state = {"last_print": 0.0}

    def meter(block, now, detector):

        peak = float(np.max(np.abs(block)))

        if peak > 0.02 and now - state["last_print"] > 0.04:

            state["last_print"] = now

            rms = float(np.sqrt(np.mean(np.square(block))))

            crest = peak / max(rms, 1e-6)

            checks = "loud:%s  louder-than-room:%s  spiky:%s" % (
                "OK" if peak >= CLAP_THRESHOLD else "NO (need %.2f)" % CLAP_THRESHOLD,
                "OK" if rms >= detector.noise * ONSET_RATIO else "NO",
                "OK" if crest >= CREST_MIN else "NO (%.1f)" % crest,
            )

            print("peak %.2f  avg %.3f  noise %.4f  | %s" % (
                peak, rms, detector.noise, checks))

    detector = ClapDetector(lambda: print(">>> DOUBLE CLAP accepted (calibration mode: no action) <<<"))

    try:
        AudioMonitor(detector, meter).run()
    except KeyboardInterrupt:
        print("stopped")


# =====================================================
# MAIN
# =====================================================

def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--calibrate", action="store_true")
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--install-startup", action="store_true")
    parser.add_argument("--uninstall-startup", action="store_true")
    args = parser.parse_args()

    if args.install_startup:
        install_startup()
        return

    if args.uninstall_startup:
        uninstall_startup()
        return

    if args.list_devices:
        import sounddevice as sd
        attach_console()
        print(sd.query_devices())
        print()
        print("Default input device:", sd.default.device[0])
        print("Set MIC_DEVICE at the top of the file to the number (or a part of the name) of your microphone.")
        input("Press Enter to close...")
        return

    if args.calibrate:
        run_calibration()
        return

    mutex = acquire_single_instance()

    if mutex is None:
        return          # another controller is already running

    setup_logging()

    log.info("=== Clap Controller started (folder: %s) ===", BASE_DIR)

    holder = {}

    detector = ClapDetector(lambda: holder["controller"].on_double_clap())
    holder["controller"] = AppController(detector)

    try:
        AudioMonitor(detector).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()