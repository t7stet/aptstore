import threading

import apt
from gi.repository import Adw, GLib, Gtk

import sizes
from backends import human
from cart import FITS, key
from config import NAMES
from deb import command



SNAP_ARGS = {"Install": "install", "Update": "refresh", "Remove": "remove"}


def short(names, limit=200):
    return ", ".join(names[:limit]) + (f" … +{len(names) - limit}" if len(names) > limit else "")


class Batch:
    def no_space(self, need, free):
        self.sound("dialog-error")
        self.alert(self.tr("Not enough disk space"),
                   self.tr("Need {}, free {}").format(sizes.signed(need), sizes.signed(free)))

    def update_all(self):
        jobs = [(i, "Update") for src, found in self.local.items() if self.enabled(src)
                for i in found if i["upgradable"]]
        runtimes = self.runtime_updates and self.enabled("flatpak")
        if not jobs and not runtimes and not self.checking:
            self.alert(self.tr("Update all"), self.tr("No updates. Refresh the lists first."))
            return
        self.batch(jobs, everything=True)

    def batch(self, jobs, everything=False):
        if self.loading or self.previewing or (everything and self.checking):
            self.alert(self.tr("App Store"), self.tr("The list is loading, try again."))
            return
        if not self.online and (everything or any(a != "Remove" for _i, a in jobs)):
            self.alert(self.tr("App Store"), self.tr("No internet connection. Installing and updating are disabled."))
            return
        jobs = [(i, a) for i, a in jobs if FITS[a](i) and self.enabled(i["src"])]
        if any(str(i.get(k, "")).startswith("-") for i, _a in jobs for k in ("id", "remote")):
            self.alert(self.tr("App Store"), self.tr("Invalid package name"))
            return
        groups = {}
        for i, a in jobs:
            groups.setdefault(i["src"], []).append((i, a))
        plan, text = [], []
        if everything:
            if "snap" in groups:
                plan.append((["pkexec", "snap", "refresh"], "snap", 0, "Snap"))
            if "flatpak" in groups or (self.runtime_updates and self.enabled("flatpak")):
                flags = [] if self.interactive else ["-y"]
                plan.append((["flatpak", "update", *flags], "flatpak", 0, "Flatpak"))
                if self.runtime_updates:
                    text.append("Flatpak runtime")
        else:
            for i, a in groups.get("snap", []):
                cmd = ["pkexec", "snap", SNAP_ARGS[a], i["id"]]
                if a == "Install" and i.get("classic"):
                    cmd.append("--classic")
                    text.append(f"⚠ {i['name']}: {self.tr('Classic snap: full access to the system.')}")
                plan.append((cmd, "snap", 0, i["name"]))
            plan += self.flatpak_plan(groups.get("flatpak", []))
        for src, found in groups.items():
            if src != "apt":
                for action in SNAP_ARGS:
                    names = [i["name"] for i, a in found if a == action]
                    if names:
                        text.append(f"{NAMES[src]} · {self.tr(action)}: {short(names)}")
        keys = [key(i) for i, _a in jobs]
        apt_jobs = groups.get("apt", [])
        if everything and apt_jobs:
            args = ["--with-new-pkgs", "upgrade"]
        elif apt_jobs:
            actions = {a for _i, a in apt_jobs}
            if actions == {"Remove"}:
                args = ["remove", "--", *[i["id"] for i, _a in apt_jobs]]
            else:
                upgrade = ["--only-upgrade"] if "Install" not in actions else []
                args = ["install", *upgrade, "--",
                        *[i["id"] + ("-" if a == "Remove" else "") for i, a in apt_jobs]]
        else:
            args = None
        self.previewing = True
        self.spinner.start()

        others = [(i, a) for i, a in jobs if i["src"] != "apt"]

        def work():
            try:
                added, gone, space, download, unknown, needs = [], [], 0, 0, False, []
                if args:
                    test = command("apt-get", "-s", *args)
                    if test.returncode:
                        raise ValueError((test.stderr or test.stdout).strip()[-1500:])
                    lines = [line.split() for line in test.stdout.splitlines()]
                    added = [p[1] for p in lines if p and p[0] == "Inst"]
                    gone = [p[1] for p in lines if p and p[0] == "Remv"]
                    with sizes.LOCK:
                        cache = apt.Cache()
                        vital = [n for n in gone if cache[n].essential
                                 or (cache[n].installed and cache[n].installed.priority == "required")]
                        if vital:
                            raise ValueError(f"{self.tr('Refusing to remove system packages')}: {short(vital)}")
                        space, download = sizes.apt_changes(cache, added, gone)
                    needs = [("/usr", space), ("/var/cache/apt/archives", download)]
                for i, a in others:
                    found = (sizes.flatpak_size if i["src"] == "flatpak" else sizes.snap_size)(i, a)
                    if found is None:
                        unknown = True
                    else:
                        needs.append((sizes.target(i["src"], i.get("scope")), found[1]))
                GLib.idle_add(done, added, gone, download, sizes.check(needs), sum(n for _p, n in needs),
                              unknown, None)
            except Exception as e:
                GLib.idle_add(done, [], [], 0, None, 0, False, str(e))

        def done(added, gone, download, disk, space, unknown, error):
            self.previewing = False
            self.spinner.stop()
            if error:
                self.alert("APT", error)
                return
            level, free, need = disk
            if level == "full":
                self.no_space(need, free)
                return
            if level == "low":
                text.insert(0, f"⚠ {self.tr('Low disk space')}. "
                               f"{self.tr('Need {}, free {}').format(sizes.signed(need), sizes.signed(free))}")
            if unknown:
                text.append("⚠ " + self.tr("Some sizes are unknown, the check is incomplete."))
            if added:
                text.append(f"{self.tr('Will install or update')} ({len(added)}): {short(added)}\n"
                            f"{self.tr('Download')}: {human(download)}")
            if gone:
                text.append(f"⚠ {self.tr('WILL BE REMOVED')} ({len(gone)}): {', '.join(gone)}")
            if args and (added or gone):
                guard = [] if gone or self.interactive else ["--no-remove"]
                plan.append((self.apt_command(guard + args), "apt", download, "APT"))
            text.append(f"{self.tr('Disk usage')}: {sizes.signed(space)}")
            self.ask_batch(jobs, keys, plan, text, bool(gone), everything)

        threading.Thread(target=work, daemon=True).start()

    def flatpak_plan(self, jobs):
        flags = [] if self.interactive else ["-y"]
        groups = {}
        for i, action in jobs:
            verb = {"Install": "install", "Update": "update", "Remove": "uninstall"}[action]
            target = i["remote"] if action == "Install" else f"--{i['scope']}"
            groups.setdefault((verb, target), []).append(i["id"])
        return [(["flatpak", verb, *flags, target, *ids], "flatpak", 0, "Flatpak")
                for (verb, target), ids in groups.items()]

    def ask_batch(self, jobs, keys, plan, text, removes, everything):
        if not plan:
            self.alert(self.tr("App Store"), self.tr("Nothing to do"))
            return
        actions = {a for _i, a in jobs}
        verb = "Update all" if everything else actions.pop() if len(actions) == 1 else "Apply"
        one = jobs[0][0]["name"] if len(jobs) == 1 and not everything else None
        heading = f"{self.tr(verb)}: {one or len(jobs)}?"
        dialog = Adw.MessageDialog(transient_for=self, modal=True, heading=heading)
        label = Gtk.Label(label="\n\n".join(text), wrap=True, xalign=0, yalign=0, selectable=True)
        dialog.set_extra_child(Gtk.ScrolledWindow(child=label, min_content_height=200, min_content_width=420))
        dialog.add_response("cancel", self.tr("Cancel"))
        dialog.add_response("ok", self.tr(verb))
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if removes or verb == "Remove"
                                       else Adw.ResponseAppearance.SUGGESTED)

        def response(_dialog, answer):
            if answer != "ok":
                return
            for cmd, src, total, what in plan:
                self.run(cmd, f"{self.tr(verb)}: {one or what}", src, total)
            self.cart_panel.drop_keys(keys)
            if self.cfg["cart_close_apply"]:
                self.cart_button.set_active(False)

        dialog.connect("response", response)
        dialog.present()
