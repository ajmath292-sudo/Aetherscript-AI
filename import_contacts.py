from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

import os
import json
import time


# =====================================================
# SETTINGS
# =====================================================

CHROME_PROFILE_PATH = os.path.join(
    os.getcwd(),
    "whatsapp_chrome_profile"
)

OUTPUT_FILE = "contacts.json"


# =====================================================
# OPEN WHATSAPP WEB
# =====================================================

print("==============================================")
print("Opening WhatsApp Web...")
print("==============================================")

options = Options()

options.add_argument(
    "--user-data-dir=" + CHROME_PROFILE_PATH
)

options.add_argument(
    "--profile-directory=Default"
)

options.add_argument(
    "--start-maximized"
)

driver = webdriver.Chrome(
    options=options
)

driver.get(
    "https://web.whatsapp.com"
)


# =====================================================
# WAIT
# =====================================================

print("")
print("Waiting for WhatsApp Web...")
print("If QR code appears, scan it.")
print("")

time.sleep(8)


# =====================================================
# FIND NEW CHAT BUTTON
# =====================================================

print("Looking for New Chat button...")


new_chat = None


new_chat_locators = [

    (
        By.XPATH,
        '//button[@aria-label="New chat"]'
    ),

    (
        By.XPATH,
        '//div[@role="button" and @aria-label="New chat"]'
    ),

    (
        By.XPATH,
        '//*[@title="New chat"]'
    ),

    (
        By.XPATH,
        '//*[@aria-label="New chat"]'
    ),

]


for locator in new_chat_locators:

    try:

        new_chat = WebDriverWait(
            driver,
            10
        ).until(
            EC.element_to_be_clickable(
                locator
            )
        )

        break

    except Exception:

        pass


if new_chat is None:

    print("")
    print("ERROR: New Chat button not found.")
    print("")
    print(
        "WhatsApp Web layout may be different."
    )

    driver.quit()

    raise SystemExit


# =====================================================
# OPEN NEW CHAT
# =====================================================

print("Opening New Chat...")

new_chat.click()

time.sleep(3)


# =====================================================
# FIND CONTACTS PAGE
# =====================================================

print("Looking for Contacts...")


contacts_button = None


contacts_locators = [

    (
        By.XPATH,
        '//*[normalize-space(text())="Contacts"]'
    ),

    (
        By.XPATH,
        '//*[@aria-label="Contacts"]'
    ),

    (
        By.XPATH,
        '//*[@title="Contacts"]'
    ),

]


for locator in contacts_locators:

    try:

        contacts_button = WebDriverWait(
            driver,
            5
        ).until(
            EC.element_to_be_clickable(
                locator
            )
        )

        break

    except Exception:

        pass


# =====================================================
# IF CONTACTS BUTTON EXISTS
# =====================================================

if contacts_button is not None:

    print("Contacts button found.")

    contacts_button.click()

    time.sleep(3)

else:

    print("")
    print(
        "Contacts button was not found."
    )

    print(
        "Trying to read the New Chat contact list directly..."
    )

    time.sleep(2)


# =====================================================
# COLLECT CONTACT NAMES
# =====================================================

print("")
print("==============================================")
print("Collecting ALL CONTACTS...")
print("==============================================")
print("")


contacts = set()


# =====================================================
# HELPER FUNCTION
# =====================================================

def collect_visible_contacts():

    found = []

    elements = driver.find_elements(
        By.XPATH,
        '//*[@title]'
    )

    for element in elements:

        try:

            title = element.get_attribute(
                "title"
            )

            if not title:
                continue

            title = title.strip()

            if not title:
                continue


            # -----------------------------------------
            # Ignore UI elements
            # -----------------------------------------

            ignored = {

                "New chat",

                "Search",

                "Search or start a new chat",

                "Close",

                "Back",

                "Contacts",

                "Groups",

                "Channels",

                "Favourites",

                "Starred chat",

                "Chat list",

                "WhatsApp",

                "You",

            }


            if title in ignored:
                continue


            # -----------------------------------------
            # Ignore URLs
            # -----------------------------------------

            lower_title = title.lower()

            if lower_title.startswith(
                "http://"
            ):

                continue

            if lower_title.startswith(
                "https://"
            ):

                continue


            # -----------------------------------------
            # Ignore unread counters
            # -----------------------------------------

            if "unread" in lower_title:

                continue


            # -----------------------------------------
            # Ignore very long text
            # -----------------------------------------

            if len(title) > 80:

                continue


            # -----------------------------------------
            # Ignore obvious messages
            # -----------------------------------------

            message_words = [

                "photo",

                "sticker",

                "missed",

                "video call",

                "voice call",

                "new messages",

                "messages will disappear",

            ]


            if any(
                word in lower_title
                for word in message_words
            ):

                continue


            found.append(title)


        except Exception:

            continue


    return found


# =====================================================
# SCROLL THROUGH CONTACT LIST
# =====================================================

previous_count = 0

same_count = 0

MAX_SCROLLS = 300


for scroll_number in range(
    MAX_SCROLLS
):

    # ---------------------------------------------
    # Collect currently visible contacts
    # ---------------------------------------------

    visible = collect_visible_contacts()


    for name in visible:

        contacts.add(name)


    current_count = len(contacts)


    print(
        "Scroll",
        scroll_number + 1,
        "| Contacts found:",
        current_count
    )


    # ---------------------------------------------
    # Detect if no new contacts are appearing
    # ---------------------------------------------

    if current_count == previous_count:

        same_count += 1

    else:

        same_count = 0


    previous_count = current_count


    # ---------------------------------------------
    # Scroll down
    # ---------------------------------------------

    try:

        scrollable = driver.find_elements(
            By.XPATH,
            '//*[@role="application"]'
        )

        if scrollable:

            scrollable[0].send_keys(
                Keys.PAGE_DOWN
            )

        else:

            body = driver.find_element(
                By.TAG_NAME,
                "body"
            )

            body.send_keys(
                Keys.PAGE_DOWN
            )

    except Exception:

        pass


    time.sleep(
        0.25
    )


    # ---------------------------------------------
    # Stop only after several attempts produce
    # absolutely no new contacts.
    # ---------------------------------------------

    if same_count >= 15:

        print("")
        print(
            "No new contacts detected."
        )

        break


# =====================================================
# CLEAN CONTACTS
# =====================================================

clean_contacts = []


for name in contacts:

    name = name.strip()

    if not name:
        continue

    if name not in clean_contacts:

        clean_contacts.append(
            name
        )


# =====================================================
# SORT
# =====================================================

clean_contacts.sort(
    key=lambda x: x.lower()
)


# =====================================================
# DISPLAY
# =====================================================

print("")
print("==============================================")
print("ALL CONTACTS FOUND")
print("==============================================")
print("")


for index, name in enumerate(
    clean_contacts,
    start=1
):

    print(
        str(index) + ". " + name
    )


print("")
print(
    "TOTAL CONTACTS:",
    len(clean_contacts)
)


# =====================================================
# SAVE
# =====================================================

data = {

    "contacts": clean_contacts

}


with open(
    OUTPUT_FILE,
    "w",
    encoding="utf-8"
) as file:

    json.dump(
        data,
        file,
        ensure_ascii=False,
        indent=4
    )


print("")
print("==============================================")
print("Saved:", OUTPUT_FILE)
print("==============================================")
print("")
print(
    "The contacts.json contains the names collected"
)
print(
    "from the WhatsApp Contacts/New Chat screen."
)
print("")
print(
    "DO NOT use the old contacts.json if this run fails."
)
print("")


# =====================================================
# CLOSE
# =====================================================

input(
    "Press ENTER to close WhatsApp Web..."
)

driver.quit()