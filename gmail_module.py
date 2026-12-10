"""
gmail_module.py  -  Gmail for AetherScript AI
==============================================

* Official Gmail API with OAuth 2.0.  NO password is ever typed or stored.
  - credentials.json   : your OAuth client (downloaded once from Google Cloud)
  - gmail_token.json   : created automatically after the one-time approval
* Scopes: gmail.readonly (read) + gmail.send (send).  Nothing else.
* Every unread email is counted (all pages) - there is no fixed email limit.
* Emails already read aloud are remembered (gmail_read_state.json) so they
  are not read again unless the user asks.

Install:  pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib
"""

import base64
import json
import os
import re
import threading
import time
import traceback
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr
from html.parser import HTMLParser

from aether_framework import (
    AppModule, MenuSession, Session, TextInputSession,
    chunk_text, make_language_session, plural, sentence_case,
)


# =====================================================
# SETTINGS
# =====================================================

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

CREDENTIALS_FILE = os.environ.get("AETHERSCRIPT_GMAIL_CREDENTIALS", "credentials.json")
TOKEN_FILE = "gmail_token.json"
READ_STATE_FILE = "gmail_read_state.json"
EMAIL_CONTACTS_FILE = "email_contacts.txt"      # lines like:  john = john@example.com

UNREAD_QUERY = "is:unread in:inbox"
SPEECH_CHUNK = 400                              # characters per spoken piece (nothing is dropped)


class GmailSetupError(Exception):
    """Something the user / a helper must fix. .spoken is what the user hears."""

    def __init__(self, spoken, detail=""):
        super().__init__(detail or spoken)
        self.spoken = spoken


# =====================================================
# TEXT PROCESSING (pure functions)
# =====================================================

class _HtmlToText(HTMLParser):

    _BLOCK = {"p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html):

    parser = _HtmlToText()

    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass

    return "".join(parser.parts)


_URL = re.compile(r"https?://\S+|www\.\S+", re.I)


def clean_body(text):
    """Returns (speakable_text, link_count). Drops quoted replies; links become the word 'link'."""

    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    original = text

    # cut off the quoted earlier conversation
    text = re.split(r"\n\s*On .{10,250}? wrote:\s*\n", text, maxsplit=1, flags=re.S)[0]
    text = re.split(r"\n\s*-{2,}\s*Original Message\s*-{2,}", text, maxsplit=1, flags=re.I)[0]
    text = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(">"))

    if not text.strip():
        text = original

    links = len(_URL.findall(text))

    text = _URL.sub(" link ", text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip(), links


_MONTHS = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
           r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")

_DATE_PATTERNS = [
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTHS + r"\b\.?(?:,?\s+\d{4})?",
    r"\b" + _MONTHS + r"\b\.?\s+\d{1,2}(?:st|nd|rd|th)?(?!\d)(?:,?\s+\d{4})?",
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b",
    r"\b(?:today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
]

_TIME = r"\b\d{1,2}(?::\d{2})?\s?(?:a\.?m\.?|p\.?m\.?)(?!\w)|\b\d{1,2}:\d{2}\b"
_MONEY = r"(?:₹|rs\.?|inr|\$|usd|€)\s?\d[\d,]*(?:\.\d+)?"

_KEYWORDS = re.compile(
    r"\b(deadline|due|last date|urgent|important|immediately|asap|mandatory|required|exam|"
    r"examination|meeting|interview|payment|invoice|submit|submission|cancelled|canceled|"
    r"postponed|rescheduled|password)\b", re.I)


def _unique(items, limit):

    seen, out = set(), []

    for item in items:

        item = re.sub(r"\s+", " ", item).strip(" .,")

        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)

        if len(out) >= limit:
            break

    return out


def extract_important_info(subject, body, attachments=(), link_count=0):
    """Short list of spoken phrases: attachments, dates, times, money, codes, key sentences."""

    text = (subject or "") + ". " + (body or "")
    info = []

    if attachments:
        info.append("This email has %s: %s" % (plural(len(attachments), "attachment"), ", ".join(attachments[:5])))

    dates = _unique([m.group(0) for p in _DATE_PATTERNS for m in re.finditer(p, text, re.I)], 4)

    if dates:
        info.append("Dates mentioned: " + ", ".join(dates))

    times = _unique([m.group(0) for m in re.finditer(_TIME, text, re.I)], 3)

    if times:
        info.append("Times mentioned: " + ", ".join(times))

    money = _unique([m.group(0) for m in re.finditer(_MONEY, text, re.I)], 3)

    if money:
        info.append("Amounts mentioned: " + ", ".join(money))

    code = re.search(r"\b(?:otp|code|pin)\b[^0-9\n]{0,40}(\d{4,8})\b", text, re.I)

    if code:
        info.append("Code: " + " ".join(code.group(1)))

    key_lines = []

    for sentence in re.split(r"(?<=[.!?])\s+|\n+", body or ""):

        sentence = sentence.strip()

        if sentence and _KEYWORDS.search(sentence):
            key_lines.append(sentence[:200])

    for line in _unique(key_lines, 3):
        info.append("Key line: " + line)

    if link_count:
        info.append("The email contains %s" % plural(link_count, "link"))

    return info


def decode_header_value(value):

    try:
        return str(make_header(decode_header(value or "")))
    except Exception:
        return value or ""


def _b64(data, charset="utf-8"):

    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))

    try:
        return raw.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _walk(part, plain, html, attachments):

    mime = part.get("mimeType", "")
    body = part.get("body", {}) or {}
    filename = part.get("filename") or ""

    charset = "utf-8"

    for header in part.get("headers", []) or []:

        if header.get("name", "").lower() == "content-type":

            found = re.search(r"charset=\"?([\w\-]+)", header.get("value", ""), re.I)

            if found:
                charset = found.group(1)

    if filename:
        attachments.append(filename)

    elif mime == "text/plain" and body.get("data"):
        plain.append(_b64(body["data"], charset))

    elif mime == "text/html" and body.get("data"):
        html.append(_b64(body["data"], charset))

    for sub in part.get("parts", []) or []:
        _walk(sub, plain, html, attachments)


def parse_message(raw):
    """Gmail API 'full' message -> dict ready to be read aloud."""

    payload = raw.get("payload", {}) or {}
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}

    name, address = parseaddr(decode_header_value(headers.get("from", "")))

    if not name:
        name = re.sub(r"[._\-]+", " ", address.split("@")[0]) if address else "an unknown sender"

    plain, html, attachments = [], [], []

    _walk(payload, plain, html, attachments)

    if plain:
        text = "\n\n".join(plain)
    elif html:
        text = html_to_text("\n".join(html))
    else:
        text = raw.get("snippet", "")

    body, links = clean_body(text)

    return {
        "id": raw.get("id", ""),
        "sender": name.strip(),
        "sender_address": address,
        "subject": decode_header_value(headers.get("subject", "")).strip() or "no subject",
        "date": headers.get("date", ""),
        "body": body,
        "attachments": attachments,
        "link_count": links,
    }


# =====================================================
# RECIPIENTS  (gesture typing has only A-Z and space)
# =====================================================

_EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)+$")

_WORD_SYMBOLS = {"at": "@", "dot": ".", "underscore": "_", "dash": "-", "hyphen": "-", "plus": "+"}


def load_email_contacts(path):

    contacts = {}

    if not os.path.exists(path):
        return contacts

    try:

        with open(path, "r", encoding="utf-8") as file:

            for line in file:

                line = line.strip()

                if not line or line.startswith("#") or "=" not in line:
                    continue

                name, address = line.split("=", 1)

                contacts[re.sub(r"\s+", " ", name.strip().lower())] = address.strip()

    except Exception:
        traceback.print_exc()

    return contacts


def resolve_recipient(typed, contacts):
    """'JOHN' -> contact address; 'JOHN AT GMAIL DOT COM' -> john@gmail.com; else None."""

    typed = re.sub(r"\s+", " ", (typed or "").strip().lower())

    if not typed:
        return None

    if typed in contacts:
        return contacts[typed]

    if "@" in typed:
        candidate = typed.replace(" ", "")
    else:
        tokens = typed.split(" ")

        if "at" not in tokens:
            return None

        candidate = "".join(_WORD_SYMBOLS.get(t, t) for t in tokens)

    return candidate if _EMAIL_RE.match(candidate) else None


def spoken_address(address):

    return (address.replace("@", " at ").replace(".", " dot ")
            .replace("_", " underscore ").replace("-", " dash "))


# =====================================================
# STATE: which emails were already read aloud
# =====================================================

class ReadState:

    def __init__(self, path):

        self.path = path
        self.heard = set()

        try:
            with open(path, "r", encoding="utf-8") as file:
                self.heard = set(json.load(file).get("heard", []))
        except Exception:
            pass

    def is_heard(self, message_id):
        return message_id in self.heard

    def mark(self, message_id):

        if message_id in self.heard:
            return

        self.heard.add(message_id)
        self._save()

    def clear(self):

        self.heard = set()
        self._save()

    def _save(self):

        try:

            temp = self.path + ".tmp"

            with open(temp, "w", encoding="utf-8") as file:
                json.dump({"heard": sorted(self.heard)}, file)

            os.replace(temp, self.path)

        except Exception:
            traceback.print_exc()


# =====================================================
# GMAIL API CLIENT
# =====================================================

class GmailClient:

    def __init__(self, base_dir):

        self.credentials_path = (CREDENTIALS_FILE if os.path.isabs(CREDENTIALS_FILE)
                                 else os.path.join(base_dir, CREDENTIALS_FILE))
        self.token_path = os.path.join(base_dir, TOKEN_FILE)
        self.service = None

    def has_token(self):
        return os.path.exists(self.token_path)

    def sign_out(self):

        self.service = None

        if os.path.exists(self.token_path):
            os.remove(self.token_path)

    def connect(self, on_need_browser=None, allow_browser=True):

        if self.service is not None:
            return self.service

        try:
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import Request
            from google.auth.exceptions import RefreshError
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as e:
            raise GmailSetupError(
                "The Gmail libraries are not installed. Please ask a helper to follow the Gmail setup "
                "instructions. Returning to the main menu.", repr(e))

        creds = None

        if self.has_token():
            try:
                creds = Credentials.from_authorized_user_file(self.token_path, SCOPES)
            except Exception:
                creds = None

        if creds and not creds.valid and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                self._save(creds)
            except RefreshError:
                creds = None

        if not creds or not creds.valid:

            if not os.path.exists(self.credentials_path):
                raise GmailSetupError(
                    "Gmail is not set up yet. A helper needs to put the Google credentials file in the "
                    "AetherScript folder. Returning to the main menu.",
                    "missing " + self.credentials_path)

            if not allow_browser:
                raise GmailSetupError("Gmail is not linked yet. Open Gmail from the main menu first.")

            if on_need_browser:
                on_need_browser()

            flow = InstalledAppFlow.from_client_secrets_file(self.credentials_path, SCOPES)

            try:
                creds = flow.run_local_server(port=0, timeout_seconds=300)
            except TypeError:                       # older google-auth-oauthlib
                creds = flow.run_local_server(port=0)

            self._save(creds)

        self.service = build("gmail", "v1", credentials=creds, cache_discovery=False)

        return self.service

    def _save(self, creds):

        with open(self.token_path, "w", encoding="utf-8") as file:
            file.write(creds.to_json())

        try:
            os.chmod(self.token_path, 0o600)
        except Exception:
            pass

    def list_unread_ids(self):
        """Every unread inbox email id (all pages), newest first."""

        ids, page = [], None

        while True:

            response = self.service.users().messages().list(
                userId="me", q=UNREAD_QUERY, maxResults=500, pageToken=page).execute()

            ids.extend(m["id"] for m in response.get("messages", []))

            page = response.get("nextPageToken")

            if not page:
                return ids

    def get_message(self, message_id):

        raw = self.service.users().messages().get(userId="me", id=message_id, format="full").execute()

        return parse_message(raw)

    def send(self, to, subject, body):

        message = EmailMessage()
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)

        encoded = base64.urlsafe_b64encode(message.as_bytes()).decode()

        self.service.users().messages().send(userId="me", body={"raw": encoded}).execute()


# =====================================================
# READER SESSION
# =====================================================

class EmailReaderSession(Session):

    title = "Reading email"

    def __init__(self, module, ids):

        super().__init__()

        self.module = module
        self.ids = list(ids)
        self.pos = 0
        self.msg = None

    def on_enter(self):

        self.ctx.speak(
            "Reading your emails. Two fingers for the next email, one finger for the previous email, "
            "three fingers to read this one again, four fingers for important information, "
            "the O K sign to stop speaking, or only your little finger to go back.")

        self._open(0, "full")

    def _open(self, pos, mode):

        self.manager.run_background("Reading email", self._load, pos, mode, status="Opening email...")

    def _load(self, token, pos, mode):

        message = self.module.get_message(self.ids[pos])

        if message is None:
            self.ctx.speak("I could not open this email.")
            return

        self.pos = pos
        self.msg = message

        self.module.speak_email(message, pos, len(self.ids), mode)

    def _go(self, target):

        if target < 0:
            self.ctx.speak("This is the first email.")
        elif target >= len(self.ids):
            self.ctx.speak("That was the last email. Show only your little finger to go back to the Gmail menu.")
        else:
            self.ctx.stop_all_speech()
            self._open(target, "full")

    def on_letter(self, letter):

        if letter == "A":
            self._go(self.pos - 1)
        elif letter == "B":
            self._go(self.pos + 1)
        elif letter == "C":
            self.ctx.stop_all_speech()
            self._open(self.pos, "full")
        elif letter == "D":
            self.ctx.stop_all_speech()
            self._open(self.pos, "important")
        else:
            self.ctx.speak("One finger previous, two fingers next, three fingers read again, four fingers important information.")

    def on_done(self):

        self.ctx.stop_all_speech()

    def on_back(self):

        self.ctx.stop_all_speech()
        self.module.show_menu()

    def reminder(self):

        self.ctx.speak("Two fingers for the next email, one finger for the previous email.")

    def view(self):

        msg = self.msg or {}

        return {
            "title": "Email %d of %d" % (self.pos + 1, len(self.ids)),
            "text": (msg.get("subject") or "")[:36],
            "items": [],
            "hints": ["1 finger: Previous   2 fingers: Next   3: Read again   4: Important info",
                      "OK sign: Stop speaking   Little finger only: Back to Gmail menu",
                      "Both little fingers: Main menu"],
        }


# =====================================================
# THE MODULE
# =====================================================

class GmailModule(AppModule):

    key = "gmail"
    title = "Gmail"

    def __init__(self, ctx):

        super().__init__(ctx)

        base = ctx.base_dir

        self.client = GmailClient(base)
        self.state = ReadState(os.path.join(base, READ_STATE_FILE))
        self.contacts_path = os.path.join(base, EMAIL_CONTACTS_FILE)

        self.unread_ids = []
        self.cache = {}
        self.draft = {}

    # ---------- entering / menu ----------

    def enter(self):

        self.draft = {}

        self.manager.run_background("Gmail", self._connect, status="Opening Gmail...")

    def exit(self):

        self.cache.clear()
        self.draft = {}

    def _announce_browser(self):

        self.ctx.speak(
            "Gmail needs to be linked once. A browser window will open. "
            "Please ask someone to sign in and press Allow. I will wait for up to five minutes.",
            wait=True)

    def _connect(self, token):

        self.ctx.speak("Opening Gmail.", wait=True)

        try:
            self.client.connect(on_need_browser=self._announce_browser)

        except GmailSetupError as e:

            print("GMAIL SETUP:", e)
            self.ctx.speak(e.spoken, wait=True)
            self.manager.go_home(stop_speech=False)

            return

        except Exception:

            traceback.print_exc()
            self.ctx.speak("I could not connect to Gmail. Please check the internet connection. "
                           "Returning to the main menu.", wait=True)
            self.manager.go_home(stop_speech=False)

            return

        self.ctx.bring_to_front()

        self._refresh_unread(announce=True)

        self.manager.set_session(self._menu_session(), token=token)

    def _refresh_unread(self, announce):

        self.unread_ids = self.client.list_unread_ids()

        total = len(self.unread_ids)
        heard = sum(1 for i in self.unread_ids if self.state.is_heard(i))

        if not announce:
            return

        if total == 0:
            self.ctx.speak("You have no unread emails.", wait=True)
            return

        self.ctx.speak("You have %s." % plural(total, "unread email"), wait=True)

        if heard:
            self.ctx.speak("%d of them were already read to you." % heard, wait=True)

    def show_menu(self):

        self.manager.set_session(self._menu_session())

    def _new_ids(self):

        return [i for i in self.unread_ids if not self.state.is_heard(i)]

    def _menu_session(self):

        new = self._new_ids()
        items = []

        if new:
            items.append(("read_new", "Read " + plural(len(new), "new unread email")))

        if len(self.unread_ids) > len(new):
            items.append(("read_all", "Hear all %d unread emails again" % len(self.unread_ids)))

        items += [("compose", "Compose email"),
                  ("refresh", "Check for new emails"),
                  ("back", "Back to main menu")]

        return MenuSession("Gmail", items, self._menu_choice, say_selected=False)

    def _menu_choice(self, key):

        if key == "read_new":
            self._start_reader(self._new_ids())

        elif key == "read_all":
            self._start_reader(self.unread_ids)

        elif key == "compose":
            self._compose_recipient()

        elif key == "refresh":
            self.manager.run_background("Gmail", self._refresh_job, status="Checking Gmail...")

        else:
            self.manager.go_home()

    def _refresh_job(self, token):

        self._refresh_unread(announce=True)
        self.manager.set_session(self._menu_session(), token=token)

    # ---------- reading ----------

    def _start_reader(self, ids):

        if not ids:
            self.ctx.speak("There are no emails to read.")
            return

        self.manager.set_session(EmailReaderSession(self, ids))

    def get_message(self, message_id):

        if message_id in self.cache:
            return self.cache[message_id]

        try:
            message = self.client.get_message(message_id)
        except Exception:
            traceback.print_exc()
            return None

        self.cache[message_id] = message

        return message

    def speak_email(self, msg, pos, total, mode):
        """Queues the speech (does not block, so the user can skip at any time)."""

        say = self.ctx.speak
        say_any = self.ctx.speak_multilingual

        self.ctx.stop_all_speech()

        say("Email %d of %d." % (pos + 1, total))
        say_any("From: " + msg["sender"] + ".")
        say_any("Subject: " + msg["subject"] + ".")

        info = extract_important_info(msg["subject"], msg["body"], msg["attachments"], msg["link_count"])

        if mode == "important":

            if info:
                say("Important information.")

                for line in info:
                    say_any(line + ".")
            else:
                say("I found no special information in this email.")

            return

        if info:
            say("Important information.")

            for line in info:
                say_any(line + ".")

        if not msg["body"].strip():
            say("This email has no readable text.")
        else:
            say("Message.")

            for piece in chunk_text(msg["body"], SPEECH_CHUNK):
                say_any(piece)

        say("End of email.")

        threading.Thread(target=self._mark_when_heard, args=(msg["id"],), daemon=True).start()

    def _mark_when_heard(self, message_id):
        """Marks the email as read-aloud only if the speech really finished (was not interrupted)."""

        generation = self.ctx.speech_generation()
        idle_polls = 0

        time.sleep(1.0)

        while True:

            if self.ctx.speech_generation() != generation:
                return                              # user interrupted: not counted as heard

            idle_polls = idle_polls + 1 if self.ctx.speech_idle() else 0

            if idle_polls >= 2:
                self.state.mark(message_id)
                return

            time.sleep(0.3)

    # ---------- composing ----------

    def _compose_recipient(self, retry=False):

        prompt = ("" if retry else "Compose email. ") + (
            "Type the recipient. You can type a contact name, or the address using the words AT and DOT, "
            "for example: John AT Gmail DOT com. Make the O K sign when finished.")

        self.manager.set_session(TextInputSession(
            "Compose: recipient", prompt, self._recipient_done,
            on_cancel=self._cancel_compose))

    def _recipient_done(self, typed):

        address = resolve_recipient(typed, load_email_contacts(self.contacts_path))

        if not address:

            self.ctx.speak("I could not find a contact or a valid email address for that. Please try again.")
            self._compose_recipient(retry=True)

            return

        self.draft["to"] = address

        def choice(key):

            if key == "yes":
                self._compose_subject()
            else:
                self._compose_recipient(retry=True)

        self.manager.set_session(MenuSession(
            "Confirm recipient",
            [("yes", "Yes, continue"), ("no", "No, enter again")],
            choice,
            on_back=lambda: self._compose_recipient(retry=True),
            on_cancel=self._cancel_compose,
            intro="The recipient is " + spoken_address(address) + ". Is this correct?",
            say_selected=False))

    def _compose_subject(self):

        self.manager.set_session(TextInputSession(
            "Compose: subject", "Type the subject. Make the O K sign when finished.",
            self._subject_done, on_cancel=self._cancel_compose))

    def _subject_done(self, text):

        self.draft["subject"] = text

        self.ctx.speak("Subject saved.")

        self._compose_body()

    def _compose_body(self):

        self.manager.set_session(TextInputSession(
            "Compose: message",
            "Type your message. For a new paragraph, make the O K sign with both hands. "
            "Make the O K sign with one hand when the message is complete.",
            self._body_done, on_cancel=self._cancel_compose, multiline=True))

    def _body_done(self, text):

        self.draft["body"] = text

        self.ctx.speak("Message saved.")

        self._choose_language()

    def _choose_language(self):

        self.manager.set_session(make_language_session(
            self.ctx, "Email language", self._language_chosen, on_cancel=self._cancel_compose))

    def _language_chosen(self, code):

        self.draft["lang"] = code

        self.manager.run_background("Translation", self._prepare_final, status="Translating...")

    def _prepare_final(self, token):

        code = self.draft["lang"]
        label = self.ctx.LANGUAGES[code]["label"]

        subject, body = self.draft["subject"], self.draft["body"]

        if code == "en-US":

            final_subject, final_body = sentence_case(subject), sentence_case(body)

        else:

            self.ctx.speak("Translating to " + label + ".", wait=True)

            final_subject = self.ctx.translate_message(subject, code)      # speaks its own failure message
            final_body = self.ctx.translate_message(body, code) if final_subject else None

            if not final_subject or not final_body:

                self.manager.set_session(make_language_session(
                    self.ctx, "Email language", self._language_chosen, on_cancel=self._cancel_compose),
                    token=token)

                return

        self.draft["final_subject"] = final_subject
        self.draft["final_body"] = final_body

        self.ctx.speak("Email composed successfully.", wait=True)

        self._speak_draft()

        self.manager.set_session(self._review_menu(), token=token)

    def _speak_draft(self):

        d = self.draft

        self.ctx.speak("Reviewing your email. To: " + spoken_address(d["to"]) + ".")
        self.ctx.speak("Subject:")
        self.ctx.speak_multilingual(d["final_subject"])
        self.ctx.speak("Message:")

        for piece in chunk_text(d["final_body"], SPEECH_CHUNK):
            self.ctx.speak_multilingual(piece)

    def _review_menu(self):

        return MenuSession(
            "Review email",
            [("send", "Send email"),
             ("repeat", "Hear the email again"),
             ("retype", "Type the message again"),
             ("language", "Change language"),
             ("cancel", "Cancel and go back")],
            self._review_choice,
            on_back=self._cancel_compose, on_cancel=self._cancel_compose,
            say_selected=False)

    def _review_choice(self, key):

        if key == "send":
            self.manager.run_background("Sending email", self._send, status="Sending email...")

        elif key == "repeat":
            self.ctx.stop_all_speech()
            self._speak_draft()

        elif key == "retype":
            self._compose_body()

        elif key == "language":
            self._choose_language()

        else:
            self._cancel_compose()

    def _send(self, token):

        d = self.draft

        self.ctx.speak("Sending email.", wait=True)

        sent = False

        for attempt in (1, 2):

            try:
                self.client.send(d["to"], d["final_subject"], d["final_body"])
                sent = True
                break

            except Exception:
                traceback.print_exc()
                time.sleep(1.5)

        if sent:

            self.draft = {}
            self.ctx.speak("Email sent.", wait=True)
            self.manager.set_session(self._menu_session(), token=token)

        else:

            self.ctx.speak("The email could not be sent. Your message is saved. "
                           "Returning to the review options.", wait=True)
            self.manager.set_session(self._review_menu(), token=token)

    def _cancel_compose(self):

        self.draft = {}

        self.ctx.speak("Email cancelled.")

        self.show_menu()

    # ---------- used by Settings / Notifications ----------

    def notification_summary(self):

        if not self.client.has_token():
            return "Gmail is not linked yet."

        self.client.connect(allow_browser=False)

        ids = self.client.list_unread_ids()

        return "Gmail: you have %s." % plural(len(ids), "unread email")

    def settings_items(self):

        def sign_out():
            self.client.sign_out()
            self.ctx.speak("Gmail sign in removed. You will be asked to link Gmail again next time.")

        def forget():
            self.state.clear()
            self.ctx.speak("The list of emails already read has been cleared.")

        return [("gmail_signout", "Sign out of Gmail", sign_out),
                ("gmail_forget", "Forget which emails were read", forget)]