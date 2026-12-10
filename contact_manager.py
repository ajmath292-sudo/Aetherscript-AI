import json
import re
from difflib import get_close_matches

CONTACT_FILE = "contacts.json"


def load_contacts():
    try:
        with open(CONTACT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        print("contacts.json not found!")
        return []


contacts = load_contacts()


def normalize(text):
    """Make searching easier."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


def search_contacts(query, limit=10):
    """Search contacts by name or phone number."""

    query = normalize(query)

    if not query:
        return []

    results = []

    # 1. Exact / partial name matching
    for contact in contacts:
        name = contact.get("name", "")
        phone = contact.get("phone", "")

        normalized_name = normalize(name)

        if query in normalized_name:
            results.append({
                "name": name,
                "phone": phone
            })

        elif query in phone:
            results.append({
                "name": name,
                "phone": phone
            })

    # Remove duplicates
    unique = {}
    for contact in results:
        unique[contact["phone"]] = contact

    results = list(unique.values())

    # Limit results
    return results[:limit]


def find_best_contact(query):
    """Find the closest matching contact."""

    query = normalize(query)

    if not query:
        return None

    # First try partial search
    results = search_contacts(query, limit=10)

    if len(results) == 1:
        return results[0]

    # Exact name
    for contact in contacts:
        if normalize(contact.get("name", "")) == query:
            return contact

    # Fuzzy matching
    names = {
        normalize(contact.get("name", "")): contact
        for contact in contacts
    }

    matches = get_close_matches(
        query,
        names.keys(),
        n=1,
        cutoff=0.65
    )

    if matches:
        return names[matches[0]]

    return None


def show_search(query):
    """Display search results."""

    results = search_contacts(query)

    print()
    print("=" * 50)
    print("CONTACT SEARCH")
    print("=" * 50)

    if not results:
        print("No contacts found.")
        return

    for i, contact in enumerate(results, 1):
        print(f"{i}. {contact['name']} -> {contact['phone']}")

    print("=" * 50)


# Test mode
if __name__ == "__main__":

    print("=" * 50)
    print("AetherScript Contact Manager")
    print("=" * 50)

    print(f"Contacts loaded: {len(contacts)}")

    while True:

        query = input("\nEnter contact name (or 'exit'): ").strip()

        if query.lower() == "exit":
            break

        results = search_contacts(query)

        if not results:
            print("❌ Contact not found.")
            continue

        print("\nFound contacts:")

        for i, contact in enumerate(results, 1):
            print(
                f"{i}. {contact['name']} "
                f"-> {contact['phone']}"
            )