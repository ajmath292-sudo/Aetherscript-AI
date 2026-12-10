"""
aether_builtin_modules.py - the smaller menu entries of AetherScript AI

    PlaceholderModule   LinkedIn / Calendar / Drive until they are built
    NotificationsModule one spoken summary from every app that can report
    TranslationModule   type text -> choose language -> hear the translation
    SettingsModule      volume (+ extra items other modules provide)
    HelpModule          how the menu works, and the full gesture guide

To add a new application later: subclass AppModule (see aether_framework.py),
register it in the "NEW: MULTI-APPLICATION ASSISTANT" block of the main file.
"""

import traceback

from aether_framework import (
    AppModule, MenuSession, TextInputSession, make_language_session, sentence_case,
)


class PlaceholderModule(AppModule):

    def __init__(self, ctx, key, title, reason="is not available yet. It will be added in a future update"):

        super().__init__(ctx)

        self.key = key
        self.title = title
        self.reason = reason

    def enter(self):

        self.manager.run_background(self.title, self._say, status=self.title)

    def _say(self, token):

        self.ctx.speak("%s %s. Returning to the main menu." % (self.title, self.reason), wait=True)

        self.manager.go_home(stop_speech=False)


class NotificationsModule(AppModule):

    key = "notifications"
    title = "Notifications"

    def __init__(self, ctx, providers):

        super().__init__(ctx)

        self.providers = list(providers)       # [(name, function returning a sentence)]

    def enter(self):

        self.manager.run_background(self.title, self._run, status="Checking notifications...")

    def _run(self, token):

        self.ctx.speak("Checking your notifications.", wait=True)

        for name, provider in self.providers:

            try:
                self.ctx.speak(provider(), wait=True)       # one app failing never stops the others

            except Exception:

                traceback.print_exc()
                self.ctx.speak(name + " could not be checked.", wait=True)

        self.ctx.speak("That is everything. Returning to the main menu.", wait=True)

        self.manager.go_home(stop_speech=False)


class TranslationModule(AppModule):

    key = "translation"
    title = "Translation"

    def __init__(self, ctx):

        super().__init__(ctx)

        self.text = ""

    def enter(self):

        self._ask_text()

    def _ask_text(self):

        self.manager.set_session(TextInputSession(
            "Translation",
            "Translation. Type the text you want to translate, then make the O K sign.",
            self._text_done))

    def _text_done(self, text):

        self.text = text
        self._ask_language()

    def _ask_language(self):

        self.manager.set_session(make_language_session(
            self.ctx, "Translate into", self._language_done, on_cancel=self._ask_text))

    def _language_done(self, code):

        self.manager.run_background(self.title, self._translate, code, status="Translating...")

    def _translate(self, token, code):

        result = self.ctx.translate_message(self.text, code)       # speaks its own failure message

        if not result:

            self.manager.set_session(make_language_session(
                self.ctx, "Translate into", self._language_done, on_cancel=self._ask_text), token=token)

            return

        result = sentence_case(result)

        self.ctx.speak("The translation is:", wait=True)
        self.ctx.speak_multilingual(result, wait=True)

        self.manager.set_session(MenuSession(
            "Translation finished",
            [("again", "Translate something else"), ("language", "Translate into another language"),
             ("back", "Back to main menu")],
            self._after, say_selected=False), token=token)

    def _after(self, key):

        if key == "again":
            self._ask_text()
        elif key == "language":
            self._ask_language()
        else:
            self.manager.go_home()


class SettingsModule(AppModule):

    key = "settings"
    title = "Settings"

    def __init__(self, ctx, extra_items=()):

        super().__init__(ctx)

        self.extra = {k: (label, fn) for k, label, fn in extra_items}

    def enter(self):

        items = [("volume_up", "Volume up"), ("volume_down", "Volume down")]
        items += [(k, label) for k, (label, _) in self.extra.items()]
        items.append(("back", "Back to main menu"))

        self.manager.set_session(MenuSession("Settings", items, self._choose))

    def _choose(self, key):

        if key == "volume_up":
            self.ctx.change_system_volume(0.1)

        elif key == "volume_down":
            self.ctx.change_system_volume(-0.1)

        elif key in self.extra:
            self.extra[key][1]()

        else:
            self.manager.go_home()


HELP_MENU = (
    "The main menu lists your applications. Show one finger to go to the previous item and two fingers "
    "to go to the next item. Show three fingers to hear the current item again. Make the O K sign to select. "
    "Show only your little finger on both hands to go back to the main menu from anywhere."
)

HELP_TYPING = (
    "To type, use the letter gestures. Make the O K sign with one hand when you are finished. "
    "Index, middle and little finger together add a space. Only your little finger deletes a letter. "
    "The O K sign with both hands starts a new paragraph. "
    "Only your little finger on both hands cancels."
)


class HelpModule(AppModule):

    key = "help"
    title = "Help"

    def enter(self):

        self.manager.set_session(MenuSession(
            "Help",
            [("menu", "How the menu works"), ("typing", "How typing works"),
             ("guide", "Hear the full gesture guide"), ("back", "Back to main menu")],
            self._choose))

    def _choose(self, key):

        if key == "menu":
            self.ctx.speak(HELP_MENU)

        elif key == "typing":
            self.ctx.speak(HELP_TYPING)

        elif key == "guide":
            self.ctx.start_guide()

        else:
            self.manager.go_home()