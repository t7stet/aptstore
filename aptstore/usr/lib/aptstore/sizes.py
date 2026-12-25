import os
import re
import shutil
import threading
from pathlib import Path
from urllib.parse import quote

import apt
from gi.repository import GLib

from backends import human, output, snapd

LOW_SPACE = 2_000_000_000
LOCK = threading.Lock()
SIZE_RE = re.compile(r"([\d.,]+)\s*(bytes|[kKMGT]B)")
UNITS = {"bytes": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}


def parse_size(text):
    match = SIZE_RE.search(text.replace("\xa0", " "))
    return int(float(match[1].replace(",", ".")) * UNITS[match[2]]) if match else None


def fields(lines):
    return {k.strip(): v.strip() for k, _, v in (line.partition(":") for line in lines)}


def flatpak_size(i, action):
    scope = i.get("scope", "system")
    if action == "Remove":
        size = parse_size(fields(output("flatpak", "info", f"--{scope}", i["id"])).get("Installed", ""))
        return None if size is None else (-size, -size, 0)
    remote = i.get("remote") or fields(output("flatpak", "info", f"--{scope}", i["id"])).get("Origin")
    if not remote or remote.startswith("-"):
        return None
    info = fields(output("flatpak", "remote-info", remote, i["id"]))
    own, download = parse_size(info.get("Installed", "")), parse_size(info.get("Download", ""))
    if own is None:
        return None
    total, runtime = own, info.get("Runtime", "")
    if runtime and not runtime.startswith("-") and not output("flatpak", "info", runtime):
        extra = fields(output("flatpak", "remote-info", remote, "runtime/" + runtime))
        total += parse_size(extra.get("Installed", "")) or 0
        download = (download or 0) + (parse_size(extra.get("Download", "")) or 0)
    return own, total, download or 0


def snap_size(i, action):
    if action == "Remove" or i["installed"] and action != "Update":
        found = [r for r in snapd("/v2/snaps") if r["name"] == i["id"]]
        size = found[0].get("installed-size") if found else None
        return None if size is None else (-size, -size, 0)
    found = snapd("/v2/find?name=" + quote(i["id"]))
    size = found[0].get("download-size") if found else None
    return None if size is None else (size, size, size)


def apt_one(cache, i, action):
    cache.clear()
    package = cache[i["id"]]
    if action == "Remove":
        own = -package.installed.installed_size
        package.mark_delete()
    else:
        own = package.candidate.installed_size
        package.mark_install()
    return own, cache.required_space, cache.required_download


def apt_total(cache, jobs):
    cache.clear()
    with cache.actiongroup():
        for i, action in jobs:
            package = cache[i["id"]]
            package.mark_delete() if action == "Remove" else package.mark_install()
    return cache.required_space, cache.required_download


def apt_changes(cache, added, removed):
    space = download = 0
    for name in added:
        package = cache[name] if name in cache else None
        if package and package.candidate:
            old = package.installed.installed_size if package.installed else 0
            space += package.candidate.installed_size - old
            download += package.candidate.size
    for name in removed:
        if name in cache and cache[name].installed:
            space -= cache[name].installed.installed_size
    return space, download


def target(src, scope=None):
    if src == "flatpak":
        return str(Path(GLib.get_user_data_dir()) / "flatpak") if scope == "user" else "/var/lib/flatpak"
    return "/var/lib/snapd" if src == "snap" else "/usr"


def existing(path):
    path = Path(path)
    while not path.exists():
        path = path.parent
    return str(path)


def check(needs):
    disks = {}
    for path, size in needs:
        real = existing(path)
        disk = disks.setdefault(os.stat(real).st_dev, [real, 0])
        disk[1] += max(0, size)
    worst = ("ok", shutil.disk_usage("/").free, 0)
    for path, need in disks.values():
        if not need:
            continue
        free = shutil.disk_usage(path).free
        level = "full" if need >= free else "low" if free - need < LOW_SPACE else "ok"
        if level == "full":
            return level, free, need
        if level == "low" or worst[0] == "ok":
            worst = (level, free, need)
    return worst


def signed(size):
    return ("−" if size < 0 else "") + human(abs(size))
