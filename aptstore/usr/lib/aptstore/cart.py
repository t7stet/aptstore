import json
import threading

import apt

from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango

import sizes
from animations import fade_in, spring
from config import NAMES

ACTIONS = {"Install": "list-add-symbolic", "Update": "software-update-available-symbolic",
           "Remove": "user-trash-symbolic"}
SECTION_ICONS = {**ACTIONS, None: "dialog-question-symbolic"}
SOURCE_ICONS = {"apt": "package-x-generic-symbolic",
                "flatpak": "application-x-executable-symbolic",
                "snap": "application-x-executable-symbolic"}
FITS = {None: lambda i: True, "Install": lambda i: not i["installed"],
        "Update": lambda i: i["upgradable"], "Remove": lambda i: i["installed"]}
SHOWN = 100
TOTAL_LIMIT = 300


def key(i):
    return json.dumps([i["src"], i["id"], i.get("scope")])


class Cart(Gtk.Box):
    def __init__(self, window, entries):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0, width_request=340,
                         margin_start=8, margin_end=8, margin_top=8, margin_bottom=8)
        self.add_css_class("card")
        self.set_hexpand(False)
        self.connect("map", lambda *_a: self.pulse())
        self.window, self.entries = window, entries
        self.known, self.boxes, self.sections, self.pending = {}, {}, {}, False
        self.shown_keys = set()
        self.size_cache, self.size_labels, self.generation, self.timer = {}, {}, 0, 0
        t = window.tr

        head = Gtk.Box(spacing=10, margin_start=12, margin_end=12, margin_top=12, margin_bottom=10)
        self.icon = Gtk.Image(icon_name="view-list-symbolic", pixel_size=24)
        self.icon.add_css_class("accent")
        head.append(self.icon)
        self.title = Gtk.Label(xalign=0, hexpand=True)
        self.title.add_css_class("title-4")
        head.append(self.title)
        clear = Gtk.Button(icon_name="edit-clear-symbolic", tooltip_text=t("Clear"),
                           valign=Gtk.Align.CENTER)
        clear.add_css_class("flat")
        clear.connect("clicked", lambda *_a: self.drop_keys(list(self.entries)))
        head.append(clear)
        self.append(head)
        self.append(Gtk.Separator())

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for action in FITS:
            section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            section.add_css_class("card")
            top = Gtk.Box(spacing=8, margin_start=10, margin_end=10, margin_top=8)
            top.append(Gtk.Image(icon_name=SECTION_ICONS[action], pixel_size=16))
            label = Gtk.Label(xalign=0, hexpand=True)
            label.add_css_class("heading")
            top.append(label)
            if action:
                move = Gtk.Button(icon_name="object-select-symbolic", tooltip_text=t("All here"),
                                  valign=Gtk.Align.CENTER)
                move.add_css_class("flat")
                move.connect("clicked", lambda _b, a=action: self.assign_all(a))
                top.append(move)
            rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=6,
                           margin_end=6, margin_bottom=8)
            section.append(top)
            section.append(rows)
            target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
            target.connect("drop", self.on_drop, action)
            section.add_controller(target)
            body.append(section)
            self.sections[action] = (section, label, rows)

        self.append(Gtk.ScrolledWindow(child=body, vexpand=True,
                                        hscrollbar_policy=Gtk.PolicyType.NEVER,
                                        margin_start=12, margin_end=12, margin_top=12))

        self.summary = Gtk.Label(xalign=0, wrap=True, margin_start=12, margin_end=12, margin_top=8)
        self.append(self.summary)

        self.apply = Gtk.Button(margin_start=12, margin_end=12, margin_top=8, margin_bottom=12)
        self.apply.set_child(Adw.ButtonContent(label=t("Apply"),
                                                icon_name="object-select-symbolic"))
        self.apply.add_css_class("suggested-action")
        self.apply.add_css_class("pill")
        self.apply.connect("clicked", lambda *_a: window.batch(
            [(i, a) for i, a in self.entries.values() if a]))
        self.append(self.apply)
        self.render()

    def draggable(self, widget, i):
        self.known[key(i)] = i
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect("prepare", lambda *_a: Gdk.ContentProvider.new_for_value(key(i)))
        source.connect("drag-begin", lambda _s, drag: self.drag_begin(drag, i))
        source.connect("drag-end", lambda *_a: self.gray(None))
        source.connect("drag-cancel", lambda *_a: self.gray(None))
        widget.add_controller(source)

    def drag_begin(self, drag, i):
        label = Gtk.Label(label=f"{NAMES[i['src']]} - {i['name']}", margin_start=12, margin_end=12,
                          margin_top=8, margin_bottom=8)
        card = Gtk.Box()
        card.add_css_class("card")
        card.add_css_class("background")
        card.append(label)
        Gtk.DragIcon.get_for_drag(drag).set_child(card)
        self.gray(i)

    def gray(self, i):
        for action, (section, _label, _rows) in self.sections.items():
            section.set_sensitive(i is None or FITS[action](i))

    def on_drop(self, _target, value, _x, _y, action):
        self.gray(None)
        i = self.entries[value][0] if value in self.entries else self.known.get(value)
        if i is None or not FITS[action](i):
            return False
        self.entries[value] = [i, action]
        self.changed()
        return True

    def assign(self, k, action):
        entry = self.entries.get(k)
        if entry and FITS[action](entry[0]):
            entry[1] = action
            self.changed()

    def assign_all(self, action):
        for entry in self.entries.values():
            if entry[1] is None and FITS[action](entry[0]):
                entry[1] = action
        self.changed()

    def add(self, items):
        for i in items:
            self.entries.setdefault(key(i), [i, None])
        self.changed()

    def drop_keys(self, keys):
        for k in keys:
            self.entries.pop(k, None)
        self.changed()

    def checkbox(self, lst, i):
        box = Gtk.CheckButton(active=key(i) in self.entries, valign=Gtk.Align.CENTER)
        box.connect("toggled", lambda b: None if b.get_active() == (key(i) in self.entries)
                    else self.add([i]) if b.get_active() else self.drop_keys([key(i)]))
        self.boxes.setdefault(lst, []).append((box, i))
        return box

    def sync(self, local):
        found = {key(i): i for items in local.values() for i in items}
        for k, entry in list(self.entries.items()):
            if k in found:
                entry[0] = found[k]
            elif entry[0]["installed"]:
                del self.entries[k]
                continue
            if not FITS[entry[1]](entry[0]):
                entry[1] = None
        self.changed()

    def changed(self):
        if not self.pending:
            self.pending = True
            GLib.idle_add(self.render)

    def pulse(self):
        self.icon.set_opacity(0.4)
        spring(self.icon, 0.4, 1.0, self.icon.set_opacity)

    def render(self):
        self.pending = False
        t = self.window.tr
        old_keys = self.shown_keys
        new_keys = set(self.entries) - old_keys
        self.shown_keys = set(self.entries)

        for pairs in self.boxes.values():
            for box, i in pairs:
                box.set_active(key(i) in self.entries)
        groups = {action: [] for action in FITS}
        for k, (i, action) in self.entries.items():
            groups[action].append((k, i))
        self.size_labels = {}
        for action, (_section, label, rows) in self.sections.items():
            label.set_text(f"{t(action or 'No action')} ({len(groups[action])})")
            while rows.get_first_child():
                rows.remove(rows.get_first_child())
            for k, i in groups[action][:SHOWN]:
                row = self.row(k, i, action)
                rows.append(row)
                if k in new_keys:
                    row.set_opacity(0)
                    fade_in(row)
            if len(groups[action]) > SHOWN:
                rows.append(Gtk.Label(label=f"+ {len(groups[action]) - SHOWN}", xalign=0))
        self.title.set_text(f"{t('Cart')}: {len(self.entries)}")
        self.apply.set_sensitive(any(a for _i, a in self.entries.values()))
        if new_keys:
            self.pulse()
        self.window.cart_changed()
        self.schedule_sizes()
        return False

    def row(self, k, i, current):
        row = Gtk.Box(spacing=4)
        row.append(Gtk.Image(icon_name=SOURCE_ICONS.get(i["src"], "package-x-generic-symbolic"),
                             pixel_size=16))
        name = Gtk.Label(label=i["name"], xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                         tooltip_text=f"{NAMES[i['src']]} · {i['id']}")
        size = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        size.add_css_class("caption")
        size.add_css_class("dim-label")
        self.size_labels[k] = size
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        info.append(name)
        info.append(size)
        row.append(info)
        for action, icon in ACTIONS.items():
            button = Gtk.ToggleButton(icon_name=icon, active=action == current,
                                      sensitive=FITS[action](i),
                                      tooltip_text=self.window.tr(action))
            button.add_css_class("flat")
            button.connect("toggled",
                           lambda b, a=action: self.assign(k, a if b.get_active() else None))
            row.append(button)
        close = Gtk.Button(icon_name="window-close-symbolic")
        close.add_css_class("flat")
        close.connect("clicked", lambda *_a: self.drop_keys([k]))
        row.append(close)
        self.draggable(row, i)
        return row

    def schedule_sizes(self):
        self.generation += 1
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(300, self.estimate)

    def reset_sizes(self):
        self.size_cache.clear()
        self.schedule_sizes()

    def estimate(self):
        self.timer = 0
        ticket, t = self.generation, self.window.tr
        jobs = [(k, i, a or ("Remove" if i["installed"] else "Install")) for k, (i, a) in self.entries.items()]
        shown = [job for job in jobs if job[0] in self.size_labels]
        for k, _i, _a in shown:
            self.size_labels[k].set_text(t("Calculating size…"))
        self.summary.set_visible(bool(jobs))
        self.summary.set_text(t("Calculating size…"))
        self.summary.remove_css_class("error")
        self.summary.remove_css_class("warning")
        if jobs:
            threading.Thread(target=self.measure, args=(ticket, jobs, shown), daemon=True).start()
        return False

    def measure(self, ticket, jobs, shown):
        results, total, cache = {}, None, None
        apt_jobs = [(i, a) for _k, i, a in jobs if i["src"] == "apt"]
        with sizes.LOCK:
            try:
                cache = apt.Cache() if apt_jobs else None
            except Exception:
                pass
            for k, i, action in shown:
                if ticket != self.generation:
                    return
                memo = (k, action, i["installed"])
                if memo not in self.size_cache:
                    try:
                        self.size_cache[memo] = (sizes.apt_one(cache, i, action) if i["src"] == "apt" else
                                                 (sizes.flatpak_size if i["src"] == "flatpak"
                                                  else sizes.snap_size)(i, action))
                    except Exception:
                        self.size_cache[memo] = None
                results[k] = self.size_cache[memo]
                GLib.idle_add(self.show_size, ticket, k, i["src"], results[k])
            if len(jobs) <= TOTAL_LIMIT:
                try:
                    space, download = sizes.apt_total(cache, apt_jobs) if apt_jobs else (0, 0)
                    needs = [("/usr", space), ("/var/cache/apt/archives", download)]
                    unknown = False
                    for k, i, action in jobs:
                        if i["src"] != "apt":
                            found = results.get(k)
                            unknown = unknown or found is None
                            if found:
                                needs.append((sizes.target(i["src"], i.get("scope")), found[1]))
                                space += found[1]
                    total = (space, sizes.check(needs), unknown)
                except Exception:
                    pass
        GLib.idle_add(self.show_total, ticket, total)

    def show_size(self, ticket, k, src, found):
        label, t = self.size_labels.get(k), self.window.tr
        if ticket != self.generation or not label:
            return
        if found is None:
            label.set_text(t("Size unknown"))
            return
        own, full, _download = found
        extra = full - own
        label.set_text(sizes.signed(own) + (f" (+{sizes.signed(extra)})" if extra > 0 else ""))
        label.set_tooltip_text(f"{t('With dependencies')}: {sizes.signed(full)}")

    def show_total(self, ticket, total):
        if ticket != self.generation:
            return
        t = self.window.tr
        if total is None:
            self.summary.set_text(t("Size unknown"))
            return
        space, (level, free, _need), unknown = total
        lines = [f"{t('Disk usage')}: {sizes.signed(space)}", f"{t('Free')}: {sizes.signed(free)}"]
        if level != "ok":
            lines.append("⚠ " + t("Not enough disk space" if level == "full" else "Low disk space"))
            self.summary.add_css_class("error" if level == "full" else "warning")
        if unknown:
            lines.append(t("Some sizes are unknown, the check is incomplete."))
        self.summary.set_text("\n".join(lines))
        if level == "full":
            self.apply.set_sensitive(False)
