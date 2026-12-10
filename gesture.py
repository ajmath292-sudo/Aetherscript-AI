#import aether_db
#aether_db.init_db()
import cv2
import mediapipe as mp
import time
import pyttsx3
import threading
import queue
import ctypes
import os
import re
import sys
import subprocess
import tempfile
import traceback
import urllib.parse

from deep_translator import MyMemoryTranslator
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import WebDriverException, TimeoutException


# =====================================================
# SETTINGS  (easy to change)
# =====================================================

WINDOW_NAME = "AetherScript AI"

HOLD_TIME = 0.6              # letters
START_SYSTEM_VOLUME = 1.0    # 1.0 = 100% Windows volume at start
SPEECH_RATE = 160
SPEECH_VOLUME = 1.0          # pyttsx3 max is 1.0
CLEAR_TEXT_AFTER_SEND = True # clear typed text after WhatsApp send success

# ---- blind-user workflow settings ----
AUTO_START_WHATSAPP = True          # open WhatsApp + read unread chats at start
WHATSAPP_LOGIN_TIMEOUT = 180        # seconds to wait for WhatsApp Web to load / log in
MAX_SEND_ATTEMPTS = 3               # automatic retries when sending fails
IDLE_REMINDER_SECONDS = 30          # repeat "what to do next" after this much silence

# ---- TTS settings ----
TTS_BACKEND_ORDER = ["sapi", "powershell", "pyttsx3", "edge"]  # tried in this order
TTS_ONLINE_FALLBACK = True     # use online voices (pip install edge-tts) when a language has no installed voice
TTS_AUDIO_OUTPUT_HINT = ""     # e.g. "Speakers" to force a Windows output device (see terminal list)
TTS_VOICE_HINT = ""            # e.g. "Zira" to force a voice
TTS_VERBOSE = False            # True = print timing for every sentence

# ---- WhatsApp unread detection settings ----
UNREAD_DETECT_ATTEMPTS = 3     # detection tries before giving up
UNREAD_RETRY_WAIT = 4          # seconds between tries
CHAT_LIST_TIMEOUT = 45         # seconds to wait for the chat list to fill in
DEBUG_WHATSAPP = True          # save real WhatsApp HTML to a file when detection fails
SCROLL_WAIT = 1.5              # seconds to wait after scrolling up for older messages to load
SCROLL_STALL_LIMIT = 4         # stop scrolling after this many rounds with nothing new (top of chat)

# Hold time (seconds) for command gestures
COMMAND_HOLD = {
    "CMD_GUIDE_START": 1.5,
    "CMD_GUIDE_STOP": 0.8,
    "CMD_TOGGLE_MODE": 1.2,
    "CMD_DONE": 1.2,
    "CMD_BACK": 1.0,
    "CMD_SPACE": 0.8,
    "CMD_NEWLINE": 1.2,
    "CMD_CANCEL": 1.2,
}
DEFAULT_COMMAND_HOLD = 1.0

# These fire once per hold (need to release the gesture to fire again)
NO_REPEAT = {
    "CMD_GUIDE_START",
    "CMD_GUIDE_STOP",
    "CMD_TOGGLE_MODE",
    "CMD_READ_ALL",
    # CMD_BACK is intentionally repeatable: keep holding to delete more
    "CMD_DONE",
    "CMD_SPACE",
    "CMD_NEWLINE",
    "CMD_CANCEL",
}


# =====================================================
# CAMERA
# =====================================================

cap = cv2.VideoCapture(0)
if not cap.isOpened():
    print("CAMERA NOT OPENED")
    raise SystemExit

cap.set(3, 1280)
cap.set(4, 720)


# =====================================================
# MEDIAPIPE
# =====================================================

mp_hands = mp.solutions.hands
mp_draw = mp.solutions.drawing_utils

hands = mp_hands.Hands(
    max_num_hands=2,
    min_detection_confidence=0.7,
    min_tracking_confidence=0.7
)


# =====================================================
# VARIABLES
# =====================================================

text = ""
selected_language = "en-US"   # target language for outgoing messages
current_word = ""

current_gesture = ""
last_added_gesture = ""
gesture_start_time = 0

command_mode = False

guide_is_playing = False
guide_stop_event = threading.Event()

word_position = -1
paragraph_position = -1

status_message = ""
request_front = False

startup_busy = False          # True while WhatsApp opens / unread chats are read
language_mode = False         # True while the user picks the TARGET language by gesture
translating_busy = False      # True while the message is being translated
outgoing_message = ""         # the (translated) message that will be sent
last_activity_time = time.time()
speaking_now = False


# =====================================================
# WHATSAPP
# =====================================================

CHROME_PROFILE_PATH = os.path.join(os.getcwd(), "whatsapp_chrome_profile")
CONTACTS_FILE = os.path.join(os.getcwd(), "contacts.txt")

whatsapp_mode = False
recipient_name = ""
recipient_confirmed = False
waiting_for_recipient_confirmation = False
whatsapp_driver = None
whatsapp_busy = False


# =====================================================
# MULTILINGUAL SUPPORT
# =====================================================

LANGUAGES = {
    "en-US": {
        "label": "American English", "short": "en", "mymemory": "en-US",
        "exact_lcid": 0x0409, "primary": 0x09,
        "hints": ["united states", "english (us)", "david", "zira", "mark"],
        "edge": "en-US-AriaNeural",
    },
    "ta-IN": {
        "label": "Tamil", "short": "ta", "mymemory": "ta-IN",
        "exact_lcid": 0x0449, "primary": 0x49,
        "hints": ["tamil", "valluvar"],
        "edge": "ta-IN-PallaviNeural",
    },
    "hi-IN": {
        "label": "Hindi", "short": "hi", "mymemory": "hi-IN",
        "exact_lcid": 0x0439, "primary": 0x39,
        "hints": ["hindi", "hemant", "kalpana"],
        "edge": "hi-IN-SwaraNeural",
    },
    "ja-JP": {
        "label": "Japanese", "short": "ja", "mymemory": "ja-JP",
        "exact_lcid": 0x0411, "primary": 0x11,
        "hints": ["japanese", "haruka", "ayumi", "ichiro", "sayaka"],
        "edge": "ja-JP-NanamiNeural",
    },
}

LANGUAGE_ORDER = ["en-US", "ta-IN", "hi-IN", "ja-JP"]

# Gesture choice while selecting the TARGET language:
# one finger (A) = American English ... four fingers (D) = Japanese
LANGUAGE_GESTURE_CHOICES = {"A": "en-US", "B": "ta-IN", "C": "hi-IN", "D": "ja-JP"}


# =====================================================
# LANGUAGE DETECTION (by Unicode script)
# =====================================================

def _script_of(ch):

    code = ord(ch)

    if 0x0B80 <= code <= 0x0BFF:
        return "ta-IN"

    if 0x0900 <= code <= 0x097F:
        return "hi-IN"

    if (0x3040 <= code <= 0x30FF or 0x31F0 <= code <= 0x31FF
            or 0xFF66 <= code <= 0xFF9F          # half-width katakana
            or 0x4E00 <= code <= 0x9FFF          # kanji
            or 0x3400 <= code <= 0x4DBF):
        return "ja-JP"

    if ch.isalpha():
        return "en-US"

    return None   # spaces, digits, punctuation, emoji: take the neighbour's language


def detect_language(text_value):

    """Main language of a text: 'en-US', 'ta-IN', 'hi-IN' or 'ja-JP'."""

    counts = {}

    for ch in text_value:

        lang = _script_of(ch)

        if lang:
            counts[lang] = counts.get(lang, 0) + 1

    if not counts:
        return "en-US"

    return max(counts, key=counts.get)


def split_by_language(text_value):

    """Splits mixed-script text into [(language, piece), ...] so every
    piece is read with its own voice ("Hello வணக்கம்" -> English + Tamil)."""

    segments = []
    current = None
    buffer = ""

    for ch in text_value:

        lang = _script_of(ch)

        if lang is None:
            buffer += ch
            continue

        if current is None:
            current = lang

        elif lang != current:
            segments.append((current, buffer))
            buffer = ""
            current = lang

        buffer += ch

    if buffer.strip():
        segments.append((current or "en-US", buffer))

    return [(lang, piece.strip()) for lang, piece in segments if piece.strip()]


def clean_for_speech(text_value):

    # emoji / zero-width characters are not speakable; line breaks become short pauses
    text_value = re.sub(r"[\U00010000-\U0010FFFF\u200d\ufe0f\u200b]", " ", text_value)
    text_value = re.sub(r"[ \t]*\n+[ \t]*", ". ", text_value)
    text_value = re.sub(r"([.!?\u0964\u3002\uff01\uff1f])\s*\.", r"\1", text_value)
    text_value = re.sub(r"\s+", " ", text_value)

    return text_value.strip()


# =====================================================
# VOICE  (single worker thread + queue, can be stopped)
#   - Windows SAPI is used directly (win32com); every installed voice is
#     listed and the best one is chosen for each language
#   - "silent success" detection + automatic fallback between engines
#   - online fallback (edge-tts) for a language that has no installed voice
#   - cancellation is polled every 50 ms, so stop_all_speech() works
#   - every failure is printed (nothing is swallowed silently)
# =====================================================

speech_queue = queue.Queue()
speech_generation = 0

tts_stats = {"ok": 0}

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _sapi_rate():

    # pyttsx3 style rate (words per minute, normal ~200) -> SAPI rate (-10..10, 0 = normal)
    return int(max(-10, min(10, round((SPEECH_RATE - 200) / 20.0))))


def _sapi_volume():

    return int(max(0.0, min(1.0, SPEECH_VOLUME)) * 100)


class _SapiBackend:

    """Windows SAPI used directly. Must be created INSIDE the speech thread."""

    key = "sapi"
    name = "SAPI (win32com)"

    def __init__(self):

        if os.name != "nt":
            raise RuntimeError("SAPI needs Windows")

        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()   # COM must be started in THIS thread

        self.voice = win32com.client.Dispatch("SAPI.SpVoice")

        # ---- audio output device ----
        outputs = self.voice.GetAudioOutputs()
        names = [outputs.Item(i).GetDescription() for i in range(outputs.Count)]

        print("TTS audio outputs found:", names)

        if TTS_AUDIO_OUTPUT_HINT:

            for i, device_name in enumerate(names):

                if TTS_AUDIO_OUTPUT_HINT.lower() in device_name.lower():
                    self.voice.AudioOutput = outputs.Item(i)
                    break

            else:
                print("TTS WARNING: no audio output contains '" + TTS_AUDIO_OUTPUT_HINT + "'")

        print("TTS audio output in use:", self.voice.AudioOutput.GetDescription())

        # ---- installed voices ----
        self.voices = self.voice.GetVoices()
        self.info = []

        for i in range(self.voices.Count):

            voice_item = self.voices.Item(i)
            description = voice_item.GetDescription()

            try:
                language_attribute = voice_item.GetAttribute("Language") or ""
            except Exception:
                language_attribute = ""

            ids = set()

            for token in re.split(r"[;,\s]+", language_attribute):

                try:
                    ids.add(int(token, 16))
                except ValueError:
                    pass

            self.info.append((i, description, ids))

        print("Available voices:")

        for i, description, ids in self.info:

            print("   [%d] %s   (language ids: %s)" % (
                i, description, ", ".join(hex(x) for x in sorted(ids)) or "unknown"
            ))

        # ---- best voice for every language ----
        self.voice_for = {}

        for code in LANGUAGE_ORDER:

            index, note = self._pick(code)

            self.voice_for[code] = index

            chosen = next((d for i, d, _ in self.info if i == index), "NONE")

            print("Selected voice for %s: %s%s" % (LANGUAGES[code]["label"], chosen, note))

            if index is None and code != "en-US":
                print(
                    "   -> no installed %s voice. Install one in Windows Settings > "
                    "Time & language > Speech, or the online fallback is used." % LANGUAGES[code]["label"]
                )

        self.current = None

        self.voice.Rate = _sapi_rate()
        self.voice.Volume = _sapi_volume()

        print("TTS rate:", SPEECH_RATE, "(SAPI " + str(self.voice.Rate) + ") | volume:", self.voice.Volume)

    def _pick(self, code):

        cfg = LANGUAGES[code]

        if code == "en-US" and TTS_VOICE_HINT:

            hinted = [i for i, d, _ in self.info if TTS_VOICE_HINT.lower() in d.lower()]

            if hinted:
                return hinted[0], "  (chosen by TTS_VOICE_HINT)"

        exact = [i for i, d, ids in self.info if cfg["exact_lcid"] in ids]

        if exact:
            return exact[0], ""

        primary = [
            i for i, d, ids in self.info
            if any((x & 0x3FF) == cfg["primary"] for x in ids)
        ]

        if primary:

            if code == "en-US":
                return primary[0], "  (FALLBACK: no English-US voice installed, using best English voice)"

            return primary[0], ""

        named = [i for i, d, ids in self.info if any(h in d.lower() for h in cfg["hints"])]

        if named:
            return named[0], "  (matched by name)"

        if code == "en-US" and self.info:
            return self.info[0][0], "  (FALLBACK: no English voice found, using first voice)"

        return None, ""

    def can_speak(self, lang):

        return self.voice_for.get(lang) is not None

    def speak(self, message, gen, lang):

        index = self.voice_for[lang]

        if self.current != index:

            self.voice.Voice = self.voices.Item(index)
            self.current = index

        # 1 = asynchronous, 16 = plain text (do not parse XML)
        self.voice.Speak(message, 1 | 16)

        while True:

            if self.voice.WaitUntilDone(50):
                return "done"

            if gen != speech_generation:

                self.voice.Speak("", 1 | 2)   # purge whatever is playing
                return "cancelled"


class _PowerShellBackend:

    """Windows System.Speech through a PowerShell process (independent of pywin32/pyttsx3)."""

    key = "powershell"
    name = "PowerShell System.Speech"

    def __init__(self):

        if os.name != "nt":
            raise RuntimeError("PowerShell speech needs Windows")

        probe = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Add-Type -AssemblyName System.Speech; "
             "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
             "$s.GetInstalledVoices() | ForEach-Object { "
             "$_.VoiceInfo.Culture.Name + '|' + $_.VoiceInfo.Name }"],
            capture_output=True,
            timeout=40,
            creationflags=_NO_WINDOW
        )

        if probe.returncode != 0:
            raise RuntimeError(probe.stderr.decode(errors="ignore")[:200])

        voices = []

        for line in probe.stdout.decode(errors="ignore").splitlines():

            if "|" in line:
                culture, voice_name = line.strip().split("|", 1)
                voices.append((culture, voice_name))

        self.voice_for = {}

        for code in LANGUAGE_ORDER:

            exact = [n for c, n in voices if c.lower() == code.lower()]
            same_language = [n for c, n in voices if c.split("-")[0].lower() == LANGUAGES[code]["short"]]

            pick = (exact or same_language or [None])[0]

            self.voice_for[code] = pick

    def can_speak(self, lang):

        return self.voice_for.get(lang) is not None

    def speak(self, message, gen, lang):

        fd, path = tempfile.mkstemp(suffix=".txt")
        os.close(fd)

        with open(path, "w", encoding="utf-8") as file:
            file.write(message)

        voice_name = (self.voice_for.get(lang) or "").replace("'", "''")

        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            + ("$s.SelectVoice('" + voice_name + "'); " if voice_name else "") +
            "$s.Rate = " + str(_sapi_rate()) + "; "
            "$s.Volume = " + str(_sapi_volume()) + "; "
            "$s.Speak([System.IO.File]::ReadAllText('" + path.replace("'", "''") +
            "', [System.Text.Encoding]::UTF8))"
        )

        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=_NO_WINDOW
        )

        try:

            while proc.poll() is None:

                if gen != speech_generation:
                    proc.kill()
                    proc.wait()
                    return "cancelled"

                time.sleep(0.05)

            if proc.returncode != 0:

                error = proc.stderr.read().decode(errors="ignore")[:200]

                raise RuntimeError("powershell exit " + str(proc.returncode) + ": " + error)

            return "done"

        finally:

            try:
                os.remove(path)
            except Exception:
                pass


class _Pyttsx3Backend:

    """Your original pyttsx3 path, kept as a fallback.
    A fresh engine is created for every sentence (a reused pyttsx3 engine is a
    known cause of 'only the first sentence is heard / later ones are silent')."""

    key = "pyttsx3"
    name = "pyttsx3 (sapi5)"

    def __init__(self):

        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass

        engine = pyttsx3.init("sapi5") if os.name == "nt" else pyttsx3.init()

        voices = engine.getProperty("voices")

        self.voice_for = {}

        for code in LANGUAGE_ORDER:

            hints = LANGUAGES[code]["hints"]

            matches = [v.id for v in voices if any(h in v.name.lower() for h in hints)]

            if code == "en-US":

                us = [v.id for v in voices
                      if "united states" in v.name.lower() or "(us)" in v.name.lower()]

                english = [v.id for v in voices if "english" in v.name.lower()]

                matches = us or matches or english or [v.id for v in voices[:1]]

            self.voice_for[code] = matches[0] if matches else None

        del engine

    def can_speak(self, lang):

        return self.voice_for.get(lang) is not None

    def speak(self, message, gen, lang):

        engine = pyttsx3.init("sapi5") if os.name == "nt" else pyttsx3.init()

        engine.setProperty("rate", SPEECH_RATE)
        engine.setProperty("volume", SPEECH_VOLUME)

        if self.voice_for.get(lang):
            engine.setProperty("voice", self.voice_for[lang])

        def on_word(name, location, length):
            # Called for every word. If speech was cancelled, stop the engine.
            if gen != speech_generation:
                try:
                    engine.stop()
                except Exception:
                    pass

        engine.connect("started-word", on_word)

        engine.say(message)
        engine.runAndWait()

        try:
            engine.stop()
        except Exception:
            pass

        del engine

        return "cancelled" if gen != speech_generation else "done"


def _mci(command):

    buffer = ctypes.create_unicode_buffer(256)

    error = ctypes.windll.winmm.mciSendStringW(command, buffer, 255, 0)

    return error, buffer.value


def _mci_play(path, gen):

    # Plays an mp3 through Windows' own MCI player, with cancellation
    alias = "aether_tts"

    _mci("close " + alias)

    error, _ = _mci('open "%s" type mpegvideo alias %s' % (path, alias))

    if error:
        raise RuntimeError("MCI open failed (error %d)" % error)

    try:

        error, _ = _mci("play " + alias)

        if error:
            raise RuntimeError("MCI play failed (error %d)" % error)

        time.sleep(0.2)

        while True:

            if gen != speech_generation:
                _mci("stop " + alias)
                return "cancelled"

            error, mode = _mci("status " + alias + " mode")

            if error or mode != "playing":
                return "done"

            time.sleep(0.05)

    finally:

        _mci("close " + alias)


class _EdgeBackend:

    """ONLINE fallback for a language with no installed Windows voice
    (needs internet and:  pip install -U edge-tts)."""

    key = "edge"
    name = "Edge online voices (edge-tts)"

    def __init__(self):

        if not TTS_ONLINE_FALLBACK:
            raise RuntimeError("online fallback is switched off (TTS_ONLINE_FALLBACK = False)")

        if os.name != "nt":
            raise RuntimeError("online fallback playback needs Windows")

        import edge_tts   # ImportError if not installed

        self.edge_tts = edge_tts

    def can_speak(self, lang):

        return lang in LANGUAGES

    def speak(self, message, gen, lang):

        import asyncio

        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)

        percent = int(round((SPEECH_RATE - 200) / 200.0 * 100))

        communicate = self.edge_tts.Communicate(
            message,
            LANGUAGES[lang]["edge"],
            rate="%+d%%" % percent
        )

        async def make_audio():
            await asyncio.wait_for(communicate.save(path), timeout=25)

        try:

            asyncio.run(make_audio())

            if gen != speech_generation:
                return "cancelled"

            return _mci_play(path, gen)

        finally:

            try:
                os.remove(path)
            except Exception:
                pass


_TTS_CLASSES = {
    "sapi": _SapiBackend,
    "powershell": _PowerShellBackend,
    "pyttsx3": _Pyttsx3Backend,
    "edge": _EdgeBackend,
}


def speech_worker():

    global last_activity_time
    global speaking_now

    instances = {}
    disabled = set()
    failures = {}
    too_fast_count = {}

    def get_backend(key):

        if key in disabled or key not in _TTS_CLASSES:
            return None

        if key not in instances:

            try:

                instances[key] = _TTS_CLASSES[key]()

                print("TTS engine initialized successfully:", instances[key].name)

            except Exception as e:

                print("TTS backend '" + key + "' not available:", repr(e))

                disabled.add(key)

                return None

        return instances[key]

    def try_speak(message, lang, gen):

        """Returns 'spoken', 'cancelled' or 'failed'."""

        for key in TTS_BACKEND_ORDER:

            backend = get_backend(key)

            if backend is None or not backend.can_speak(lang):
                continue

            started = time.time()

            try:

                result = backend.speak(message, gen, lang)

            except Exception as e:

                print("TTS ERROR in %s (%s): %r" % (backend.name, lang, e))

                failures[key] = failures.get(key, 0) + 1

                if failures[key] >= 3:
                    print("TTS: switching off", backend.name)
                    disabled.add(key)

                continue

            failures[key] = 0

            if result == "cancelled":

                if TTS_VERBOSE:
                    print("TTS speech cancelled")

                return "cancelled"

            elapsed = time.time() - started

            # "Silent success" check: a real sentence takes time to play.
            too_fast = (
                len(message) >= 6
                and elapsed < max(0.15, 0.012 * len(message))
            )

            if too_fast:

                too_fast_count[key] = too_fast_count.get(key, 0) + 1

                print(
                    "TTS WARNING: finished in %.2fs - suspiciously fast, "
                    "audio may not be playing (%s)" % (elapsed, backend.name)
                )

                if too_fast_count[key] >= 2:

                    print("TTS: switching to the next speech engine")

                    disabled.add(key)

                    continue   # speak this message again with the next engine

            else:

                too_fast_count[key] = 0

            tts_stats["ok"] += 1

            if TTS_VERBOSE or tts_stats["ok"] <= 3:
                print("TTS spoke (%s) via %s in %.1fs" % (lang, backend.name, elapsed))

            return "spoken"

        return "failed"

    while True:

        message, gen, done, lang = speech_queue.get()

        try:

            if gen != speech_generation:
                continue

            speaking_now = True

            if lang not in LANGUAGES:
                lang = "en-US"

            result = try_speak(message, lang, gen)

            if result == "failed":

                print("TTS ERROR: could not speak (%s): %s" % (lang, message[:60]))

                if lang != "en-US":

                    label = LANGUAGES[lang]["label"]

                    if gen == speech_generation:

                        try_speak(
                            "A %s message could not be read aloud because no %s voice is available."
                            % (label, label),
                            "en-US",
                            gen
                        )

                else:

                    # everything failed for English: allow all engines to be retried next time
                    disabled.clear()
                    too_fast_count.clear()

        except Exception as e:

            print("TTS WORKER ERROR:", repr(e))

        finally:

            speaking_now = False
            last_activity_time = time.time()
            done.set()


threading.Thread(target=speech_worker, daemon=True).start()


def speak(message, wait=False, lang="en-US"):

    global last_activity_time

    if not message:
        return

    message = str(message).strip()

    if not message:
        return

    print("VOICE:", message)

    last_activity_time = time.time()

    done = threading.Event()

    speech_queue.put((message, speech_generation, done, lang))

    if wait:
        done.wait()


def speak_multilingual(text_value, wait=False):

    """Reads any text in the right voice(s): English / Tamil / Hindi / Japanese.
    Mixed-script text is split and every piece gets its own voice."""

    pieces = split_by_language(clean_for_speech(str(text_value)))

    for index, (lang, piece) in enumerate(pieces):

        print("LANGUAGE DETECTED:", lang)

        speak(piece, wait=(wait and index == len(pieces) - 1), lang=lang)


def stop_all_speech():

    global speech_generation

    speech_generation += 1

    while True:
        try:
            item = speech_queue.get_nowait()
            item[2].set()
        except queue.Empty:
            break


def run_tts_selftest():

    """python aetherscript_ai.py --tts-test"""

    print()
    print("=== TTS SELF-TEST (you should HEAR every sentence) ===")

    for sentence in (
        "Test one. If you can hear this, speech output works.",
        "Test two. Several sentences are queued and spoken in order.",
    ):

        started = time.time()

        speak(sentence, wait=True)

        print("   finished after %.1f seconds" % (time.time() - started))

    print("--- language test: English, Tamil, Hindi, Japanese ---")

    for sample in (
        "Hey, are you coming today?",
        "நீ இன்று வருகிறாயா?",
        "क्या तुम आज आ रहे हो?",
        "今日は来ますか？",
        "Mixed message: Hello வணக்கம் नमस्ते こんにちは",
    ):

        print("   reading:", sample)

        speak_multilingual(sample, wait=True)

    speak("This long sentence will be cancelled after about two seconds, "
          "to test that stopping speech works properly.")

    time.sleep(2)

    stop_all_speech()

    print("   cancel requested")

    speak("Cancel test finished. The speech self test is complete.", wait=True)

    print("=== TTS SELF-TEST DONE ===")


# =====================================================
# SYSTEM VOLUME  (sound increase / decrease)
# =====================================================

def press_volume_keys(up, presses):

    if os.name != "nt":
        return

    key_code = 0xAF if up else 0xAE   # VK_VOLUME_UP / VK_VOLUME_DOWN

    for _ in range(presses):
        ctypes.windll.user32.keybd_event(key_code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(key_code, 0, 2, 0)


def get_volume_interface():

    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    speakers = AudioUtilities.GetSpeakers()

    if hasattr(speakers, "EndpointVolume"):
        return speakers.EndpointVolume

    interface = speakers.Activate(
        IAudioEndpointVolume._iid_,
        CLSCTX_ALL,
        None
    )

    return cast(interface, POINTER(IAudioEndpointVolume))


def get_system_volume():

    try:
        return get_volume_interface().GetMasterVolumeLevelScalar()
    except Exception:
        return None


def set_system_volume(level):

    level = max(0.0, min(1.0, level))

    try:

        volume = get_volume_interface()
        volume.SetMute(0, None)
        volume.SetMasterVolumeLevelScalar(level, None)

        return level

    except Exception as e:

        print("pycaw not available:", e)

        return None


def change_system_volume(delta):

    current = get_system_volume()

    if current is not None:

        new_level = set_system_volume(current + delta)

        if new_level is not None:
            speak("Volume " + str(int(round(new_level * 100))) + " percent")
            return

    # Fallback: keyboard volume keys
    press_volume_keys(delta > 0, max(1, int(abs(delta) * 50)))

    speak("Volume up" if delta > 0 else "Volume down")


# Set volume to max at start
if set_system_volume(START_SYSTEM_VOLUME) is None:
    press_volume_keys(True, 50)


def print_audio_diagnostics():

    try:

        vol = get_volume_interface()

        print(
            "AUDIO: Windows master volume %d%%, muted: %s" % (
                round(vol.GetMasterVolumeLevelScalar() * 100),
                bool(vol.GetMute())
            )
        )

    except Exception as e:

        print("AUDIO DIAGNOSTIC: could not read Windows volume:", repr(e))


print_audio_diagnostics()


# =====================================================
# TRANSLATION
# English text typed by gestures -> American English / Tamil / Hindi / Japanese.
# Google first, MyMemory as backup. Every result is checked, so an empty
# text, an error text, or text in the wrong script is NEVER sent.
# =====================================================

def _translation_is_valid(original, result, code):

    result = (result or "").strip()

    if not result:
        return False

    upper = result.upper()

    if "MYMEMORY WARNING" in upper or "QUERY LENGTH LIMIT" in upper or "INVALID" in upper[:20]:
        return False

    # For Tamil / Hindi / Japanese the answer must really contain that script
    if code in ("ta-IN", "hi-IN", "ja-JP") and any(ch.isalpha() for ch in original):

        if not any(_script_of(ch) == code for ch in result):
            return False

    return True


def _http_get_json(url, timeout=12):

    import json
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})

    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _translate_google_gtx(line, code):

    # Google's lightweight endpoint (different from the one deep_translator uses)
    short = LANGUAGES[code]["short"]

    url = (
        "https://translate.googleapis.com/translate_a/single?client=gtx"
        "&sl=" + ("auto" if code == "en-US" else "en") +
        "&tl=" + short + "&dt=t&q=" + urllib.parse.quote(line)
    )

    data = _http_get_json(url)

    return "".join(part[0] for part in data[0] if part and part[0])


def _translate_google_lib(line, code):

    from deep_translator import GoogleTranslator

    return GoogleTranslator(
        source="auto" if code == "en-US" else "en",
        target=LANGUAGES[code]["short"]
    ).translate(line)


def _translate_mymemory_direct(line, code):

    url = (
        "https://api.mymemory.translated.net/get?q=" + urllib.parse.quote(line) +
        "&langpair=en|" + LANGUAGES[code]["short"]
    )

    return _http_get_json(url)["responseData"]["translatedText"]


def _translate_mymemory_lib(line, code):

    return MyMemoryTranslator(
        source="en-US",
        target=LANGUAGES[code]["mymemory"]
    ).translate(line)


def _normalize_for_translation(line):

    # Gesture typing gives ALL CAPITALS. Translators handle normal text much
    # better ("WORD" came back unchanged), so use normal sentence case.
    line = line.strip()

    if line.isupper():
        line = line.lower()

    return line[:1].upper() + line[1:]


def _translate_line(line, code):

    line = _normalize_for_translation(line)

    engines = [
        ("Google (gtx)", _translate_google_gtx),
        ("Google (library)", _translate_google_lib),
        ("MyMemory (direct)", _translate_mymemory_direct),
        ("MyMemory (library)", _translate_mymemory_lib),
    ]

    for name, engine in engines:

        if code == "en-US" and name.startswith("MyMemory"):
            continue

        for attempt in (1, 2):

            try:

                result = engine(line, code)

                if _translation_is_valid(line, result, code):

                    print("Translation OK via " + name)

                    return result.strip()

                print("Translation (" + name + ") gave an unusable result:", repr(result))

                break   # a bad answer will not improve by asking again

            except Exception as e:

                print("Translation error (" + name + "):", repr(e))

                if attempt == 1 and ("TooMany" in repr(e) or "429" in repr(e)):
                    time.sleep(2)   # rate limited: wait once, then retry the same engine
                else:
                    break

    return None


def translate_message(message, target_language):

    cfg = LANGUAGES.get(target_language)

    if cfg is None or not (message or "").strip():

        speak("Translation failed. Please try again.")

        return None

    # Already in the target language: nothing to translate
    if detect_language(message) == target_language:

        print("Translation skipped: text is already", target_language)

        return message

    translated_lines = []

    for line in message.split("\n"):

        if not line.strip():

            translated_lines.append("")

            continue

        if detect_language(line) == target_language and any(ch.isalpha() for ch in line):

            translated_lines.append(line.strip())

            continue

        translated = _translate_line(line.strip(), target_language)

        if translated is None:

            print("Translation failed for:", line)

            speak("Translation failed. Please try again.")

            return None

        translated_lines.append(translated)

    result = "\n".join(translated_lines).strip()

    if not result:

        speak("Translation failed. Please try again.")

        return None

    print("Translated (" + target_language + "):", result)

    return result


# =====================================================
# GUIDE  (start / stop)
# =====================================================

GUIDE_MESSAGES = [
    "Welcome to AetherScript AI.",
    "To stop this guide at any time, show your index finger and little finger on one hand.",
    "I will now explain the twenty six alphabet gestures.",

    "For A, show one finger.",
    "For B, show two fingers.",
    "For C, show three fingers.",
    "For D, show four fingers.",
    "For E, show five fingers.",

    "For F, make a fist with your left hand and show one finger with your right hand.",
    "For G, make a fist with your left hand and show two fingers with your right hand.",
    "For H, make a fist with your left hand and show three fingers with your right hand.",
    "For I, make a fist with your left hand and show four fingers with your right hand.",
    "For J, make a fist with your left hand and show five fingers with your right hand.",

    "For K, show one finger with your left hand and make a fist with your right hand.",
    "For L, show two fingers with your left hand and make a fist with your right hand.",
    "For M, show three fingers with your left hand and make a fist with your right hand.",
    "For N, show four fingers with your left hand and make a fist with your right hand.",
    "For O, show five fingers with your left hand and make a fist with your right hand.",

    "For P, show one finger on both hands.",
    "For Q, show two fingers on both hands.",
    "For R, show three fingers on both hands.",
    "For S, show four fingers on both hands.",
    "For T, show five fingers on both hands.",

    "For U, show one non-thumb finger with one hand and a thumb with the other hand.",
    "For V, show two non-thumb fingers with one hand and a thumb with the other hand.",
    "For W, show three non-thumb fingers with one hand and a thumb with the other hand.",
    "For X, show four non-thumb fingers with one hand and a thumb with the other hand.",

    "For Y, show a thumb with one hand and five fingers with the other hand.",
    "For Z, make fists with both hands.",

    "Now the command mode.",
    "To turn command mode on or off, show index finger and little finger on both hands.",
    "In command mode, one finger is previous word, two fingers is next word, "
    "three fingers is previous paragraph, four fingers is next paragraph, "
    "and five fingers reads everything.",
    "Also in command mode, make a fist with your left hand and show one finger "
    "with your right hand to delete a letter, two fingers to delete a word, "
    "three fingers to delete a paragraph, four fingers for volume up, "
    "and five fingers for volume down.",

    "Now the hands free sending gestures.",
    "To finish your message, to finish the recipient name, or to say yes, "
    "make the O K sign with one hand. Touch your thumb and index finger together "
    "and raise your middle, ring and little fingers.",
    "To add a space, show your index, middle and little fingers, with the ring finger folded.",
    "To go back, delete a letter, or say no, show only your little finger.",
    "To start a new paragraph, make the O K sign with both hands.",
    "To cancel recipient entry and return to the text page, show only the little finger on both hands.",

    "Now the target language. After you finish a message, show one finger for "
    "American English, two fingers for Tamil, three fingers for Hindi, or four "
    "fingers for Japanese, then make the O K sign. Your message is translated "
    "before it is sent.",

    "The guide is complete."
]


def play_gesture_guide():

    global guide_is_playing

    guide_is_playing = True
    guide_stop_event.clear()

    for message in GUIDE_MESSAGES:

        if guide_stop_event.is_set():
            break

        speak(message, wait=True)

        if guide_stop_event.wait(0.4):
            break

    guide_is_playing = False


def start_guide():

    if guide_is_playing:
        return

    print("GUIDE START")

    threading.Thread(target=play_gesture_guide, daemon=True).start()


def stop_guide():

    print("GUIDE STOP")

    guide_stop_event.set()

    stop_all_speech()

    speak("Guide stopped.")


# =====================================================
# RESET HELPERS
# =====================================================

def reset_reading_positions():

    global word_position
    global paragraph_position

    word_position = -1
    paragraph_position = -1


def reset_gesture():

    global current_gesture
    global last_added_gesture
    global gesture_start_time

    current_gesture = ""
    last_added_gesture = ""
    gesture_start_time = 0


# =====================================================
# WINDOW FOCUS  (come back to gesture screen)
# =====================================================

def bring_camera_window_to_front():

    try:

        if os.name == "nt":

            hwnd = ctypes.windll.user32.FindWindowW(None, WINDOW_NAME)

            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)   # SW_RESTORE
                ctypes.windll.user32.SetForegroundWindow(hwnd)

        cv2.setWindowProperty(WINDOW_NAME, cv2.WND_PROP_TOPMOST, 1)
        cv2.setWindowProperty(WINDOW_NAME, cv2.WND_PROP_TOPMOST, 0)

    except Exception as e:

        print("FOCUS ERROR:", e)


# =====================================================
# WHATSAPP DRIVER
# =====================================================

def get_whatsapp_driver():

    global whatsapp_driver

    if whatsapp_driver is not None:

        try:
            _ = whatsapp_driver.title
            return whatsapp_driver
        except Exception:
            whatsapp_driver = None

    print("Starting WhatsApp Web...")

    options = Options()

    options.add_argument("--user-data-dir=" + CHROME_PROFILE_PATH)
    options.add_argument("--profile-directory=Default")
    options.add_argument("--start-maximized")

    options.add_experimental_option(
        "excludeSwitches",
        ["enable-automation"]
    )

    whatsapp_driver = webdriver.Chrome(options=options)

    whatsapp_driver.get("https://web.whatsapp.com")

    return whatsapp_driver


# =====================================================
# GET PHONE NUMBER
# =====================================================

def get_phone_number(recipient):

    recipient = recipient.strip().lower()

    print("Looking for contact:", recipient)

    if not os.path.exists(CONTACTS_FILE):

        print("contacts.txt NOT FOUND!")
        speak("Contacts file was not found.")

        return None

    try:

        with open(CONTACTS_FILE, "r", encoding="utf-8") as file:

            for line in file:

                line = line.strip()

                if not line or line.startswith("#") or "=" not in line:
                    continue

                name, number = line.split("=", 1)

                name = name.strip().lower()
                number = number.strip()

                if name == recipient:

                    number = (
                        number
                        .replace("+", "")
                        .replace(" ", "")
                        .replace("-", "")
                        .replace("(", "")
                        .replace(")", "")
                    )

                    print("CONTACT FOUND:", name, "->", number)

                    return number

    except Exception as e:

        print("CONTACT FILE ERROR:", e)

        return None

    print("CONTACT NOT FOUND:", recipient)

    return None


# =====================================================
# SEND WHATSAPP MESSAGE
# =====================================================

def send_whatsapp_message(recipient, message, already_translated=False):

    global whatsapp_driver

    try:

        print()
        print("======================================")
        print("WHATSAPP DIRECT SEND")
        print("RECIPIENT:", recipient)
        print("======================================")

        phone_number = get_phone_number(recipient)

        if not phone_number:

            speak("I could not find " + recipient + " in your contacts.")

            return False

        if not phone_number.isdigit() or len(phone_number) < 10:

            speak("The phone number is invalid.")

            return False

        speak("Opening WhatsApp and preparing the message for " + recipient.title() + ".")

        driver = get_whatsapp_driver()

        try:
            driver.maximize_window()
        except Exception:
            pass

        # Translate message if another language is selected
        # (skipped when the message was already translated before the recipient step)
        if selected_language != "en-US" and not already_translated:

            translated_message = translate_message(
                message,
                selected_language
            )

            if translated_message is None:

                print("Message not sent because translation failed.")
                speak("Message not sent because translation failed.")

                return False

            message = translated_message

        encoded_message = urllib.parse.quote(message, safe="")

        direct_url = (
            "https://web.whatsapp.com/send"
            "?phone=" + phone_number +
            "&text=" + encoded_message
        )

        driver.get(direct_url)

        speak("Opening chat with " + recipient.title())

        wait = WebDriverWait(driver, 90)

        message_box_locators = [
            (By.XPATH, '//div[@contenteditable="true" and @data-tab="10"]'),
            (By.XPATH, '//div[@contenteditable="true" and @aria-placeholder="Type a message"]'),
            (By.XPATH, '//div[@contenteditable="true" and starts-with(@aria-label, "Type a message")]'),
            (By.CSS_SELECTOR, 'div[title="Type a message"]')
        ]

        message_box = None

        for locator in message_box_locators:

            try:

                message_box = wait.until(
                    EC.presence_of_element_located(locator)
                )

                if message_box:
                    break

            except TimeoutException:
                continue

        if message_box is None:

            speak("I could not open the chat with " + recipient.title())

            return False

        print("Direct chat opened.")

        speak("Chat opened.")

        time.sleep(2)

        message_box.send_keys(Keys.ENTER)

        time.sleep(3)

        print("MESSAGE SENT SUCCESSFULLY")

        speak("Message sent successfully to " + recipient.title())

        return True

    except TimeoutException:

        speak("WhatsApp took too long to load.")

        return False

    except WebDriverException as e:

        print("WHATSAPP BROWSER ERROR:", e)

        whatsapp_driver = None

        speak("There was a WhatsApp browser error.")

        return False

    except Exception as e:

        print("WHATSAPP ERROR:", e)

        speak("Unable to send the message.")

        return False


def whatsapp_send_worker(recipient, message):

    """Runs in a background thread so the camera never freezes,
    and brings the gesture screen back when WhatsApp is done.
    Retries automatically and always tells the user what happened."""

    global whatsapp_busy
    global status_message
    global request_front
    global text
    global current_word

    whatsapp_busy = True
    status_message = "Sending WhatsApp message..."

    success = False

    try:

        for attempt in range(1, MAX_SEND_ATTEMPTS + 1):

            success = send_whatsapp_message(recipient, message, already_translated=True)

            if success:
                break

            if attempt < MAX_SEND_ATTEMPTS:

                speak("Message could not be sent. I will try again.", wait=True)

                time.sleep(2)

    finally:

        # Hide Chrome and go back to the gesture screen
        try:
            if whatsapp_driver is not None:
                whatsapp_driver.minimize_window()
        except Exception:
            pass

        request_front = True

        if success and CLEAR_TEXT_AFTER_SEND:

            text = ""
            current_word = ""
            reset_reading_positions()

        status_message = ""
        whatsapp_busy = False

        reset_gesture()

        if success:

            speak(
                "Message sent successfully. You are back on the text page. "
                "You can enter a new message."
            )

        else:

            speak(
                "Message could not be sent. Your message is still saved. "
                "You are back on the text page. To try again, finish your "
                "message with the O K sign and enter the recipient name."
            )


# =====================================================
# ROBUST WHATSAPP UNREAD DETECTION
#   (open, wait for login, wait for chat list, detect unread chats with
#    several strategies + retries, open each chat, read the messages)
# =====================================================

DEBUG_CHATLIST_FILE = os.path.join(os.getcwd(), "whatsapp_debug_chatlist.html")
DEBUG_CHAT_FILE = os.path.join(os.getcwd(), "whatsapp_debug_chat.html")


# ---------- JavaScript that runs INSIDE the WhatsApp page ----------
# One script reads the whole chat list at once, so it can not go "stale"
# and it does not depend on a single class name or XPath.

_JS_ROW_HELPERS = r"""
const pane = document.querySelector('#pane-side');
if (!pane) { return null; }

function getRows() {
  let rows = Array.from(pane.querySelectorAll('[role="listitem"]'));
  if (!rows.length) rows = Array.from(pane.querySelectorAll('[role="row"]'));
  if (!rows.length) rows = Array.from(pane.querySelectorAll('[data-testid="cell-frame-container"]'));
  if (!rows.length) {
    const g = pane.querySelector('[role="grid"], [role="list"], [role="listbox"]');
    if (g) rows = Array.from(g.children);
  }
  return rows;
}

function titleElOf(row) {
  const t = row.querySelector('span[title]');
  if (t) return t;
  return row.querySelector('[dir="auto"]');
}

function nameOf(row) {
  const t = titleElOf(row);
  if (!t) return '';
  return (t.getAttribute('title') || t.textContent || '').trim();
}

function filled(c) {
  return c && c !== 'transparent' && !/rgba\(\s*0,\s*0,\s*0,\s*0\s*\)/.test(c);
}

function unreadOf(row) {
  // Strategy 1: any element INSIDE the row whose accessible label says "unread"
  for (const el of row.querySelectorAll('[aria-label]')) {
    const label = el.getAttribute('aria-label') || '';
    if (/unread/i.test(label) && !/mark as/i.test(label)) {
      const m = label.match(/\d+/);
      const txt = (el.textContent || '').trim();
      let count = 1;
      if (m) count = parseInt(m[0]);
      else if (/^\d+$/.test(txt)) count = parseInt(txt);
      return {count: count, how: 'aria-label'};
    }
  }
  // Strategy 2: test-id that mentions unread
  const tid = row.querySelector('[data-testid*="unread"]');
  if (tid) {
    const t = (tid.textContent || '').trim();
    return {count: /^\d+$/.test(t) ? parseInt(t) : 1, how: 'data-testid'};
  }
  // Strategy 3: a small numeric badge with a coloured background
  for (const s of row.querySelectorAll('span')) {
    if (s.children.length) continue;
    const t = (s.textContent || '').trim();
    if (!/^\d{1,4}$/.test(t)) continue;
    let a = s;
    for (let k = 0; k < 3 && a; k++, a = a.parentElement) {
      if (filled(getComputedStyle(a).backgroundColor)) {
        return {count: parseInt(t), how: 'numeric-badge'};
      }
    }
  }
  return null;
}
"""

JS_CHAT_ROWS = _JS_ROW_HELPERS + r"""
return getRows().map(r => ({name: nameOf(r), unread: unreadOf(r)}));
"""

JS_FIND_CHAT_TITLE = _JS_ROW_HELPERS + r"""
const target = arguments[0];
for (const r of getRows()) {
  if (nameOf(r) === target) { return titleElOf(r); }
}
return null;
"""

JS_FIND_CHIP = r"""
const label = arguments[0];
const root = document.querySelector('#side') || document.body;
const nodes = root.querySelectorAll('button, [role="button"], [role="tab"], [role="radio"], [role="option"]');
for (const c of nodes) {
  const t = (c.textContent || '').trim();
  const a = (c.getAttribute('aria-label') || '').trim();
  if (t === label || a === label) return c;
  if (label === 'Unread' && /^Unread(\s|\d|$)/.test(t)) return c;
}
return null;
"""

JS_CHAT_HEADER = r"""
const h = document.querySelector('#main header span[title]');
return h ? (h.getAttribute('title') || h.textContent || '').trim() : '';
"""

JS_READ_INCOMING = r"""
const main = document.querySelector('#main');
if (!main) { return null; }

// 1) every message row (incoming AND outgoing), found by several strategies
let all = Array.from(main.querySelectorAll('[data-id]')).filter(
  e => /^(true|false)_/.test(e.getAttribute('data-id') || ''));
if (!all.length) all = Array.from(main.querySelectorAll('.message-in, .message-out'));
if (!all.length) {
  all = Array.from(main.querySelectorAll('[role="row"], [role="listitem"]')).filter(
    e => e.querySelector('[data-pre-plain-text], .copyable-text'));
}
// keep only the outermost element of nested matches
all = all.filter(e => !all.some(o => o !== e && o.contains(e)));

function isIncoming(e) {
  const id = e.getAttribute('data-id') || '';
  if (id) return id.startsWith('false_');
  if (e.classList.contains('message-in') || e.querySelector('.message-in')) return true;
  if (e.classList.contains('message-out') || e.querySelector('.message-out')) return false;
  return true;
}

// 2) the "N unread messages" divider line, if it is in the page right now
let divider = null;
let dividerCount = null;
for (const n of main.querySelectorAll('span, div')) {
  if (n.children.length === 0) {
    const t = (n.textContent || '').trim();
    const m = t.match(/^(\d+)\s+unread messages?$/i);
    if (m) { divider = n; dividerCount = parseInt(m[1]); break; }
  }
}

function textOf(e) {
  let parts = [];
  e.querySelectorAll('span.selectable-text, span[data-testid="selectable-text"], .selectable-text').forEach(n => {
    const t = (n.innerText || n.textContent || '').trim();
    if (t) parts.push(t);
  });
  parts = parts.filter((t, i) => parts.indexOf(t) === i);
  parts = parts.filter(t => !parts.some(o => o !== t && o.includes(t)));
  if (parts.length) return parts.join('\n');
  const c = e.querySelector('[data-pre-plain-text]');
  if (c) {
    const t = (c.innerText || c.textContent || '').trim();
    if (t) return t;
  }
  return '';
}

function kindOf(e, text) {
  if (text) return 'text';
  if (e.querySelector('video, audio, canvas, img:not([data-plain-text]), ' +
      '[data-icon*="audio"], [data-icon*="ptt"], [data-icon*="document"], [data-icon*="play"], ' +
      '[data-icon*="sticker"], [data-icon*="image"], [data-icon*="video"], [data-icon*="download"], ' +
      '[data-icon*="location"], [data-icon*="contact"]')) return 'media';
  return 'unknown';
}

const items = [];
const seenIds = {};
let before = 0;
for (const e of all) {
  if (!isIncoming(e)) continue;
  if (divider && (divider.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_PRECEDING)) before++;
  const text = textOf(e);
  let id = e.getAttribute('data-id') || '';
  if (!id) {
    const meta = (e.querySelector('[data-pre-plain-text]') || {getAttribute: () => ''}).getAttribute('data-pre-plain-text') || '';
    id = 'x:' + meta + '|' + text.slice(0, 60);
  }
  if (seenIds[id] !== undefined) { seenIds[id]++; id = id + '#' + seenIds[id]; } else { seenIds[id] = 0; }
  items.push({id: id, text: text, kind: kindOf(e, text)});
}
return {items: items, dividerIndex: divider ? before : -1, dividerCount: dividerCount};
"""

# Scrolls the message pane to its top so WhatsApp loads older messages
JS_SCROLL_UP = r"""
const main = document.querySelector('#main');
if (!main) { return null; }
function scrollerOf() {
  const first = main.querySelector('[data-id]') || main.querySelector('.message-in, .message-out');
  let el = first ? first.parentElement : null;
  while (el && el !== document.body) {
    const oy = getComputedStyle(el).overflowY;
    if ((oy === 'auto' || oy === 'scroll') && el.scrollHeight > el.clientHeight + 5) return el;
    el = el.parentElement;
  }
  return null;
}
const sc = scrollerOf();
if (!sc) { return {ok: false}; }
const before = sc.scrollTop;
sc.scrollTop = 0;
return {ok: true, before: before};
"""

# Long messages are cut off by WhatsApp with a "Read more" button
JS_EXPAND_READ_MORE = r"""
let n = 0;
const nodes = document.querySelectorAll('#main [role="button"], #main button, #main .read-more-button');
for (const b of nodes) {
  if (/^read more$/i.test((b.textContent || '').trim())) { b.click(); n++; }
}
return n;
"""


# ---------- debugging helper ----------

def dump_whatsapp_debug(driver, reason, which="chatlist"):

    """Saves the real WhatsApp HTML to a file so the selectors can be checked
    against the real page. NOTE: the file contains your chat names/messages."""

    if not DEBUG_WHATSAPP:
        return

    try:

        selector = "#pane-side" if which == "chatlist" else "#main"

        html = driver.execute_script(
            "const e = document.querySelector(arguments[0]);"
            "return e ? e.outerHTML : document.body.outerHTML;",
            selector
        )

        path = DEBUG_CHATLIST_FILE if which == "chatlist" else DEBUG_CHAT_FILE

        with open(path, "w", encoding="utf-8") as file:

            file.write("<!-- reason: " + reason + " | title: " + str(driver.title) + " -->\n")
            file.write((html or "")[:400000])

        print("DEBUG: saved WhatsApp HTML to", path, "(" + reason + ")")

    except Exception as e:

        print("DEBUG DUMP ERROR:", repr(e))


# ---------- login / loading ----------

def _click_use_here(driver):

    # "WhatsApp is open in another window" -> press "Use here"
    driver.execute_script(
        "for (const b of document.querySelectorAll('button, div[role=button]')) {"
        "  if ((b.textContent || '').trim() === 'Use here') { b.click(); return true; } }"
        "return false;"
    )


def wait_for_whatsapp_login(driver):

    """States: loading -> QR/login required -> logged in (chat list container exists)."""

    start = time.time()
    next_hint = start + 8
    qr_visible = False

    while time.time() - start < WHATSAPP_LOGIN_TIMEOUT:

        try:

            if driver.find_elements(By.XPATH, '//div[@id="pane-side"]'):

                print("WhatsApp: logged in, chat list container found")

                return True

            _click_use_here(driver)

            qr_visible = bool(driver.find_elements(
                By.XPATH,
                '//canvas[@aria-label] | //div[@data-ref] | //*[@data-testid="qrcode"]'
            ))

        except WebDriverException as e:

            print("WhatsApp: browser closed or not reachable:", repr(e))

            return False

        if time.time() >= next_hint:

            if qr_visible:
                speak(
                    "WhatsApp is asking to be linked. "
                    "Please ask someone to scan the QR code on the screen."
                )
            else:
                speak("WhatsApp is loading.")

            next_hint = time.time() + 30

        time.sleep(1)

    return False


# ---------- chat list ----------

def get_chat_snapshot(driver):

    try:

        return driver.execute_script(JS_CHAT_ROWS) or []

    except WebDriverException as e:

        print("CHAT LIST READ ERROR:", repr(e))

        return []


def wait_for_chat_list_ready(driver, timeout):

    """Waits until chat rows exist AND the list stops changing."""

    start = time.time()
    last_signature = None
    stable = 0

    while time.time() - start < timeout:

        names = [r.get("name", "") for r in get_chat_snapshot(driver) if r.get("name")]

        if names:

            signature = tuple(names)

            stable = stable + 1 if signature == last_signature else 0
            last_signature = signature

            if stable >= 2:
                return True

        time.sleep(1)

    return last_signature is not None


def unread_count_from_title(driver):

    # WhatsApp Web shows "(3) WhatsApp" in the tab title when chats are unread.
    # Used only as an independent cross-check of the DOM scan.
    try:

        match = re.match(r"\s*\((\d+)\)", driver.title or "")

        return int(match.group(1)) if match else 0

    except Exception:

        return 0


def chats_from_rows(rows):

    chats = []
    seen = set()

    for row in rows:

        name = (row.get("name") or "").strip()
        unread = row.get("unread")

        if name and unread and name not in seen:

            seen.add(name)
            chats.append((name, max(1, int(unread.get("count") or 1))))

    return chats


def _click_chip(driver, label):

    chip = driver.execute_script(JS_FIND_CHIP, label)

    if not chip:
        return False

    try:
        chip.click()
    except Exception:
        driver.execute_script("arguments[0].click();", chip)

    return True


def detect_via_unread_filter(driver):

    """Presses WhatsApp's 'Unread' filter and LEAVES IT ON,
    so the chats are read from the Unread list. Returns (worked, chats)."""

    try:

        if not _click_chip(driver, "Unread"):
            print("UNREAD FILTER: chip not found")
            return False, []

        time.sleep(2)

        chats = []
        seen = set()

        for row in get_chat_snapshot(driver):

            name = (row.get("name") or "").strip()

            if name and name not in seen:

                seen.add(name)

                unread = row.get("unread") or {}

                chats.append((name, max(1, int(unread.get("count") or 1))))

        return True, chats

    except Exception as e:

        print("UNREAD FILTER ERROR:", repr(e))

        return False, []


def activate_unread_filter(driver):

    # keep the Unread filter ON while reading
    try:
        ok = _click_chip(driver, "Unread")
        time.sleep(2)
        return ok
    except Exception:
        return False


def detect_unread_chats(driver):

    """Returns ("found", chats) / ("none", []) / ("failed", [])."""

    filter_worked = False
    rows_seen = 0
    title_unread = 0

    for attempt in range(1, UNREAD_DETECT_ATTEMPTS + 1):

        wait_for_chat_list_ready(driver, 20)

        rows = get_chat_snapshot(driver)

        rows_seen = max(rows_seen, len(rows))

        chats = chats_from_rows(rows)

        title_unread = unread_count_from_title(driver)

        print(
            "UNREAD DETECT attempt %d/%d: chat rows=%d, unread chats found=%d, "
            "browser title says=%d" % (
                attempt, UNREAD_DETECT_ATTEMPTS, len(rows), len(chats), title_unread
            )
        )

        if chats:
            activate_unread_filter(driver)     # read from the Unread list
            return "found", chats

        last_attempt = attempt == UNREAD_DETECT_ATTEMPTS

        # The tab title says "unread", or this is our last try: use the second strategy
        if title_unread > 0 or last_attempt:

            filter_worked, filter_chats = detect_via_unread_filter(driver)

            print("UNREAD FILTER: worked=%s, chats=%d" % (filter_worked, len(filter_chats)))

            if filter_chats:
                return "found", filter_chats    # filter is left ON

        if not last_attempt:
            time.sleep(UNREAD_RETRY_WAIT)

    if rows_seen == 0:

        # The chat list could not even be read: do NOT pretend there is nothing unread
        dump_whatsapp_debug(driver, "no chat rows could be read")

        return "failed", []

    if title_unread > 0:

        dump_whatsapp_debug(driver, "title shows unread but none detected")

        return "failed", []

    if not filter_worked:
        dump_whatsapp_debug(driver, "no unread found and could not double-check")

    return "none", []


# ---------- opening and reading one chat ----------

def open_chat(driver, name):

    # First look in the current list (the Unread list); if the chat is not
    # there, switch to the All list and look once more.
    for round_number in range(2):

        for _ in range(3):

            element = driver.execute_script(JS_FIND_CHAT_TITLE, name)

            if element:

                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)

                try:
                    element.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", element)

                return True

            driver.execute_script(
                "const p = document.querySelector('#pane-side'); if (p) p.scrollTop = 0;"
            )

            time.sleep(1.5)

        if round_number == 0:

            print("OPEN CHAT: not in the Unread list, trying the All list")

            _click_chip(driver, "All")

            time.sleep(2)

    return False


def wait_until_chat_is_open(driver, name):

    WebDriverWait(driver, 15).until(
        EC.presence_of_element_located((By.XPATH, '//div[@id="main"]'))
    )

    wanted = name.lower()

    for _ in range(10):

        header = (driver.execute_script(JS_CHAT_HEADER) or "").strip().lower()

        # If the header can not be read, do not block; otherwise it must match
        if not header or wanted in header or header in wanted:
            return True

        time.sleep(1)

    return False


# =====================================================
# UNREAD MESSAGE READER
# For every unread chat: find the REAL unread count, scroll up until the
# whole unread part is loaded, collect every unread message by its stable
# message id, read each one exactly once, then report exact numbers.
# There is NO fixed message limit anywhere.
# =====================================================

def _merge_ids(order, snapshot_ids):

    """Merges the ids currently in the page into the ordered list of every id seen so far."""

    seen = set(order)

    if not seen:
        order.extend(snapshot_ids)
        return

    leading = []
    anchor = None

    for message_id in snapshot_ids:

        if message_id in seen:

            if leading:

                position = order.index(message_id)
                order[position:position] = leading
                seen.update(leading)
                leading = []

            anchor = message_id

        elif anchor is None:

            leading.append(message_id)

        else:

            order.insert(order.index(anchor) + 1, message_id)
            seen.add(message_id)
            anchor = message_id

    if leading and anchor is None:
        order.extend(leading)   # no overlap with what we had: cannot place them, keep them


def collect_unread_messages(driver, expected, chat_name):

    """Returns a dict:
       ids      - ids of the unread messages, oldest first
       store    - id -> {"text":..., "kind": "text"|"media"|"unknown"}
       expected - how many unread messages WhatsApp says there are
       method   - "divider" / "count" / "partial" (how the unread part was found)"""

    order = []
    store = {}

    divider_found = False
    divider_previous = None     # id of the message just BEFORE the divider ("" = none loaded before it)
    divider_count = None

    last_signature = None
    stalled = 0
    rounds = 0
    max_rounds = 60 + (expected // 2 if expected else 0)

    while rounds < max_rounds:

        rounds += 1

        data = driver.execute_script(JS_READ_INCOMING)

        if data and data.get("items") is not None:

            items = data["items"]
            ids = [item["id"] for item in items]

            for item in items:
                store[item["id"]] = item

            _merge_ids(order, ids)

            if data.get("dividerIndex", -1) >= 0:

                divider_found = True
                divider_count = data.get("dividerCount")

                index = data["dividerIndex"]

                divider_previous = ids[index - 1] if index > 0 else ""

        if divider_found:
            break

        if expected and len(order) >= expected:
            break

        signature = (len(order), order[0] if order else None)

        stalled = stalled + 1 if signature == last_signature else 0

        last_signature = signature

        if stalled >= SCROLL_STALL_LIMIT:

            print("UNREAD LOAD: reached the top of the chat, nothing more to load")

            break

        scroll_result = driver.execute_script(JS_SCROLL_UP)

        if scroll_result is not None and not scroll_result.get("ok"):
            print("UNREAD LOAD: message scroll area not found")

        print("UNREAD LOAD: %s - loaded %d incoming messages so far, scrolling up (round %d)"
              % (chat_name, len(order), rounds))

        time.sleep(SCROLL_WAIT)

    # Which messages are the unread ones?
    if divider_found:

        if divider_previous == "":
            unread_ids = list(order)
        else:
            unread_ids = order[order.index(divider_previous) + 1:] if divider_previous in order else list(order)

        method = "divider"

        real_expected = divider_count or expected or len(unread_ids)

    else:

        wanted = expected or 1

        unread_ids = order[-wanted:]

        method = "count" if len(order) >= wanted else "partial"

        real_expected = expected or len(unread_ids)

    # Expand "Read more" in long messages, then refresh the texts
    try:

        if driver.execute_script(JS_EXPAND_READ_MORE):

            time.sleep(1)

            data = driver.execute_script(JS_READ_INCOMING)

            if data and data.get("items"):

                for item in data["items"]:

                    if item["id"] in store and item.get("text"):
                        store[item["id"]] = item

    except Exception as e:

        print("READ MORE ERROR:", repr(e))

    return {
        "ids": unread_ids,
        "store": store,
        "expected": real_expected,
        "method": method,
    }


def read_one_unread_chat(driver, name, count, processed_ids):

    """Reads every unread message of one chat.
    Returns (expected, processed, failed). processed + failed == expected."""

    try:

        if not open_chat(driver, name):

            print("READ CHAT: could not find chat row for", name)

            return count, 0, count

        if not wait_until_chat_is_open(driver, name):

            print("READ CHAT: opened chat header does not match", name)

            return count, 0, count

        time.sleep(1.5)

        info = collect_unread_messages(driver, count, name)

        ids = info["ids"]
        expected = max(info["expected"], len(ids))
        found = len(ids)

        print("UNREAD CHAT: Name: %s  Detected unread count: %d  (badge: %d, method: %s, found in page: %d)"
              % (name, expected, count, info["method"], found))

        speak(
            name + " has " + str(expected) +
            (" unread message." if expected == 1 else " unread messages."),
            wait=True
        )

        if found == 0:

            print("READ CHAT: no unread messages could be extracted for", name)

            dump_whatsapp_debug(driver, "no incoming messages found", which="chat")

            speak("I could not read the messages of " + name + ".", wait=True)

            return expected, 0, expected

        if found < expected:

            speak("I could only load " + str(found) + " of them.", wait=True)

        processed = 0
        failed = 0

        for number, message_id in enumerate(ids, start=1):

            if message_id in processed_ids:

                print("PROCESSING: %d/%d already read, skipped" % (number, found))

                processed += 1

                continue

            item = info["store"].get(message_id, {})

            print("PROCESSING: %d/%d (%s)" % (number, found, item.get("kind", "?")))

            speak("Message " + str(number) + " of " + str(found) + ".", wait=True)

            kind = item.get("kind")
            text_value = (item.get("text") or "").strip()

            if kind == "text" and text_value:

                speak_multilingual(text_value, wait=True)

                processed += 1

            elif kind == "media":

                speak("This unread message contains media and cannot be read as text.", wait=True)

                processed += 1

            else:

                print("Message %d/%d: text extraction failed." % (number, found))

                speak("This message could not be read.", wait=True)

                failed += 1

                continue

            processed_ids.add(message_id)

        failed += max(0, expected - found)

        if failed == 0:

            speak(str(processed) + " of " + str(expected) + " messages read.", wait=True)

        else:

            speak(
                str(processed) + " of " + str(expected) + " messages read. " +
                str(failed) + (" message" if failed == 1 else " messages") + " could not be read.",
                wait=True
            )

        return expected, processed, failed

    except Exception as e:

        print("READ CHAT ERROR:", name, repr(e))

        traceback.print_exc()

        return count, 0, count


def read_unread_messages(driver):

    # 1) wait until the chat list is really there and filled in
    wait_for_chat_list_ready(driver, CHAT_LIST_TIMEOUT)

    speak("WhatsApp is ready. Checking unread messages.", wait=True)

    # 2) detect (multiple strategies + retries)
    status, chats = detect_unread_chats(driver)

    if status == "failed":

        speak(
            "I was unable to detect unread chats. "
            "Returning to the text page. You can still type messages.",
            wait=True
        )

        return

    if status == "none":

        speak("No unread messages found. Returning to the text page.", wait=True)

        return

    badge_total = sum(count for _, count in chats)

    speak(
        "You have " + str(len(chats)) +
        (" unread chat." if len(chats) == 1 else " unread chats."),
        wait=True
    )

    speak(
        "You have " + str(badge_total) +
        (" unread message." if badge_total == 1 else " unread messages."),
        wait=True
    )

    speak("Reading unread messages.", wait=True)

    # 3) read every unread chat completely (from the Unread list)
    processed_ids = set()

    total_expected = 0
    total_processed = 0
    total_failed = 0

    for name, count in chats:

        expected, processed, failed = read_one_unread_chat(driver, name, count, processed_ids)

        total_expected += expected
        total_processed += processed
        total_failed += failed

    # all chats are read: go back to the normal "All" list
    try:
        _click_chip(driver, "All")
        time.sleep(1)
    except Exception:
        pass

    print("UNREAD SUMMARY: expected=%d processed=%d failed=%d" % (
        total_expected, total_processed, total_failed))

    # 4) only now is the job really finished - and only say so if it is TRUE
    if total_failed == 0 and total_processed == total_expected:

        speak("All unread messages have been read. Returning to the text page.", wait=True)

    else:

        speak(
            "I read " + str(total_processed) + " of " + str(total_expected) +
            " unread messages. " + str(total_failed) +
            (" message" if total_failed == 1 else " messages") +
            " could not be read. Returning to the text page.",
            wait=True
        )


def startup_worker():

    """Runs once at start in a background thread (camera keeps running)."""

    global startup_busy
    global status_message
    global request_front

    startup_busy = True
    status_message = "Opening WhatsApp..."

    try:

        speak("Welcome to AetherScript AI. WhatsApp is opening.", wait=True)

        print("TTS STARTUP CHECK:", "OK" if tts_stats["ok"] > 0 else "FAILED - read the TTS lines above")

        driver = get_whatsapp_driver()

        if wait_for_whatsapp_login(driver):

            status_message = "Reading unread messages..."

            read_unread_messages(driver)

        else:

            speak(
                "I could not open your WhatsApp chats. "
                "Returning to the text page. You can still type messages.",
                wait=True
            )

    except Exception as e:

        print("STARTUP ERROR:", repr(e))

        traceback.print_exc()

        speak(
            "There was a problem opening WhatsApp. Returning to the text page.",
            wait=True
        )

    finally:

        try:
            if whatsapp_driver is not None:
                whatsapp_driver.minimize_window()
        except Exception:
            pass

        request_front = True
        status_message = ""

        reset_gesture()

        startup_busy = False

        speak(
            "Text page is ready. You can type your message using hand gestures. "
            "When your message is complete, make the O K sign: touch your thumb and "
            "index finger, and raise your other three fingers."
        )


# =====================================================
# FINGER HELPERS
# =====================================================

def finger_states(hand, handedness):

    lm = hand.landmark

    index = lm[8].y < lm[6].y
    middle = lm[12].y < lm[10].y
    ring = lm[16].y < lm[14].y
    pinky = lm[20].y < lm[18].y

    if handedness == "Right":
        thumb = lm[4].x < lm[3].x
    else:
        thumb = lm[4].x > lm[3].x

    return thumb, index, middle, ring, pinky


def is_rock_pose(states):

    thumb, index, middle, ring, pinky = states

    # Index + little finger up, middle + ring down (thumb ignored)
    return index and pinky and not middle and not ring


def is_call_pose(states):

    thumb, index, middle, ring, pinky = states

    # Thumb + little finger up, others down
    return thumb and pinky and not index and not middle and not ring


def is_thumb_only(states):

    thumb, index, middle, ring, pinky = states

    return thumb and not index and not middle and not ring and not pinky


def is_ok_pose(states):

    thumb, index, middle, ring, pinky = states

    # "O K" sign: index curled (touching thumb), middle + ring + pinky up
    return middle and ring and pinky and not index


def is_space_pose(states):

    thumb, index, middle, ring, pinky = states

    # Index + middle + little finger up, ring finger folded
    return index and middle and pinky and not ring


def is_pinky_only(states):

    thumb, index, middle, ring, pinky = states

    # Only the little finger up (thumb down)
    return pinky and not thumb and not index and not middle and not ring


# =====================================================
# GESTURE -> LETTER / COMMAND
# =====================================================

def detect_special_pose(infos):

    # One hand
    if len(infos) == 1:

        states = infos[0]["states"]

        if is_call_pose(states):
            return "CMD_GUIDE_START"

        if is_rock_pose(states):
            return "CMD_GUIDE_STOP"

        if is_ok_pose(states):
            return "CMD_DONE"

        if is_space_pose(states):
            return "CMD_SPACE"

        if is_pinky_only(states):
            return "CMD_BACK"

    # Both hands rock = toggle command mode
    elif len(infos) == 2 and not whatsapp_mode and not language_mode:

        if is_rock_pose(infos[0]["states"]) and is_rock_pose(infos[1]["states"]):
            return "CMD_TOGGLE_MODE"

        # both hands O K = new paragraph
        if is_ok_pose(infos[0]["states"]) and is_ok_pose(infos[1]["states"]):
            return "CMD_NEWLINE"

    # both hands little finger only = cancel recipient entry
    elif len(infos) == 2 and (whatsapp_mode or language_mode):

        if is_pinky_only(infos[0]["states"]) and is_pinky_only(infos[1]["states"]):
            return "CMD_CANCEL"

    return ""


def detect_command_gesture(lc, rc):

    # One hand: 1-5
    single = {
        1: "CMD_PREV_WORD",
        2: "CMD_NEXT_WORD",
        3: "CMD_PREV_PARA",
        4: "CMD_NEXT_PARA",
        5: "CMD_READ_ALL",
    }

    # Left fist + right hand 1-5
    double = {
        1: "CMD_DELETE_LETTER",
        2: "CMD_DELETE_WORD",
        3: "CMD_DELETE_PARA",
        4: "CMD_VOLUME_UP",
        5: "CMD_VOLUME_DOWN",
    }

    if lc is not None and rc is None:
        return single.get(lc, "")

    if rc is not None and lc is None:
        return single.get(rc, "")

    if lc == 0 and rc is not None:
        return double.get(rc, "")

    return ""


def detect_letter(lc, rc, lt, rt, lnt, rnt):

    # One hand = A-E
    if lc is not None and rc is None:
        return "ABCDE"[lc - 1] if 1 <= lc <= 5 else ""

    if rc is not None and lc is None:
        return "ABCDE"[rc - 1] if 1 <= rc <= 5 else ""

    if lc is None and rc is None:
        return ""

    # Two hands

    # Y: thumb on one hand + five fingers on the other
    if (lt and rc == 5) or (rt and lc == 5):
        return "Y"

    # U-X MUST be checked BEFORE P-T (U = thumb + 1 finger looks like P = 1 + 1).
    # The "finger hand" must not have its thumb up (count == non-thumb count).
    for n in range(1, 5):

        if lt and not rt and rnt == n and rc == n:
            return "UVWX"[n - 1]

        if rt and not lt and lnt == n and lc == n:
            return "UVWX"[n - 1]

    if lc == 0 and rc == 0:
        return "Z"

    if lc == 0 and 1 <= rc <= 5:
        return "FGHIJ"[rc - 1]

    if rc == 0 and 1 <= lc <= 5:
        return "KLMNO"[lc - 1]

    if lc == rc and 1 <= lc <= 5:
        return "PQRST"[lc - 1]

    return ""


# =====================================================
# TEXT EDITING
# =====================================================

def delete_last_letter():

    global text
    global current_word

    if not text:

        speak("No letter available.")

        return

    text = text[:-1]

    if current_word:
        current_word = current_word[:-1]

    reset_reading_positions()

    print("LAST LETTER DELETED")

    speak("Letter deleted.")


def delete_last_word():

    global text
    global current_word

    if not text.strip():

        speak("No word available.")

        return

    text = text.rstrip()

    cut_position = max(text.rfind(" "), text.rfind("\n"))

    if cut_position == -1:
        text = ""
    else:
        text = text[:cut_position + 1]

    current_word = ""

    reset_reading_positions()

    print("LAST WORD DELETED")

    speak("Word deleted.")


def delete_last_paragraph():

    global text
    global current_word

    paragraphs = text.split("\n")

    while paragraphs and not paragraphs[-1].strip():
        paragraphs.pop()

    if not paragraphs:

        text = ""
        current_word = ""

        reset_reading_positions()

        speak("No paragraph available.")

        return

    paragraphs.pop()

    text = "\n".join(paragraphs)

    current_word = ""

    reset_reading_positions()

    print("LAST PARAGRAPH DELETED")

    speak("Paragraph deleted.")


def add_space():

    global text
    global current_word

    text += " "

    if current_word.strip():

        print("WORD COMPLETED:", current_word)

        speak(current_word)

    else:

        speak("Space.")

    current_word = ""

    reset_gesture()
    reset_reading_positions()

    print("SPACE ADDED")


def add_new_paragraph():

    global text
    global current_word

    text += "\n"

    current_word = ""

    reset_gesture()
    reset_reading_positions()

    print("NEW PARAGRAPH")

    speak("New paragraph.")


# =====================================================
# READING
# =====================================================

def get_paragraphs():

    return [p.strip() for p in text.split("\n") if p.strip()]


def read_last_letter():

    for character in reversed(text):

        if character.isalpha():

            speak(character)

            return

    speak("No letter available.")


def read_last_word():

    global word_position

    words = text.split()

    if not words:

        speak("No word available.")

        return

    word_position = len(words) - 1

    speak(words[word_position])


def read_last_paragraph():

    global paragraph_position

    paragraphs = get_paragraphs()

    if not paragraphs:

        speak("No paragraph available.")

        return

    paragraph_position = len(paragraphs) - 1

    speak(paragraphs[paragraph_position])


def read_full_text():

    if not text.strip():

        speak("No text available.")

        return

    full_text = text.strip()

    print("FULL TEXT:", full_text)

    speak(full_text)


def previous_word():

    global word_position

    words = text.split()

    if not words:

        speak("No word available.")

        return

    if word_position == -1:
        word_position = len(words) - 1
    else:
        word_position = max(0, word_position - 1)

    print("PREVIOUS WORD:", words[word_position])

    speak(words[word_position])


def next_word():

    global word_position

    words = text.split()

    if not words:

        speak("No word available.")

        return

    if word_position == -1:
        word_position = 0
    else:
        word_position = min(len(words) - 1, word_position + 1)

    print("NEXT WORD:", words[word_position])

    speak(words[word_position])


def previous_paragraph():

    global paragraph_position

    paragraphs = get_paragraphs()

    if not paragraphs:

        speak("No paragraph available.")

        return

    if paragraph_position == -1:
        paragraph_position = len(paragraphs) - 1
    else:
        paragraph_position = max(0, paragraph_position - 1)

    print("PREVIOUS PARAGRAPH:", paragraphs[paragraph_position])

    speak(paragraphs[paragraph_position])


def next_paragraph():

    global paragraph_position

    paragraphs = get_paragraphs()

    if not paragraphs:

        speak("No paragraph available.")

        return

    if paragraph_position == -1:
        paragraph_position = 0
    else:
        paragraph_position = min(len(paragraphs) - 1, paragraph_position + 1)

    print("NEXT PARAGRAPH:", paragraphs[paragraph_position])

    speak(paragraphs[paragraph_position])


# =====================================================
# MESSAGE -> LANGUAGE -> RECIPIENT -> CONFIRM -> SEND  (shared by gestures AND keys)
# =====================================================

def begin_recipient_entry():

    """Start recipient entry (the second half of finish_message)."""

    global whatsapp_mode
    global language_mode
    global command_mode
    global recipient_name
    global recipient_confirmed
    global waiting_for_recipient_confirmation

    language_mode = False
    whatsapp_mode = True
    command_mode = False

    recipient_name = ""
    recipient_confirmed = False
    waiting_for_recipient_confirmation = False

    reset_gesture()

    speak(
        "Recipient name entry is ready. "
        "Who do you want to send this message to? "
        "Please enter the recipient name using hand gestures. "
        "Show the O K sign when the name is complete."
    )


def language_prompt():

    return (
        "Select the target language. "
        "One finger: American English. Two fingers: Tamil. "
        "Three fingers: Hindi. Four fingers: Japanese. "
        "Then make the O K sign. "
        "The current choice is " + LANGUAGES[selected_language]["label"] + "."
    )


def start_language_selection():

    global language_mode
    global whatsapp_mode
    global command_mode

    language_mode = True
    whatsapp_mode = False
    command_mode = False

    reset_gesture()

    speak(language_prompt())


def set_target_language(code, prompt_confirm=False):

    global selected_language

    selected_language = code

    print("Target language:", code)

    if prompt_confirm:
        speak(LANGUAGES[code]["label"] + " selected. Make the O K sign to confirm.")
    else:
        speak(LANGUAGES[code]["label"] + " selected.")


def choose_language_by_gesture(letter):

    code = LANGUAGE_GESTURE_CHOICES.get(letter)

    if code is None:

        speak("Show one to four fingers to choose the language.")

        return

    set_target_language(code, prompt_confirm=True)


def cancel_language_selection():

    global language_mode

    language_mode = False

    speak(
        "Language selection cancelled. You are back on the text page. "
        "Your message is still saved."
    )

    reset_gesture()


def translate_worker(message, code):

    """Background thread: the camera keeps running while the message is translated."""

    global translating_busy
    global outgoing_message
    global status_message

    translating_busy = True
    status_message = "Translating..."

    label = LANGUAGES[code]["label"]

    try:

        if code != "en-US":
            speak("Translating to " + label + ".", wait=True)

        result = translate_message(message, code)   # says "Translation failed..." itself

        if result:

            outgoing_message = result

            if code == "en-US":
                speak("American English selected. No translation is needed.", wait=True)
            else:
                speak("Message translated to " + label + ".", wait=True)

            begin_recipient_entry()

        else:

            speak(
                "Select the target language again, or show only your little finger "
                "to go back to the text page.",
                wait=True
            )

    except Exception as e:

        print("TRANSLATE WORKER ERROR:", repr(e))

        speak("Translation failed. Please try again.")

    finally:

        status_message = ""
        translating_busy = False

        reset_gesture()


def confirm_language():

    if translating_busy:
        return

    if not text.strip():

        speak("There is no message to translate. Please type your message first.")

        cancel_language_selection()

        return

    threading.Thread(
        target=translate_worker,
        args=(text.strip(), selected_language),
        daemon=True
    ).start()


def finish_message():

    """Save the typed message, then ask for the TARGET language."""

    if text.strip():

        try:

            with open(
                "AetherScript_Text.txt",
                "w",
                encoding="utf-8"
            ) as file:

                file.write(text)

            speak("Message completed and saved.")

            time.sleep(0.5)

            start_language_selection()

        except Exception as e:

            print("SAVE ERROR:", e)

            speak("Unable to save the message.")

    else:

        speak("There is no text to send. Please type your message first.")


def finish_recipient():

    """Recipient name typed -> check contacts -> ask for confirmation."""

    global recipient_name
    global waiting_for_recipient_confirmation

    if not recipient_name.strip():

        speak("Please enter a recipient name using hand gestures.")

        return

    if get_phone_number(recipient_name) is None:

        speak(
            "Recipient not found. "
            "Please enter the recipient name again using hand gestures."
        )

        recipient_name = ""

        reset_gesture()

        return

    waiting_for_recipient_confirmation = True

    speak(
        "Recipient selected: " + recipient_name.title() + ". "
        "Your message is ready to send to " + recipient_name.title() + ". "
        "Make the O K sign to send, or show only your little finger "
        "to enter the name again."
    )

    reset_gesture()


def confirm_recipient():

    """Recipient confirmed -> start the background send (sends the translated message)."""

    global recipient_confirmed
    global waiting_for_recipient_confirmation
    global whatsapp_mode
    global recipient_name
    global outgoing_message

    recipient_confirmed = True
    waiting_for_recipient_confirmation = False

    speak("Recipient confirmed.")

    try:

        with open(
            "AetherScript_Text.txt",
            "r",
            encoding="utf-8"
        ) as file:

            saved_message = file.read()

    except Exception:

        saved_message = ""

    message_to_send = outgoing_message if outgoing_message.strip() else saved_message

    if not message_to_send.strip():

        speak("There is no saved message.")

    elif whatsapp_busy:

        speak("Please wait. A message is already being sent.")

    else:

        speak("Sending message.")

        # Background thread: camera keeps running and the
        # gesture screen comes back automatically afterwards
        threading.Thread(
            target=whatsapp_send_worker,
            args=(recipient_name, message_to_send),
            daemon=True
        ).start()

    outgoing_message = ""

    # Go back to normal gesture typing mode immediately
    whatsapp_mode = False
    recipient_name = ""
    recipient_confirmed = False

    reset_gesture()


def reject_recipient():

    global recipient_name
    global waiting_for_recipient_confirmation
    global recipient_confirmed

    recipient_name = ""
    waiting_for_recipient_confirmation = False
    recipient_confirmed = False

    speak("Please enter the recipient name again using hand gestures.")

    reset_gesture()


def delete_recipient_letter():

    global recipient_name

    if len(recipient_name) > 0:

        recipient_name = recipient_name[:-1]

        speak("Letter deleted.")

    else:

        speak("The recipient name is empty.")


def cancel_recipient_entry():

    global whatsapp_mode
    global recipient_name
    global waiting_for_recipient_confirmation
    global recipient_confirmed

    whatsapp_mode = False
    recipient_name = ""
    waiting_for_recipient_confirmation = False
    recipient_confirmed = False

    speak(
        "WhatsApp mode cancelled. You are back on the text page. "
        "Your message is still saved."
    )

    reset_gesture()


# ---- Context-aware handlers for the hands-free gestures ----

def handle_done():

    if language_mode:

        confirm_language()

    elif whatsapp_mode:

        if waiting_for_recipient_confirmation:
            confirm_recipient()
        else:
            finish_recipient()

    else:

        finish_message()


def handle_back():

    if language_mode:

        cancel_language_selection()

    elif whatsapp_mode:

        if waiting_for_recipient_confirmation:
            reject_recipient()
        else:
            delete_recipient_letter()

    else:

        delete_last_letter()


def handle_space():

    global recipient_name

    if language_mode:
        return

    if whatsapp_mode:

        if (not waiting_for_recipient_confirmation
                and recipient_name
                and not recipient_name.endswith(" ")):

            recipient_name += " "

            speak("Space.")

    else:

        add_space()


def handle_newline():

    if not whatsapp_mode and not language_mode:
        add_new_paragraph()


# =====================================================
# IDLE REMINDER  (user is never left wondering what to do)
# =====================================================

def idle_reminder():

    if translating_busy:

        return

    if language_mode:

        speak(language_prompt())

    elif whatsapp_mode and waiting_for_recipient_confirmation:

        speak(
            "Waiting for your answer. Make the O K sign to send the message "
            "to " + recipient_name.title() + ", or show only your little finger "
            "to enter the name again."
        )

    elif whatsapp_mode:

        speak(
            "You are entering the recipient name. Use letter gestures. "
            "Make the O K sign when the name is complete. Show only your "
            "little finger to delete a letter."
        )

    else:

        speak(
            "You are on the text page. Use letter gestures to type your message. "
            "Make the O K sign when your message is complete."
        )


# =====================================================
# COMMAND MODE + COMMAND RUNNER
# =====================================================

def toggle_command_mode():

    global command_mode

    command_mode = not command_mode

    stop_all_speech()

    speak("Command mode on." if command_mode else "Typing mode on.")


def run_command(name):

    print("COMMAND:", name)

    if name == "CMD_GUIDE_START":
        start_guide()

    elif name == "CMD_GUIDE_STOP":
        stop_guide()

    elif name == "CMD_TOGGLE_MODE":
        toggle_command_mode()

    elif name == "CMD_PREV_WORD":
        stop_all_speech()
        previous_word()

    elif name == "CMD_NEXT_WORD":
        stop_all_speech()
        next_word()

    elif name == "CMD_PREV_PARA":
        stop_all_speech()
        previous_paragraph()

    elif name == "CMD_NEXT_PARA":
        stop_all_speech()
        next_paragraph()

    elif name == "CMD_READ_ALL":
        stop_all_speech()
        read_full_text()

    elif name == "CMD_DELETE_LETTER":
        delete_last_letter()

    elif name == "CMD_DELETE_WORD":
        delete_last_word()

    elif name == "CMD_DELETE_PARA":
        delete_last_paragraph()

    elif name == "CMD_VOLUME_UP":
        change_system_volume(0.1)

    elif name == "CMD_VOLUME_DOWN":
        change_system_volume(-0.1)

    # hands-free gestures
    elif name == "CMD_DONE":
        handle_done()

    elif name == "CMD_BACK":
        handle_back()

    elif name == "CMD_SPACE":
        handle_space()

    elif name == "CMD_NEWLINE":
        handle_newline()

    elif name == "CMD_CANCEL":

        if whatsapp_mode:
            cancel_recipient_entry()

        elif language_mode:
            cancel_language_selection()


# run:  python aetherscript_ai.py --tts-test
if "--tts-test" in sys.argv:

    run_tts_selftest()

    cap.release()

    raise SystemExit


# =====================================================
# START THE HANDS-FREE WORKFLOW
# =====================================================

if AUTO_START_WHATSAPP:

    threading.Thread(target=startup_worker, daemon=True).start()

else:

    speak(
        "Welcome to AetherScript AI. Text page is ready. "
        "You can type your message using hand gestures."
    )


# =====================================================
# MAIN LOOP
# =====================================================

while True:

    success, frame = cap.read()

    if not success:
        break

    frame = cv2.flip(frame, 1)

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    results = hands.process(rgb)

    gesture = ""

    left_count = None
    right_count = None

    left_thumb = False
    right_thumb = False

    left_non_thumb = None
    right_non_thumb = None

    hand_infos = []

    # =================================================
    # HAND DETECTION
    # =================================================

    if results.multi_hand_landmarks:

        for i, hand in enumerate(results.multi_hand_landmarks):

            mp_draw.draw_landmarks(
                frame,
                hand,
                mp_hands.HAND_CONNECTIONS
            )

            handedness = (
                results.multi_handedness[i].classification[0].label
            )

            states = finger_states(hand, handedness)

            finger_count = sum(states)
            non_thumb = sum(states[1:])
            thumb_only = is_thumb_only(states)

            hand_infos.append({
                "label": handedness,
                "states": states
            })

            if handedness == "Left":

                left_count = finger_count
                left_thumb = thumb_only
                left_non_thumb = non_thumb

            else:

                right_count = finger_count
                right_thumb = thumb_only
                right_non_thumb = non_thumb

    # =================================================
    # DECIDE GESTURE  (special poses > command mode > letters)
    # =================================================

    special = detect_special_pose(hand_infos)

    if special:

        gesture = special

    elif command_mode and not whatsapp_mode and not language_mode:

        gesture = detect_command_gesture(left_count, right_count)

    else:

        gesture = detect_letter(
            left_count,
            right_count,
            left_thumb,
            right_thumb,
            left_non_thumb,
            right_non_thumb
        )

    # while WhatsApp is opening / reading / sending, ignore gestures
    # (except "stop guide") so nothing is typed by accident.
    if (startup_busy or whatsapp_busy or translating_busy) and gesture != "CMD_GUIDE_STOP":
        gesture = ""

    if gesture != "":
        last_activity_time = time.time()

    # =================================================
    # GESTURE STABILITY
    # =================================================

    if gesture != "":

        if gesture != current_gesture:

            current_gesture = gesture
            gesture_start_time = time.time()
            last_added_gesture = ""

        else:

            elapsed = time.time() - gesture_start_time

            is_command = gesture.startswith("CMD_")

            if is_command:
                hold = COMMAND_HOLD.get(gesture, DEFAULT_COMMAND_HOLD)
            else:
                hold = HOLD_TIME

            if elapsed >= hold:

                # ---------------- COMMANDS ----------------

                if is_command:

                    if gesture not in NO_REPEAT or gesture != last_added_gesture:

                        run_command(gesture)

                        if gesture in NO_REPEAT:
                            last_added_gesture = gesture

                        gesture_start_time = time.time()

                # ---------------- LETTERS -----------------

                elif gesture != last_added_gesture:

                    if language_mode:

                        choose_language_by_gesture(gesture)

                    elif not whatsapp_mode:

                        text += gesture
                        current_word += gesture
                        speak(gesture)

                        reset_reading_positions()

                    else:

                        if not waiting_for_recipient_confirmation:

                            recipient_name += gesture

                            print("Recipient:", recipient_name)

                            speak(gesture)

                    last_added_gesture = gesture

                    gesture_start_time = time.time()

    else:

        current_gesture = ""
        gesture_start_time = 0
        last_added_gesture = ""

    # =================================================
    # IDLE REMINDER (keeps telling the user what to do next)
    # =================================================

    if (
        not startup_busy
        and not whatsapp_busy
        and not guide_is_playing
        and not speaking_now
        and speech_queue.empty()
        and time.time() - last_activity_time > IDLE_REMINDER_SECONDS
    ):

        idle_reminder()

    # =================================================
    # DISPLAY GESTURE
    # =================================================

    if gesture != "":

        label = gesture.replace("CMD_", "").replace("_", " ")

        cv2.putText(
            frame,
            "GESTURE: " + label,
            (30, 70),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.2 if gesture.startswith("CMD_") else 1.5,
            (0, 255, 0),
            3
        )

    else:

        cv2.putText(
            frame,
            "Show A - Z gesture",
            (30, 70),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (255, 255, 255),
            2
        )

    if command_mode:

        cv2.putText(
            frame,
            "COMMAND MODE",
            (900, 70),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (0, 165, 255),
            3
        )

    if guide_is_playing:

        cv2.putText(
            frame,
            "GUIDE PLAYING - Index+Pinky to stop",
            (30, 245),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 255, 255),
            2
        )

    if status_message:

        cv2.putText(
            frame,
            status_message,
            (30, 285),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.9,
            (0, 255, 255),
            2
        )

    if language_mode:

        cv2.putText(
            frame,
            "SELECT LANGUAGE: " + LANGUAGES[selected_language]["label"] + "  (OK sign = confirm)",
            (30, 100),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 255),
            2
        )

    # =================================================
    # TEXT BOX
    # =================================================

    cv2.rectangle(frame, (20, 110), (1260, 200), (0, 0, 0), -1)

    if not whatsapp_mode:

        lines = text.split("\n")

        display_lines = lines[-2:]

        y_position = 150

        for line in display_lines:

            prefix = "TEXT: " if y_position == 150 else "      "

            cv2.putText(
                frame,
                prefix + line,
                (40, y_position),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.3,
                (255, 255, 255),
                3
            )

            y_position += 40

    else:

        cv2.putText(
            frame,
            "RECIPIENT: " + recipient_name,
            (40, 165),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.3,
            (255, 255, 255),
            3
        )

    # =================================================
    # INSTRUCTIONS
    # =================================================

    def put_line(msg, x, y, scale=0.58):

        cv2.putText(
            frame,
            msg,
            (x, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            scale,
            (255, 255, 255),
            2
        )

    if command_mode:

        put_line("1 finger: Prev Word    2: Next Word", 30, 610)
        put_line("3 fingers: Prev Para   4: Next Para", 30, 638)
        put_line("5 fingers: Read Everything", 30, 666)
        put_line("Left Fist + Right 1: Delete Letter  2: Delete Word  3: Delete Para", 30, 694, 0.52)
        put_line("Left Fist + Right 4: Volume Up  5: Volume Down", 640, 666, 0.52)
        put_line("Both hands Index+Pinky: Exit Command Mode", 640, 638, 0.52)

    else:

        put_line("A-E: One Hand 1-5", 30, 610)
        put_line("F-J: Left Fist + Right 1-5", 30, 638)
        put_line("K-O: Left 1-5 + Right Fist", 30, 666)
        put_line("P-T: Both Hands Same 1-5", 30, 694)
        put_line("U-X: Thumb + 1-4 | Y: Thumb + 5 | Z: Both Fists", 500, 610, 0.53)
        put_line("Guide START: Thumb + Pinky (hold)", 500, 638, 0.53)
        put_line("Guide STOP: Index + Pinky (one hand)", 500, 666, 0.53)
        put_line("Command Mode: Index + Pinky on BOTH hands", 500, 694, 0.53)

    # gesture hints
    put_line("DONE/YES: OK sign (1 hand)", 980, 610, 0.45)
    put_line("SPACE: Index+Middle+Pinky", 980, 638, 0.45)
    put_line("BACK/NO: Pinky only", 980, 666, 0.45)
    put_line("NEW PARA: OK sign (both)", 980, 694, 0.45)
    put_line("LANG: 1 US 2 Tamil 3 Hindi 4 Japan", 980, 582, 0.45)

    # =================================================
    # SHOW
    # =================================================

    cv2.imshow(WINDOW_NAME, frame)

    if request_front:

        request_front = False

        bring_camera_window_to_front()

    # =================================================
    # KEYBOARD  (developer / emergency backup - not needed for normal use)
    # =================================================

    key = cv2.waitKey(1) & 0xFF

    # ---------------- GLOBAL KEYS ----------------

    if key in (ord('1'), ord('2'), ord('3'), ord('4')):

        set_target_language(
            {ord('1'): "en-US", ord('2'): "ta-IN", ord('3'): "hi-IN", ord('4'): "ja-JP"}[key]
        )

    elif key in (ord('+'), ord('=')):

        change_system_volume(0.1)

    elif key in (ord('-'), ord('_')):

        change_system_volume(-0.1)

    elif key == ord('g'):

        start_guide()

    elif key == ord('x'):

        stop_guide()

    elif key == ord('m') and not whatsapp_mode and not language_mode:

        toggle_command_mode()

    # =================================================
    # TARGET LANGUAGE MODE  (keyboard backup)
    # =================================================

    elif language_mode:

        # ENTER = CONFIRM LANGUAGE
        if key == 13:

            confirm_language()

        # C / B = BACK TO TEXT PAGE
        elif key in (ord("c"), ord("b")):

            cancel_language_selection()

        # Q = QUIT
        elif key == ord("q"):

            break

    # =================================================
    # WHATSAPP MODE
    # =================================================

    elif whatsapp_mode:

        # ENTER = FINISH RECIPIENT
        if key == 13:

            finish_recipient()

        # Y = CONFIRM
        elif key == ord("y") and waiting_for_recipient_confirmation:

            confirm_recipient()

        # N = ENTER AGAIN
        elif key == ord("n") and waiting_for_recipient_confirmation:

            reject_recipient()

        # B = DELETE RECIPIENT LETTER
        elif key == ord("b") and not waiting_for_recipient_confirmation:

            if len(recipient_name) > 0:
                recipient_name = recipient_name[:-1]

        # C = CANCEL  (back to gesture page)
        elif key == ord("c"):

            cancel_recipient_entry()

        # Q = QUIT
        elif key == ord("q"):

            break

    # =================================================
    # NORMAL MODE
    # =================================================

    else:

        # ENTER = NEW PARAGRAPH
        if key == 13:

            text += "\n"

            current_word = ""

            reset_gesture()
            reset_reading_positions()

            print("NEW PARAGRAPH")

        # SPACE
        elif key == 32:

            text += " "

            if current_word.strip():

                print("WORD COMPLETED:", current_word)

                speak(current_word)

            current_word = ""

            reset_gesture()
            reset_reading_positions()

            print("SPACE ADDED")

        # B = DELETE LAST LETTER
        elif key == ord("b"):

            delete_last_letter()

        # C = DELETE EVERYTHING
        elif key == ord("c"):

            text = ""
            current_word = ""

            reset_gesture()
            reset_reading_positions()

            print("EVERYTHING DELETED")

            speak("Everything deleted.")

        # L = READ LAST LETTER
        elif key == ord("l"):

            read_last_letter()

        # W = READ LAST WORD
        elif key == ord("w"):

            read_last_word()

        # R = READ LAST PARAGRAPH
        elif key == ord("r"):

            read_last_paragraph()

        # P / E = READ EVERYTHING
        elif key in (ord("p"), ord("e")):

            read_full_text()

        # J = PREVIOUS WORD
        elif key == ord("j"):

            previous_word()

        # K = NEXT WORD
        elif key == ord("k"):

            next_word()

        # I = PREVIOUS PARAGRAPH
        elif key == ord("i"):

            previous_paragraph()

        # O = NEXT PARAGRAPH
        elif key == ord("o"):

            next_paragraph()

        # U = DELETE LAST WORD
        elif key == ord("u"):

            delete_last_word()

        # V = DELETE LAST PARAGRAPH
        elif key == ord("v"):

            delete_last_paragraph()

        # S = SAVE + WHATSAPP
        elif key == ord("s"):

            finish_message()

        # Q = QUIT
        elif key == ord("q"):

            break


# =====================================================
# CLOSE CAMERA
# =====================================================

stop_all_speech()

cap.release()

cv2.destroyAllWindows()


# =====================================================
# CLOSE WHATSAPP
# =====================================================

if whatsapp_driver is not None:

    try:
        whatsapp_driver.quit()
    except Exception:
        pass
        