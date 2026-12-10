"""
aether_framework.py  -  AetherScript AI multi-application framework
====================================================================

Small, dependency-free building blocks used by every application module
(WhatsApp, Gmail, LinkedIn, Calendar, Drive, ...):

    AppContext      services handed to every module (speak, translate, ...)
    AppModule       base class: one application = one module
    Session         "what the gestures mean right now"
    MenuSession     gesture-navigated list      (1 finger = previous, 2 = next, OK = select)
    TextInputSession gesture typing into a field (letters, space, back, OK = done)
    ModuleManager   registry + central menu + FAILURE ISOLATION

FAILURE ISOLATION
    Every call into a module (enter, gesture handler, background job) goes
    through ModuleManager.safe() / run_background().  If a module raises, the
    error is printed, the user hears "<module> ran into a problem", and the
    app returns to the main menu.  The camera loop never sees the exception.
"""

import re
import threading
import traceback


# =====================================================
# SMALL TEXT HELPERS (shared by modules)
# =====================================================

def sentence_case(text):
    """Gesture typing produces ALL CAPS. Turns 'HELLO. I AM HERE' into 'Hello. I am here'.
    Text that already has lower-case letters is left alone."""

    if not text or not text.isupper():
        return text

    text = text.lower()
    text = re.sub(r"(^|[.!?]\s+|\n\s*)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
    text = re.sub(r"\bi\b", "I", text)

    return text


def chunk_text(text, size=400):
    """Splits long text into speakable pieces at paragraph / sentence ends.
    Nothing is dropped - this only makes speech easier to interrupt."""

    chunks = []

    for paragraph in re.split(r"\n", text or ""):

        paragraph = paragraph.strip()

        while len(paragraph) > size:

            cut = max(
                paragraph.rfind(". ", 0, size),
                paragraph.rfind("? ", 0, size),
                paragraph.rfind("! ", 0, size),
                paragraph.rfind(", ", 0, size),
                paragraph.rfind(" ", 0, size),
            )

            if cut <= 0:
                cut = size - 1

            chunks.append(paragraph[:cut + 1].strip())
            paragraph = paragraph[cut + 1:].strip()

        if paragraph:
            chunks.append(paragraph)

    return [c for c in chunks if c]


def plural(count, singular, plural_form=None):

    if count == 1:
        return "1 " + singular

    return str(count) + " " + (plural_form or singular + "s")


# =====================================================
# CONTEXT
# =====================================================

class AppContext:
    """Everything a module may use from the main program. Required services:
    speak, speak_multilingual, stop_all_speech, translate_message,
    LANGUAGES, LANGUAGE_ORDER."""

    def __init__(self, **services):

        self.base_dir = "."
        self.bring_to_front = lambda: None
        self.reset_gesture = lambda: None
        self.speech_idle = lambda: True
        self.speech_generation = lambda: 0

        self.__dict__.update(services)


# =====================================================
# MODULE BASE CLASS
# =====================================================

class AppModule:
    """One application. Subclass it, set key/title, override enter()."""

    key = "module"
    title = "Module"

    def __init__(self, ctx):

        self.ctx = ctx
        self.manager = None      # set by ModuleManager.register()

    def is_available(self):
        """Return (True, "") or (False, "spoken reason")."""
        return True, ""

    def enter(self):
        """The user selected this module. Set a session or start a job."""
        raise NotImplementedError

    def exit(self):
        """The user left this module (called on the way to the main menu)."""

    def on_shutdown(self):
        """The program is closing."""


# =====================================================
# SESSIONS
# =====================================================

class Session:
    """Decides what gestures mean. Handlers must be quick:
    slow work belongs in manager.run_background()."""

    title = "AetherScript AI"
    accepts_text = False

    def __init__(self):
        self.manager = None

    @property
    def ctx(self):
        return self.manager.ctx

    def on_enter(self): pass
    def on_letter(self, letter): pass
    def on_done(self): pass
    def on_space(self): pass
    def on_newline(self): pass

    def on_back(self):
        self.manager.go_home()

    def on_cancel(self):
        self.manager.go_home()

    def reminder(self): pass

    def view(self):
        """What the camera window shows: dict(title, text, items, hints)."""
        return {"title": self.title, "text": "", "items": [], "hints": []}


_FINGER_WORDS = ["one finger", "two fingers", "three fingers", "four fingers", "five fingers"]


class MenuSession(Session):
    """items = [(key, label), ...].  on_select(key) is called on OK.

    Navigation mode (default):  A/1 finger = previous, B/2 = next, C/3 = repeat.
    Direct mode (<= 5 items):   1..n fingers pick item 1..n, OK confirms."""

    def __init__(self, title, items, on_select, on_back=None, on_cancel=None,
                 direct=False, intro="", start_index=0, say_selected=True):

        super().__init__()

        self.title = title
        self.items = list(items)
        self.on_select = on_select
        self._on_back = on_back
        self._on_cancel = on_cancel
        self.direct = bool(direct) and 1 <= len(self.items) <= 5
        self.intro = intro
        self.say_selected = say_selected
        self.index = start_index if 0 <= start_index < len(self.items) else 0

    def _label(self):
        return self.items[self.index][1]

    def _announce(self):

        if self.direct:
            self.ctx.speak(self._label() + ".")
        else:
            self.ctx.speak("%s. %d of %d." % (self._label(), self.index + 1, len(self.items)))

    def _controls(self):

        if self.direct:
            return ("Show one to %d fingers to choose. Then make the O K sign to confirm."
                    % len(self.items))

        return ("One finger for previous, two fingers for next, three fingers to hear the "
                "current choice again. Make the O K sign to select.")

    def on_enter(self):

        if not self.items:
            self.ctx.speak(self.title + ". Nothing is available here.")
            return

        speech = self.title + "."

        if self.intro:
            speech += " " + self.intro

        self.ctx.speak(speech)

        if self.direct:

            options = ". ".join(
                "%s: %s" % (_FINGER_WORDS[i].capitalize(), label)
                for i, (_, label) in enumerate(self.items)
            )

            self.ctx.speak(options + ". Then make the O K sign to confirm.")

        else:
            self._announce()

    def on_letter(self, letter):

        if not self.items:
            return

        if self.direct:

            number = ord(letter) - ord("A")

            if 0 <= number < len(self.items):

                self.index = number
                self.ctx.stop_all_speech()
                self.ctx.speak(self._label() + " selected. Make the O K sign to confirm.")

            else:
                self.ctx.speak("Show one to %d fingers to choose." % len(self.items))

            return

        if letter == "A":
            self.index = (self.index - 1) % len(self.items)
            self.ctx.stop_all_speech()
            self._announce()

        elif letter == "B":
            self.index = (self.index + 1) % len(self.items)
            self.ctx.stop_all_speech()
            self._announce()

        elif letter == "C":
            self.ctx.stop_all_speech()
            self._announce()

        else:
            self.ctx.speak(self._controls())

    def on_done(self):

        if not self.items:
            return

        key, label = self.items[self.index]

        self.ctx.stop_all_speech()

        if self.say_selected and not self.direct:
            self.ctx.speak(label + " selected.")

        self.on_select(key)

    def on_back(self):

        if self._on_back:
            self._on_back()
        else:
            self.manager.go_home()

    def on_cancel(self):

        if self._on_cancel:
            self._on_cancel()
        else:
            self.manager.go_home()

    def reminder(self):

        if self.items:
            self.ctx.speak(self._label() + ". " + self._controls())

    def view(self):

        if self.direct:
            hints = ["1-%d fingers: choose   OK sign: confirm" % len(self.items)]
        else:
            hints = ["1 finger: Previous   2 fingers: Next   3 fingers: Repeat",
                     "OK sign: Select"]

        hints.append("Little finger only: Back   Both little fingers: Main menu")

        return {
            "title": self.title,
            "text": "",
            "items": [(label, i == self.index) for i, (_, label) in enumerate(self.items)],
            "hints": hints,
        }


class TextInputSession(Session):
    """Gesture typing into one field. on_submit(text) is called on OK."""

    accepts_text = True

    def __init__(self, title, prompt, on_submit, on_cancel=None,
                 multiline=False, allow_empty=False, reminder=None):

        super().__init__()

        self.title = title
        self.prompt = prompt
        self.on_submit = on_submit
        self._on_cancel = on_cancel
        self.multiline = multiline
        self.allow_empty = allow_empty
        self._reminder = reminder
        self.buffer = ""

    def on_enter(self):
        self.ctx.speak(self.prompt)

    def on_letter(self, letter):

        self.buffer += letter
        self.ctx.speak(letter)

    def on_space(self):

        if not self.buffer or self.buffer.endswith((" ", "\n")):
            return

        words = self.buffer.split()

        if words:
            self.ctx.speak(words[-1])

        self.buffer += " "

    def on_newline(self):

        if self.multiline:
            self.buffer += "\n"
            self.ctx.speak("New paragraph.")
        else:
            self.ctx.speak("This entry has only one line. Make the O K sign when it is complete.")

    def on_back(self):

        if self.buffer:
            self.buffer = self.buffer[:-1]
            self.ctx.speak("Letter deleted.")
        else:
            self.ctx.speak("Nothing to delete.")

    def on_done(self):

        text = self.buffer.strip()

        if not text and not self.allow_empty:
            self.ctx.speak("Nothing has been typed yet. Use letter gestures, then make the O K sign.")
            return

        self.on_submit(text)

    def on_cancel(self):

        if self._on_cancel:
            self.ctx.speak("Cancelled.")
            self._on_cancel()
        else:
            self.manager.go_home()

    def reminder(self):

        self.ctx.speak(
            self._reminder or
            "Continue typing with letter gestures. Make the O K sign when finished. "
            "Show only your little finger to delete a letter."
        )

    def view(self):

        shown = self.buffer.split("\n")[-1][-38:]

        hints = ["Letters: gestures   Space: index+middle+little finger",
                 "Little finger only: delete   OK sign: finished"]

        if self.multiline:
            hints.append("OK sign with BOTH hands: new paragraph")

        hints.append("Both little fingers: cancel")

        return {"title": self.title, "text": shown, "items": [], "hints": hints}


def make_language_session(ctx, title, on_choice, on_cancel=None):
    """Target-language chooser (same finger choices as the original program)."""

    items = [(code, ctx.LANGUAGES[code]["label"]) for code in ctx.LANGUAGE_ORDER]

    return MenuSession(
        title, items, on_choice,
        on_back=on_cancel, on_cancel=on_cancel,
        direct=True, intro="Select the target language."
    )


# =====================================================
# MANAGER
# =====================================================

class ModuleManager:

    def __init__(self, ctx):

        self.ctx = ctx
        self.modules = []
        self.active = None
        self.session = None
        self.status_text = ""

        self._busy = 0
        self._lock = threading.Lock()
        self._epoch = 0
        self._recovering = False
        self._last_menu_key = None
        self._menu_visits = 0

    # ---------- registry ----------

    def register(self, module):

        module.manager = self
        self.modules.append(module)

    def find(self, key):

        for module in self.modules:
            if module.key == key:
                return module

        return None

    # ---------- state ----------

    @property
    def busy(self):
        return self._busy > 0

    def token(self):
        """Changes whenever the user goes home; stale background jobs use it to stand down."""
        return self._epoch

    # ---------- failure isolation ----------

    def safe(self, label, fn, *args):

        try:
            return fn(*args)

        except Exception:

            traceback.print_exc()
            self._recover(label)

    def _recover(self, label):

        if self._recovering:

            # the recovery itself failed: fall back to the plain (original) text page
            self.session = None
            self.active = None

            return

        self._recovering = True

        try:

            try:
                self.ctx.speak(label + " ran into a problem. Returning to the main menu.")
            except Exception:
                pass

            self.go_home(stop_speech=False)

        except Exception:

            traceback.print_exc()
            self.session = None
            self.active = None

        finally:

            self._recovering = False

    def run_background(self, label, fn, *args, status=None):
        """Runs fn(token, *args) in a thread. Gestures are ignored while it runs."""

        token = self._epoch

        def runner():

            with self._lock:
                self._busy += 1

            self.status_text = status or label

            try:
                fn(token, *args)

            except Exception:

                traceback.print_exc()
                self._recover(label)

            finally:

                with self._lock:
                    self._busy -= 1
                    idle = self._busy == 0

                if idle:
                    self.status_text = ""

                try:
                    self.ctx.reset_gesture()
                except Exception:
                    pass

        threading.Thread(target=runner, daemon=True).start()

    # ---------- sessions ----------

    def set_session(self, session, token=None):
        """Makes `session` current. Returns False if the user already left (stale token)."""

        if token is not None and token != self._epoch:
            return False

        session.manager = self
        self.session = session

        self.safe(session.title, session.on_enter)

        return True

    def session_event(self, name, arg=None):

        session = self.session

        if session is None:
            return

        handlers = {
            "letter": session.on_letter,
            "done": session.on_done,
            "back": session.on_back,
            "space": session.on_space,
            "newline": session.on_newline,
            "cancel": session.on_cancel,
            "reminder": session.reminder,
        }

        handler = handlers.get(name)

        if handler is None:
            return

        if name == "letter":
            self.safe(session.title, handler, arg)
        else:
            self.safe(session.title, handler)

    def handle_key(self, key):
        """Emergency / developer keyboard backup while a session is active.
        Returns "quit" when the program should close."""

        session = self.session

        if session is None:
            return True

        if key == 27:
            self.session_event("cancel")

        elif key == 13:
            self.session_event("done")

        elif key == 8:
            self.session_event("back")

        elif key == 32:
            self.session_event("space")

        elif session.accepts_text and (65 <= key <= 90 or 97 <= key <= 122):
            self.session_event("letter", chr(key).upper())

        elif key in (ord("q"), ord("Q")):
            return "quit"

        elif key in (ord("h"), ord("H")):
            self.go_home()

        elif key in range(ord("a"), ord("f")):
            self.session_event("letter", chr(key).upper())

        return True

    # ---------- navigation ----------

    def go_home(self, stop_speech=True):

        self._epoch += 1

        if stop_speech:
            self.ctx.stop_all_speech()

        module, self.active = self.active, None

        if module is not None:

            self._last_menu_key = module.key

            try:
                module.exit()
            except Exception:
                traceback.print_exc()

        self.status_text = ""

        self.set_session(self._main_menu())

    def activate(self, module):

        try:
            available, reason = module.is_available()
        except Exception:
            traceback.print_exc()
            available, reason = False, module.title + " is not available."

        if not available:

            self.ctx.speak(reason or (module.title + " is not available."))

            return

        self._epoch += 1

        self.active = module
        self.session = None

        self.safe(module.title, module.enter)

    def _select_module(self, key):

        module = self.find(key)

        if module is not None:
            self.activate(module)

    def _main_menu(self):

        items = [(m.key, m.title) for m in self.modules]

        start = 0

        for i, (key, _) in enumerate(items):
            if key == self._last_menu_key:
                start = i

        self._menu_visits += 1

        intro = ""

        if self._menu_visits == 1:
            intro = ("Use one finger for previous and two fingers for next. "
                     "Make the O K sign to select.")

        def help_back():
            self.ctx.speak("This is the main menu. One finger for previous, two fingers for next, "
                           "then the O K sign to select.")

        return MenuSession(
            "Main menu", items, self._select_module,
            on_back=help_back, on_cancel=help_back,
            intro=intro, start_index=start
        )

    def start(self):
        """Welcome message, then the main menu."""

        def welcome(token):

            self.ctx.speak("Welcome to AetherScript AI.", wait=True)
            self.ctx.speak("Communication and productivity assistant is ready.", wait=True)

            self.go_home(stop_speech=False)

        self.run_background("Start up", welcome, status="Starting...")

    def shutdown(self):

        for module in self.modules:

            try:
                module.on_shutdown()
            except Exception:
                traceback.print_exc()

    # ---------- drawing (OpenCV passed in so this file needs no cv2) ----------

    def draw(self, frame, cv2):

        font = cv2.FONT_HERSHEY_SIMPLEX
        height, width = frame.shape[:2]

        if self.status_text:
            cv2.putText(frame, self.status_text, (30, 320), font, 0.9, (0, 255, 255), 2)

        session = self.session

        if session is None:
            return

        try:
            view = session.view()
        except Exception:
            return

        # header box (replaces the WhatsApp text box while a session is active)
        cv2.rectangle(frame, (20, 110), (width - 20, 200), (0, 0, 0), -1)
        cv2.putText(frame, view["title"].upper()[:52], (40, 148), font, 1.0, (0, 255, 255), 2)

        if view["text"]:
            cv2.putText(frame, view["text"], (40, 188), font, 1.0, (255, 255, 255), 2)

        # list of choices
        y = 345

        for label, selected in view["items"][:9]:

            color = (0, 255, 0) if selected else (255, 255, 255)
            marker = "> " if selected else "  "

            cv2.putText(frame, marker + label[:60], (60, y), font, 0.8, color, 2)

            y += 30

        # hint area (replaces the typing hints)
        cv2.rectangle(frame, (0, 585), (width, height), (0, 0, 0), -1)

        y = 615

        for line in view["hints"][:4]:

            cv2.putText(frame, line, (30, y), font, 0.6, (255, 255, 255), 2)

            y += 28