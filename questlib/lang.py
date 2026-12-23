"""The Studio's language: the six languages of the game.

T("English text", *values) gives the text in the picked language; {0}, {1}…
are filled with the values. The translations are in data/lang_<code>.json,
{English: translation}, and a missing one falls back to English. They are
machine-made: corrections are welcome, keep the {0}s. The names of monsters,
items, gear and quests are the game's own (data/names_<code>.json).

The language is read once, when the program starts, because many texts are
built then; picking another one restarts Quest Studio.
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# (code, name in the picker), in the game's order
LANGUAGES = (("en", "English"), ("fr", "Français"), ("de", "Deutsch"),
             ("it", "Italiano"), ("es", "Español"), ("ja", "日本語"))
CODES = tuple(c for c, _ in LANGUAGES)
_WINDOWS = {0x0C: "fr", 0x07: "de", 0x10: "it", 0x0A: "es", 0x11: "ja"}


def system_language():
    """Windows' language when it is one of the six, else English."""
    if os.name == "nt":
        import ctypes
        lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        return _WINDOWS.get(lid & 0x3FF, "en")
    return "en"


def _picked():
    code = os.environ.get("QUEST_STUDIO_LANG")
    if not code:
        try:
            code = json.loads((ROOT / "studio_config.json").read_text(
                encoding="utf8")).get("language")
        except (OSError, ValueError, AttributeError):
            code = None
    return code if code in CODES else system_language()


def load(kind, code):
    """data/<kind>_<code>.json, {} for English and when it can't be read."""
    if code == "en":
        return {}
    try:
        return json.loads((ROOT / "data" / f"{kind}_{code}.json").read_text(
            encoding="utf8"))
    except (OSError, ValueError):
        return {}


CODE = _picked()
_texts = load("lang", CODE)
NAMES = load("names", CODE)


def T(text, *values):
    t = _texts.get(text, text)
    return t.format(*values) if values else t
