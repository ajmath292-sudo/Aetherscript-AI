import json
import re
import os

# =====================================================
# FILES
# =====================================================

VCF_FILE = "contacts.vcf"
JSON_FILE = "contacts.json"
TXT_FILE = "contacts.txt"


# =====================================================
# CLEAN PHONE NUMBER
# =====================================================

def clean_phone(phone):

    # Remove spaces, brackets, hyphens
    phone = re.sub(r"[^\d+]", "", phone)

    # Keep + only at beginning
    if "+" in phone:
        phone = "+" + phone.replace("+", "")

    return phone


# =====================================================
# UNFOLD VCARD LINES
# =====================================================

def unfold_vcard(data):

    # VCF may split one field across multiple lines.
    # Join continuation lines.

    data = re.sub(
        r"\r?\n[ \t]",
        "",
        data
    )

    return data


# =====================================================
# MAIN IMPORT
# =====================================================

contacts = []

try:

    if not os.path.exists(VCF_FILE):

        print("ERROR: contacts.vcf not found.")

        print(
            "Make sure contacts.vcf is in the same folder."
        )

        raise SystemExit

    with open(
        VCF_FILE,
        "r",
        encoding="utf-8",
        errors="ignore"
    ) as f:

        data = f.read()

    data = unfold_vcard(data)

    # Split individual VCards
    cards = re.split(
        r"BEGIN:VCARD",
        data,
        flags=re.IGNORECASE
    )

    for card in cards:

        if not card.strip():
            continue

        # -------------------------------------------------
        # FIND NAME
        # -------------------------------------------------

        name_match = re.search(
            r"(?:^|\n)FN(?:;[^:]*)?:(.*)",
            card,
            re.IGNORECASE
        )

        if not name_match:

            # Try N field if FN is unavailable
            name_match = re.search(
                r"(?:^|\n)N(?:;[^:]*)?:(.*)",
                card,
                re.IGNORECASE
            )

        # -------------------------------------------------
        # FIND ALL PHONE NUMBERS
        # -------------------------------------------------

        phone_matches = re.findall(
            r"(?:^|\n)TEL(?:;[^:]*)?:(.*)",
            card,
            re.IGNORECASE
        )

        if not name_match or not phone_matches:
            continue

        name = name_match.group(1).strip()

        if not name:
            continue

        # -------------------------------------------------
        # ADD EVERY PHONE NUMBER
        # -------------------------------------------------

        for phone in phone_matches:

            phone = clean_phone(
                phone.strip()
            )

            if not phone:
                continue

            contacts.append({

                "name": name,

                "phone": phone

            })


    # =====================================================
    # REMOVE DUPLICATES
    # =====================================================

    unique = {}

    for contact in contacts:

        key = contact["phone"]

        unique[key] = contact

    contacts = list(
        unique.values()
    )


    # =====================================================
    # SORT ALPHABETICALLY
    # =====================================================

    contacts.sort(
        key=lambda x: x["name"].lower()
    )


    # =====================================================
    # SAVE JSON
    # =====================================================

    with open(
        JSON_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            contacts,
            f,
            ensure_ascii=False,
            indent=4
        )


    # =====================================================
    # SAVE TXT FOR GESTURE.PY
    # =====================================================

    with open(
        TXT_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        for contact in contacts:

            name = contact["name"]

            phone = contact["phone"]

            f.write(
                f"{name}={phone}\n"
            )


    # =====================================================
    # SUCCESS
    # =====================================================

    print()
    print("=" * 50)
    print("VCF IMPORT SUCCESSFUL")
    print("=" * 50)

    print(
        f"Total contacts imported: {len(contacts)}"
    )

    print(
        f"Saved to: {JSON_FILE}"
    )

    print(
        f"Saved to: {TXT_FILE}"
    )

    print()
    print("First 20 contacts:")

    for i, contact in enumerate(
        contacts[:20],
        1
    ):

        print(
            f"{i}. {contact['name']} -> {contact['phone']}"
        )

    if len(contacts) > 20:

        print(
            f"\n...and {len(contacts) - 20} more contacts."
        )


except Exception as e:

    print()
    print("ERROR:", e)