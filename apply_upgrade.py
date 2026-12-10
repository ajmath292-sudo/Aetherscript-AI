"""
apply_upgrade.py - adds the multi-application menu to aetherscript_ai.py

    python apply_upgrade.py                      (patches aetherscript_ai.py in this folder)
    python apply_upgrade.py path\\to\\your_file.py

SAFETY
  * Nothing is deleted or rewritten: every edit INSERTS code next to an anchor
    taken from your file (or renames one function, see edit 2).
  * Each anchor must match EXACTLY ONCE, otherwise nothing is written.
  * The result must compile, otherwise nothing is written.
  * A backup  <file>.bak_before_multiapp  is created first.
  * Set MULTI_APP_MODE = False in the file to get your original WhatsApp-only
    start-up back at any time.
"""

import os
import re
import shutil
import sys


def flex(anchor):
    """Anchor matching that ignores differences in spaces / blank lines."""
    return re.compile(r"\s+".join(re.escape(part) for part in anchor.split()))


EDITS = []


def edit(kind, anchor, text, label):
    EDITS.append((kind, flex(anchor), text, label))


# ---------------------------------------------------------------- 1. settings
edit("after",
     'IDLE_REMINDER_SECONDS = 30 # repeat "what to do next" after this much silence',
     '''

# ---- NEW: multi-application assistant ----
MULTI_APP_MODE = True         # True = central menu (WhatsApp, Gmail, ...). False = your original WhatsApp-only start-up
manager = None                # the module manager (created below; None = framework not available)
startup_from_menu = False     # True when WhatsApp was opened from the menu (skips the second "Welcome")''',
     "settings + globals")

# ---------------------------------------------------------------- 2. special poses
edit("replace",
     "def detect_special_pose(infos):",
     "def _original_detect_special_pose(infos):",
     "rename original pose detector")

edit("before",
     "def detect_command_gesture(lc, rc):",
     '''def detect_special_pose(infos):

    """NEW wrapper. Inside a menu / entry session the same poses are used as before
    (OK = done, little finger = back, ...), and BOTH little fingers always mean
    'cancel / back to the main menu'.  Without a session the original logic runs."""

    in_session = manager is not None and manager.session is not None

    if in_session:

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

        elif len(infos) == 2:

            if is_pinky_only(infos[0]["states"]) and is_pinky_only(infos[1]["states"]):
                return "CMD_CANCEL"

            if is_ok_pose(infos[0]["states"]) and is_ok_pose(infos[1]["states"]):
                return "CMD_NEWLINE"

        return ""

    pose = _original_detect_special_pose(infos)

    if pose:
        return pose

    # NEW: on the WhatsApp text page, both little fingers = back to the main menu
    if (manager is not None and len(infos) == 2
            and is_pinky_only(infos[0]["states"]) and is_pinky_only(infos[1]["states"])):
        return "CMD_CANCEL"

    return ""


''',
     "pose detector wrapper")

# ---------------------------------------------------------------- 3. handlers route to sessions
for name, event in (("handle_done", "done"), ("handle_back", "back"),
                    ("handle_space", "space"), ("handle_newline", "newline")):
    edit("after",
         "def %s():" % name,
         '''

    if manager is not None and manager.session is not None:
        manager.session_event("%s")
        return''' % event,
         name + " -> session")

edit("after",
     'print("COMMAND:", name)',
     '''

    if manager is not None and name == "CMD_CANCEL" and manager.session is not None:
        manager.session_event("cancel")
        return''',
     "CMD_CANCEL -> session")

edit("after",
     "elif language_mode: cancel_language_selection()",
     '''

        elif manager is not None:
            manager.go_home()''',
     "CMD_CANCEL on text page -> main menu")

edit("after",
     "def idle_reminder():",
     '''

    if manager is not None and manager.session is not None:
        manager.session_event("reminder")
        return''',
     "idle reminder -> session")

# ---------------------------------------------------------------- 4. main loop
edit("replace",
     'if (startup_busy or whatsapp_busy or translating_busy) and gesture != "CMD_GUIDE_STOP":',
     'if (startup_busy or whatsapp_busy or translating_busy\n            or (manager is not None and manager.busy)) and gesture != "CMD_GUIDE_STOP":',
     "ignore gestures while a module is busy")

edit("replace",
     "elif command_mode and not whatsapp_mode and not language_mode:",
     "elif (command_mode and not whatsapp_mode and not language_mode\n          and not (manager is not None and manager.session is not None)):",
     "no command mode inside sessions")

edit("replace",
     "if language_mode: choose_language_by_gesture(gesture)",
     '''if manager is not None and manager.session is not None:

                        manager.session_event("letter", gesture)

                    elif language_mode:

                        choose_language_by_gesture(gesture)''',
     "letters -> session")

edit("after",
     "and not guide_is_playing",
     "\n        and not (manager is not None and manager.busy)",
     "no idle reminder while busy")

edit("before",
     "cv2.imshow(WINDOW_NAME, frame)",
     '''if manager is not None:
        manager.draw(frame, cv2)

    ''',
     "draw session")

edit("after",
     "key = cv2.waitKey(1) & 0xFF",
     '''

    # NEW: emergency keyboard backup for the menu / entry sessions
    if manager is not None and key != 255:

        if manager.session is not None:

            if manager.handle_key(key) == "quit":
                break

            key = 255

        elif key == 27:       # ESC on the WhatsApp text page = back to the main menu

            manager.go_home()

            key = 255''',
     "keyboard backup")

edit("after",
     "cv2.destroyAllWindows()",
     '''

if manager is not None:
    manager.shutdown()''',
     "shutdown")

# ---------------------------------------------------------------- 5. startup
edit("replace",
     'speak("Welcome to AetherScript AI. WhatsApp is opening.", wait=True)',
     '''speak(
            "WhatsApp is opening." if startup_from_menu
            else "Welcome to AetherScript AI. WhatsApp is opening.",
            wait=True
        )''',
     "WhatsApp greeting")

edit("replace",
     "if AUTO_START_WHATSAPP: threading.Thread(target=startup_worker, daemon=True).start()",
     '''if manager is not None and MULTI_APP_MODE:

    manager.start()

elif AUTO_START_WHATSAPP:

    threading.Thread(target=startup_worker, daemon=True).start()''',
     "start-up choice")

# ---------------------------------------------------------------- 6. the module registry block
REGISTRY_BLOCK = '''# =====================================================
# NEW: MULTI-APPLICATION ASSISTANT  (central menu + application modules)
# Every module is optional. If a module cannot be loaded, or crashes later,
# the others (and the original WhatsApp flow) keep working.
# =====================================================

def whatsapp_notification():

    if whatsapp_driver is None:
        return "WhatsApp is not open yet. Choose WhatsApp from the menu to check your chats."

    if startup_busy or whatsapp_busy:
        return "WhatsApp is busy right now."

    count = unread_count_from_title(whatsapp_driver)

    if count:
        return "WhatsApp is showing " + str(count) + " unread notifications."

    return "WhatsApp shows no unread notifications."


def _request_front():

    global request_front

    request_front = True


try:

    from aether_framework import AppContext, AppModule, ModuleManager
    from aether_builtin_modules import (
        PlaceholderModule, NotificationsModule, TranslationModule, SettingsModule, HelpModule
    )

    _ctx = AppContext(
        base_dir=os.getcwd(),
        speak=speak,
        speak_multilingual=speak_multilingual,
        stop_all_speech=stop_all_speech,
        translate_message=translate_message,
        LANGUAGES=LANGUAGES,
        LANGUAGE_ORDER=LANGUAGE_ORDER,
        change_system_volume=change_system_volume,
        start_guide=start_guide,
        reset_gesture=reset_gesture,
        bring_to_front=_request_front,
        speech_idle=lambda: (not speaking_now) and speech_queue.empty(),
        speech_generation=lambda: speech_generation,
    )

    class WhatsAppModule(AppModule):

        """Your existing WhatsApp code, unchanged. Selecting it opens WhatsApp Web, reads ALL
        unread messages, and leaves you on the usual text page."""

        key = "whatsapp"
        title = "WhatsApp"

        def enter(self):

            global startup_from_menu

            if startup_busy or whatsapp_busy:

                self.ctx.speak("WhatsApp is busy. Please wait.")

                return

            startup_from_menu = True

            threading.Thread(target=startup_worker, daemon=True).start()

        def exit(self):

            global whatsapp_mode, language_mode, command_mode, recipient_name
            global waiting_for_recipient_confirmation, recipient_confirmed

            whatsapp_mode = False
            language_mode = False
            command_mode = False
            recipient_name = ""
            waiting_for_recipient_confirmation = False
            recipient_confirmed = False

            reset_gesture()

    manager = ModuleManager(_ctx)

    manager.register(WhatsAppModule(_ctx))

    def _load_module(key, title, factory):

        try:
            module = factory()

        except Exception as e:

            print("MODULE '" + title + "' could not be loaded:", repr(e))
            traceback.print_exc()

            module = PlaceholderModule(_ctx, key, title, "could not be loaded")

        manager.register(module)

        return module

    gmail_instance = _load_module("gmail", "Gmail", lambda: __import__("gmail_module").GmailModule(_ctx))

    for _key, _title in (("linkedin", "LinkedIn"), ("calendar", "Google Calendar"), ("drive", "Google Drive")):
        _load_module(_key, _title, lambda k=_key, t=_title: PlaceholderModule(_ctx, k, t))

    _providers = [("WhatsApp", whatsapp_notification)]

    if hasattr(gmail_instance, "notification_summary"):
        _providers.append(("Gmail", gmail_instance.notification_summary))

    _load_module("notifications", "Notifications", lambda: NotificationsModule(_ctx, _providers))
    _load_module("translation", "Translation", lambda: TranslationModule(_ctx))

    _extra_settings = gmail_instance.settings_items() if hasattr(gmail_instance, "settings_items") else []

    _load_module("settings", "Settings", lambda: SettingsModule(_ctx, _extra_settings))
    _load_module("help", "Help", lambda: HelpModule(_ctx))

except Exception as e:

    print("MULTI-APP FRAMEWORK NOT AVAILABLE - the original WhatsApp flow is used:", repr(e))
    traceback.print_exc()

    manager = None


'''

edit("before",
     "# FIXED: TTS INITIALIZATION - run: python aetherscript_ai.py --tts-test",
     REGISTRY_BLOCK,
     "module registry")


def main():

    path = sys.argv[1] if len(sys.argv) > 1 else "aetherscript_ai.py"

    if not os.path.exists(path):
        sys.exit("File not found: " + path)

    with open(path, "r", encoding="utf-8") as file:
        source = file.read()

    if "MULTI_APP_MODE" in source:
        sys.exit("This file already contains the upgrade (MULTI_APP_MODE found). Nothing changed.")

    result = source
    problems = []

    for kind, pattern, text, label in EDITS:

        matches = list(pattern.finditer(result))

        if len(matches) != 1:
            problems.append("  - '%s': anchor matched %d times (needed exactly 1)" % (label, len(matches)))
            continue

        m = matches[0]

        if kind == "replace":
            replacement = text
        elif kind == "after":
            replacement = m.group(0) + text
        else:
            replacement = text + m.group(0)

        result = result[:m.start()] + replacement + result[m.end():]

    if problems:
        print("NOTHING WAS CHANGED. These edits could not be applied:")
        print("\n".join(problems))
        print("Your file differs from the version this upgrade was written for. Send me the lines around them.")
        sys.exit(1)

    try:
        compile(result, path, "exec")
    except SyntaxError as e:
        sys.exit("NOTHING WAS CHANGED. The patched file would not compile: " + str(e))

    backup = path + ".bak_before_multiapp"

    shutil.copyfile(path, backup)

    with open(path, "w", encoding="utf-8") as file:
        file.write(result)

    print("Upgrade applied (%d edits). Backup: %s" % (len(EDITS), backup))


if __name__ == "__main__":
    main()