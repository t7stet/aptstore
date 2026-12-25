import json
from pathlib import Path

from gi.repository import GLib

FILE = Path(GLib.get_user_config_dir()) / "aptstore-favorites.json"
DEFAULT = Path(__file__).with_name("favorites.json")
FIELDS = ("src", "id", "name", "summary", "version", "remote")


def load():
    for path in (FILE, DEFAULT):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {(x["src"], x["id"]): {k: x[k] for k in FIELDS if isinstance(x.get(k), str)}
                    | {"classic": x.get("classic") is True}
                    for x in data if x["src"] in ("apt", "flatpak", "snap")
                    and isinstance(x["id"], str) and x["id"] and not x["id"].startswith("-")}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return {}


def save(found):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(list(found.values()), ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(FILE)
