from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
import os
import time


CHROME_PROFILE_PATH = os.path.join(
    os.getcwd(),
    "whatsapp_chrome_profile"
)


def describe_elements(elements):

    lines = []

    for i, el in enumerate(elements):

        try:

            tag = el.tag_name

            info = (
                "[" + str(i) + "] "
                "tag=" + repr(tag) + " "
                "aria-label=" + repr(el.get_attribute("aria-label")) + " "
                "aria-placeholder=" + repr(el.get_attribute("aria-placeholder")) + " "
                "title=" + repr(el.get_attribute("title")) + " "
                "data-tab=" + repr(el.get_attribute("data-tab")) + " "
                "role=" + repr(el.get_attribute("role")) + " "
                "placeholder=" + repr(el.get_attribute("placeholder"))
            )

        except Exception as e:

            info = "[" + str(i) + "] ERROR: " + str(e)

        print(info)

        lines.append(info)

    return lines


print("=====================================================")
print("Opening WhatsApp Web using your saved login...")
print("=====================================================")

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

print("\nWaiting 10 seconds for the page to fully load...")

time.sleep(10)


# =====================================================
# SCAN 1: BEFORE OPENING ANY CHAT (finds the search box)
# =====================================================

print("\n----- SCAN 1: contenteditable elements -----\n")

elements = driver.find_elements(
    By.XPATH,
    "//div[@contenteditable='true']"
)

print("Found", len(elements), "contenteditable div elements.\n")

lines1 = describe_elements(elements)


print("\n----- SCAN 1b: <input> elements -----\n")

inputs = driver.find_elements(
    By.XPATH,
    "//input"
)

print("Found", len(inputs), "input elements.\n")

lines1b = describe_elements(inputs)


with open("whatsapp_report_1_before_chat.txt", "w", encoding="utf-8") as f:

    f.write("CONTENTEDITABLE DIVS:\n")
    f.write("\n".join(lines1))
    f.write("\n\nINPUT ELEMENTS:\n")
    f.write("\n".join(lines1b))

print("\nSaved: whatsapp_report_1_before_chat.txt")


# =====================================================
# SCAN 2: AFTER OPENING A CHAT (finds the message box)
# =====================================================

print("\n=====================================================")
print("Now please OPEN ANY CHAT (click on any contact).")
print("Once a chat is open, come back here and press Enter.")
print("=====================================================")

input("Press Enter after a chat is open... ")

print("\n----- SCAN 2: contenteditable elements (chat open) -----\n")

elements2 = driver.find_elements(
    By.XPATH,
    "//div[@contenteditable='true']"
)

print("Found", len(elements2), "contenteditable div elements.\n")

lines2 = describe_elements(elements2)


with open("whatsapp_report_2_chat_open.txt", "w", encoding="utf-8") as f:

    f.write("CONTENTEDITABLE DIVS (chat open):\n")
    f.write("\n".join(lines2))

print("\nSaved: whatsapp_report_2_chat_open.txt")


print("\n=====================================================")
print("DONE. Please send these two files back:")
print("  whatsapp_report_1_before_chat.txt")
print("  whatsapp_report_2_chat_open.txt")
print("=====================================================")

print("\nYou can close this Chrome window now.")

driver.quit()