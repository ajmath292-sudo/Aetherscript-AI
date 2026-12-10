"""SQLite support for AetherScript AI (built-in sqlite3 only).

Safe by design: if anything fails, get_output() returns the default value,
so the original hard-coded behaviour of the program is never affected.
"""
import os
import sqlite3
from contextlib import closing

# Database file is stored next to this file, so it works no matter which
# folder the App Controller starts the program from.
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aetherscript.db")

_cache = {}        # gesture_name -> output_text (loaded once at start-up)
_lookups = 0       # how many times the program asked the database layer
_announced = set()


def _seed_rows():
    rows = [(c, c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]      # letters
    rows += [
        ("SPACE", " "), ("BACK", "BACK"), ("DONE", "DONE"),
        ("CMD_DELETE_LETTER", "Delete letter"), ("CMD_DELETE_WORD", "Delete word"),
        ("CMD_DELETE_PARA", "Delete paragraph"), ("CMD_READ_ALL", "Read everything"),
        ("CMD_VOLUME_UP", "Volume up"), ("CMD_VOLUME_DOWN", "Volume down"),
    ]
    return rows


def init_db():
    """Create the database and table if missing, add sample rows, load cache."""
    global _cache
    try:
        with closing(sqlite3.connect(DB_PATH, timeout=5)) as con:
            with con:   # commits on success, rolls back on error
                con.execute(
                    "CREATE TABLE IF NOT EXISTS gestures ("
                    "gesture_id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "gesture_name TEXT NOT NULL UNIQUE, "
                    "output_text TEXT NOT NULL)")
                con.executemany(
                    "INSERT OR IGNORE INTO gestures (gesture_name, output_text) VALUES (?, ?)",
                    _seed_rows())
            _cache = dict(con.execute("SELECT gesture_name, output_text FROM gestures"))
        print(f"[SQLite] Database ready: {DB_PATH} ({len(_cache)} gestures loaded)")
        return True
    except sqlite3.Error as e:
        print("[SQLite] Database error, using built-in values instead:", e)
        _cache = {}
        return False


def get_output(gesture_name, default=None):
    """Return the output text stored in SQLite for this gesture, else `default`."""
    global _lookups
    _lookups += 1
    try:
        value = _cache.get(gesture_name)
        if value is None:
            return gesture_name if default is None else default
        if gesture_name not in _announced:            # print once per gesture
            _announced.add(gesture_name)
            print(f"[SQLite] {gesture_name!r} -> {value!r} (read from aetherscript.db)")
        return value
    except Exception:
        return gesture_name if default is None else default


if __name__ == "__main__":
    import sys
    init_db()
    if "--show" in sys.argv or len(sys.argv) == 1:
        with closing(sqlite3.connect(DB_PATH)) as con:
            for row in con.execute("SELECT * FROM gestures"):
                print(row)