import http.client
import json
import os
import re
import shutil
import socket
import subprocess
from urllib.parse import quote

from gi.repository import Gdk, GLib

def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000:
            return f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


REPORT = []


def report(text, raw=None):
    for log in REPORT:
        GLib.idle_add(log.write, text)
        GLib.idle_add(log.feed, f"{text}\n" if raw is None else raw)


def output(*cmd):
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=90,
                              env={**os.environ, "LC_ALL": "C.UTF-8"})
        message, lines, raw = f"[{done.returncode}] {done.stderr.strip()}", done.stdout.splitlines(), f"$ {' '.join(cmd)}\n{done.stdout}{done.stderr}[exit {done.returncode}]\n"
    except (OSError, subprocess.TimeoutExpired) as e:
        message, lines, raw = str(e), [], None
    report(f"$ {' '.join(cmd)} {message}", raw)
    return lines


def item(src, ident, name=None, summary="", version="", **extra):
    return {"src": src, "id": ident, "name": name or ident, "summary": summary,
            "version": version, "installed": False, "upgradable": False, **extra}


APP_ID = re.compile(r"^[A-Za-z_][\w-]*(\.[\w-]+){2,}$")


def table(cmd, columns):
    rows = []
    for line in output(*cmd[:2], "--columns=" + ",".join(columns), *cmd[2:]):
        cells = [c.strip() for c in line.split("\t")]
        if APP_ID.match(cells[0]):
            rows.append(dict(zip(columns, cells + [""] * len(columns))))
        elif len(cells) > 1:
            report(f"flatpak: skipped line {line!r}")
    return rows


def online():
    for address in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            socket.create_connection(address, timeout=3).close()
            return True
        except OSError:
            pass
    return False


def flatpak_updates(kind):
    return {r["application"] for r in table(["flatpak", "remote-ls", "--updates", f"--{kind}"], ["application"])}


def flatpak_installed():
    rows = table(["flatpak", "list", "--app"], ["application", "name", "description", "version", "installation"])
    return [item("flatpak", r["application"], r["name"], r["description"], r["version"],
                 scope=r["installation"] if r["installation"] == "user" else "system",
                 installed=True) for r in rows]


def flatpak_catalog():
    rows = table(["flatpak", "remote-ls", "--app"], ["application", "name", "description", "version", "origin"])
    return [item("flatpak", r["application"], r["name"], r["description"], r["version"], remote=r["origin"])
            for r in rows if r["origin"]]


def flatpak_search(query):
    rows = table(["flatpak", "search", "--", query], ["application", "name", "description", "version", "remotes"])
    return [item("flatpak", r["application"], r["name"], r["description"], r["version"],
                 remote=r["remotes"].split(",")[0].strip()) for r in rows if r["remotes"]]


class SnapSocket(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(30)
        self.sock.connect("/run/snapd.socket")


def snapd(path):
    conn = SnapSocket("localhost")
    try:
        conn.request("GET", path)
        body = conn.getresponse().read().decode(errors="replace")
        reply = json.loads(body)
        report(f"snapd GET {path}: {reply.get('status')}", body[:20000] + "\n")
        return reply.get("result") or [] if reply.get("type") == "sync" else []
    except (OSError, ValueError, http.client.HTTPException) as e:
        report(f"snapd {path}: {e}")
        return []
    finally:
        conn.close()


def snap_item(r, **extra):
    return item("snap", r["name"], r.get("title"), r.get("summary", ""), r.get("version", ""),
                classic=r.get("confinement") == "classic", **extra)


def snap_installed():
    return [snap_item(r, installed=True) for r in snapd("/v2/snaps")]


def snap_updates():
    return {r["name"] for r in snapd("/v2/find?select=refresh")}


def snap_search(query):
    return [snap_item(r) for r in snapd("/v2/find?q=" + quote(query))]


def snap_change(name):
    for change in snapd("/v2/changes?select=in-progress"):
        if (change.get("kind") == "refresh-snap" if not name else f'"{name}"' in change.get("summary", "")):
            return change["id"]


def play(sound):
    if shutil.which("canberra-gtk-play"):
        subprocess.Popen(["canberra-gtk-play", "-i", sound], stderr=subprocess.DEVNULL)
    else:
        Gdk.Display.get_default().beep()
