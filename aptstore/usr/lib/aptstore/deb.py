import hashlib
import os
import subprocess
import threading

import apt
import apt_pkg
from gi.repository import Adw, Gio, GLib, Gtk

import sizes


def command(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=90,
                          env={**os.environ, "LC_ALL": "C.UTF-8"})


def digest(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def inspect(path):
    checksum = digest(path)
    meta = command("dpkg-deb", "--show", "--showformat=${Package}\n${Version}\n${Architecture}\n${Description}", path)
    if meta.returncode:
        raise ValueError(meta.stderr.strip())
    name, version, arch, description = meta.stdout.split("\n", 3)
    state = command("dpkg-query", "-W", "-f=${db:Status-Status}\n${Version}", name).stdout.split("\n")
    installed = state[1] if state[0] == "installed" else None
    order = apt_pkg.version_compare(version, installed) if installed else 1
    flags = []
    if installed and order == 0:
        flags.append("--reinstall")
    elif order < 0:
        flags.append("--allow-downgrades")
    test = command("apt-get", "-s", "install", *flags, "--", path)
    if test.returncode:
        raise ValueError((test.stdout + test.stderr).strip())
    plan = [line.split() for line in test.stdout.splitlines()]
    added = [p[1] for p in plan if p and p[0] == "Inst" and p[1].split(":")[0] != name]
    removed = [p[1] for p in plan if p and p[0] == "Remv"]
    with sizes.LOCK:
        space, download = sizes.apt_changes(apt.Cache(), added, removed)
    own = command("dpkg-deb", "-f", path, "Installed-Size").stdout.strip()
    space += int(own) * 1024 if own.isdigit() else 0
    return {"space": space, "download": download, "sha256": checksum, "path": path, "name": name, "version": version, "arch": arch, "description": description,
            "installed": installed, "order": order, "flags": flags,
            "added": added, "removed": removed}


class DebInstaller:
    def choose_deb(self):
        kind = Gtk.FileFilter(name="DEB")
        kind.add_suffix("deb")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(kind)
        dialog = Gtk.FileDialog(title=self.tr("Open DEB package"), filters=filters)

        def chosen(source, result):
            try:
                self.open_deb(source.open_finish(result))
            except GLib.Error:
                pass

        dialog.open(self, None, chosen)

    def open_deb(self, file):
        path = file.get_path()
        if not path or not path.lower().endswith(".deb") or not os.path.isfile(path):
            self.alert("DEB", self.tr("This is not a local .deb file.") + f"\n{path or file.get_uri()}")
            return

        def work():
            try:
                GLib.idle_add(self.ask_deb, inspect(path))
            except (OSError, ValueError, subprocess.TimeoutExpired, apt_pkg.Error) as e:
                GLib.idle_add(self.deb_error, path, str(e))

        threading.Thread(target=work, daemon=True).start()

    def deb_error(self, path, error):
        self.main_log.write(f"{path}\n{error}", "error")
        self.alert("DEB", error[-1500:])

    def ask_deb(self, info):
        t = self.tr
        if not info["installed"]:
            verb = "Install"
        elif info["order"] == 0:
            verb = "Reinstall"
        else:
            verb = "Update" if info["order"] > 0 else "Downgrade"
        text = [f"{info['name']} {info['version']} ({info['arch']})", info["path"],
                info["description"].split("\n")[0]]
        if info["installed"]:
            text.append(f"{t('Installed version')}: {info['installed']}")
        if info["added"]:
            text.append(f"{t('Will install or update')}: {', '.join(info['added'])}")
        if info["removed"]:
            text.append(f"⚠ {t('WILL BE REMOVED')} ({len(info['removed'])}): {', '.join(info['removed'])}")
        text.append("⚠ " + t("A .deb file runs its scripts as root. Install only files from sources you trust."))
        level, free, need = sizes.check([("/usr", info["space"]), ("/var/cache/apt/archives", info["download"])])
        if level == "full":
            self.no_space(need, free)
            return
        text.append(f"{t('Disk usage')}: {sizes.signed(info['space'])}")
        if level == "low":
            text.append(f"⚠ {t('Low disk space')}. {t('Need {}, free {}').format(sizes.signed(need), sizes.signed(free))}")
        dialog = Adw.MessageDialog(transient_for=self, modal=True, heading=f"{t(verb)}: {info['name']}?")
        label = Gtk.Label(label="\n\n".join(text), wrap=True, xalign=0, yalign=0, selectable=True)
        dialog.set_extra_child(Gtk.ScrolledWindow(child=label, min_content_height=220, min_content_width=420))
        dialog.add_response("cancel", t("Cancel"))
        dialog.add_response("ok", t(verb))
        risky = info["removed"] or info["order"] < 0
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if risky
                                       else Adw.ResponseAppearance.SUGGESTED)

        def response(_dialog, answer):
            if answer != "ok":
                return
            try:
                same = digest(info["path"]) == info["sha256"]
            except OSError:
                same = False
            if not same:
                self.alert("DEB", t("The file changed after it was checked."))
                return
            guard = [] if info["removed"] or self.interactive else ["--no-remove"]
            cmd = self.apt_command(guard + info["flags"] + ["install", "--", info["path"]])
            self.run(cmd, f"{t(verb)}: {info['name']}", "apt")

        dialog.connect("response", response)
        dialog.present()
