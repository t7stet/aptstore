import json
import re
import shutil
import threading
from pathlib import Path

import apt
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from animations import apply, fade_in, spring
from batch import Batch
from cart import Cart, key
from backends import REPORT, output, flatpak_catalog, flatpak_installed, flatpak_search, flatpak_updates, online, snap_updates, human, item, snap_installed, snap_search
import favorites
from config import ABOUT, CATEGORIES, CONFIG, NAMES, RU, load_config
from deb import DebInstaller
from operations import Operations
from tasks import LogView

WARN_SELECT = 50


class Store(Batch, DebInstaller, Operations, Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, default_width=1200, default_height=990)
        self.cfg = load_config()
        self.quitting = self.previewing = False
        self.source_ids = {}
        self.local = {"apt": [], "flatpak": [], "snap": []}
        self.remote = []
        self.tasks = []
        self.view = None
        self.interactive = False
        self.loading = self.checking = self.online = self.runtime_updates = False
        self.entries, self.pool, self.inst_found = {}, [], []
        self.cart_shown = self.cfg["cart_open_start"]
        self.picked = {"installed": set(), "store": set()}
        self.pages = {"installed": 0, "store": 0}
        self.filters = {}
        self.favorites = favorites.load()
        self.catalog = None
        self.online = None
        self.reload_id = 0
        self.search_id = 0
        self.timer = 0
        self.connect("close-request", self.on_close)
        apply(self.cfg["animations"])
        self.build_panel()
        self.main_log = LogView(self.tr("Store"))
        self.add_tab(self.main_log, pinned=True)
        REPORT.append(self.main_log)
        self.build()
        self.reload()
        if not shutil.which("pkexec"):
            self.main_log.write(self.tr("pkexec not found"), "error")
            GLib.idle_add(self.alert, "pkexec", self.tr("pkexec not found"))

    def tr(self, text):
        return RU.get(text, text) if self.cfg["lang"] == "ru" else text

    def enabled(self, src):
        return self.cfg[src] and (src == "apt" or shutil.which(src) is not None)

    def build(self, page="store"):
        t = self.tr
        self.set_title(t("APT Store"))
        self.select_buttons, self.pagers = {}, {}
        self.cart_panel = Cart(self, self.entries)
        self.cart_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
            transition_duration=280,
            reveal_child=self.cart_shown,
            child=self.cart_panel)
        self.stack = Adw.ViewStack(vexpand=True, hexpand=True)
        self.stack.add_titled_with_icon(self.build_installed(), "installed", t("Installed"), "drive-harddisk-symbolic")
        self.stack.add_titled_with_icon(self.build_store(), "store", t("Store"), "system-software-install-symbolic")
        self.stack.add_titled_with_icon(self.build_settings(), "settings", t("Settings"), "emblem-system-symbolic")
        self.stack.set_visible_child_name(page)
        self.stack.connect("notify::visible-child", lambda stack, _p: fade_in(stack.get_visible_child()))
        header = Adw.HeaderBar(title_widget=Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=t("Refresh"))
        refresh.connect("clicked", lambda *_a: self.refresh_lists())
        header.pack_start(refresh)
        opener = Gtk.Button(icon_name="document-open-symbolic", tooltip_text=t("Open DEB package"))
        opener.connect("clicked", lambda *_a: self.choose_deb())
        header.pack_start(opener)
        toggle = Gtk.ToggleButton(active=self.cart_shown, tooltip_text=t("Cart"))
        toggle.set_child(Adw.ButtonContent(label=t("Cart"),
                                           icon_name="view-list-symbolic"))
        toggle.connect("toggled", self.on_cart)
        header.pack_end(toggle)
        self.cart_button, self.cart_count = toggle, len(self.entries)
        self.offline = Gtk.Label(label=t("No internet connection. Installing and updating are disabled."),
                                 wrap=True, visible=self.online is False)
        self.offline.add_css_class("warning")
        if self.view:
            self.view.remove(self.panel)
        self.view = Adw.ToolbarView(content=self.box(self.stack, self.cart_revealer, vertical=False, spacing=0))
        self.view.add_top_bar(header)
        self.view.add_top_bar(self.offline)
        self.view.add_bottom_bar(self.panel)
        self.set_content(self.view)
        self.on_toggle_log(self.log_btn)
        self.copy_btn.set_label(t("Copy log"))
        self.raw_btn.set_label(t("Raw output"))
        self.close_btn.set_tooltip_text(t("Close all tabs"))
        self.cancel_btn.set_tooltip_text(t("Cancel operation"))
        self.show_state()

    def on_cart(self, button):
        self.cart_shown = button.get_active()
        self.cart_revealer.set_reveal_child(self.cart_shown)

    def cart_changed(self):
        button = getattr(self, "cart_button", None)
        if not button:
            return
        count, before = len(self.entries), self.cart_count
        self.cart_count = count
        if count > before:
            fade_in(button.get_child())
        if not before and count and self.cfg["cart_auto_open"]:
            button.set_active(True)
        elif before and not count and self.cfg["cart_close_empty"]:
            button.set_active(False)
        for view, keys in self.picked.items():
            keys.intersection_update(self.entries)
            self.label_select(view)

    def select_bar(self, view, items, update_all=False):
        button = self.select_buttons[view] = Gtk.Button()
        button.connect("clicked", lambda *_a: self.toggle_select(view, items()))
        self.label_select(view)
        bar = self.box(button, vertical=False)
        if update_all:
            button = Gtk.Button(label=self.tr("Update all"))
            button.connect("clicked", lambda *_a: self.update_all())
            bar.append(button)
        return bar

    def label_select(self, view):
        if view in self.select_buttons:
            self.select_buttons[view].set_label(self.tr("Deselect all" if self.picked[view] else "Select all"))

    def toggle_select(self, view, items):
        if self.picked[view]:
            keys = list(self.picked[view])
            self.picked[view].clear()
            self.cart_panel.drop_keys(keys)
        else:
            items = list(items)

            def add():
                self.picked[view] = {key(i) for i in items} - set(self.entries)
                self.cart_panel.add(items)
                self.label_select(view)

            if len(items) <= WARN_SELECT:
                add()
                return
            dialog = Adw.MessageDialog(transient_for=self, modal=True,
                                       heading=self.tr("Add {} packages to the cart?").format(len(items)),
                                       body=self.tr("That is a lot. Installing or removing them all can take a long time and change the system considerably."))
            dialog.add_response("cancel", self.tr("Cancel"))
            dialog.add_response("ok", self.tr("Add"))
            dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.connect("response", lambda _d, answer: add() if answer == "ok" else None)
            self.sound("dialog-warning")
            dialog.present()
            return
        self.label_select(view)

    def pager(self, view):
        previous = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=self.tr("Previous page"))
        previous.connect("clicked", lambda *_a: self.turn(view, -1))
        following = Gtk.Button(icon_name="go-next-symbolic", tooltip_text=self.tr("Next page"))
        following.connect("clicked", lambda *_a: self.turn(view, 1))
        label = Gtk.Label()
        bar = self.box(previous, label, following, vertical=False, spacing=12)
        bar.set_halign(Gtk.Align.CENTER)
        self.pagers[view] = (bar, previous, label, following)
        return bar

    def turn(self, view, step):
        self.pages[view] += step
        self.show_page(view)
        lst = self.inst_list if view == "installed" else self.store_list
        lst.get_ancestor(Gtk.ScrolledWindow).get_vadjustment().set_value(0)

    def show_page(self, view):
        lst, items = ((self.inst_list, self.inst_found) if view == "installed"
                      else (self.store_list, self.pool))
        size = self.cfg["page_size"]
        total = max(1, (len(items) + size - 1) // size)
        page = self.pages[view] = max(0, min(self.pages[view], total - 1))
        self.fill(lst, items[page * size:(page + 1) * size])
        bar, previous, label, following = self.pagers[view]
        bar.set_visible(total > 1)
        previous.set_sensitive(page > 0)
        following.set_sensitive(page < total - 1)
        label.set_text(self.tr("Page {} of {}").format(page + 1, total))

    def new_filter(self, view, value):
        if self.filters.get(view) != value:
            self.filters[view] = value
            self.pages[view] = 0

    def box(self, *children, vertical=True, spacing=8, margin=0):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                      spacing=spacing, margin_start=margin, margin_end=margin,
                      margin_top=margin, margin_bottom=margin)
        for child in children:
            box.append(child)
        return box

    def listbox(self):
        lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        lst.add_css_class("boxed-list")
        return lst

    def scrolled(self, child):
        return Gtk.ScrolledWindow(vexpand=True, child=Adw.Clamp(maximum_size=800, child=child))

    def source_dropdown(self, callback):
        self_ids = [None] + [s for s in NAMES if self.enabled(s)]
        drop = Gtk.DropDown.new_from_strings([self.tr("All sources")] + [NAMES[s] for s in self_ids[1:]])
        drop.connect("notify::selected", lambda *_a: callback())
        self.source_ids[drop] = self_ids
        return drop

    def build_installed(self):
        self.inst_search = Gtk.SearchEntry(placeholder_text=self.tr("Search…"), hexpand=True)
        self.inst_search.connect("search-changed", lambda *_a: self.show_installed())
        self.inst_source = self.source_dropdown(self.show_installed)
        self.updates_only = Gtk.ToggleButton(label=self.tr("Updates only"))
        self.updates_only.connect("toggled", lambda *_a: self.show_installed())
        self.disks = self.listbox()
        self.inst_list = self.listbox()
        bar = self.box(self.inst_search, self.inst_source, self.updates_only, vertical=False)
        return self.scrolled(self.box(self.disks, bar, self.select_bar("installed", lambda: self.inst_found, True), self.inst_list, self.pager("installed"), margin=12))

    def build_store(self):
        self.search = Gtk.SearchEntry(placeholder_text=self.tr("Search…"), hexpand=True)
        self.search_text = ""
        self.search.connect("search-changed", lambda *_a: self.on_search())
        self.store_source = self.source_dropdown(self.schedule_search)
        self.category = Gtk.DropDown.new_from_strings([self.tr(c[0]) for c in CATEGORIES])
        self.category.connect("notify::selected", lambda *_a: self.schedule_search())
        self.store_list = self.listbox()
        self.store_list.set_placeholder(Gtk.Label(label=self.tr("Nothing found"), margin_top=24, margin_bottom=24))
        self.spinner = Gtk.Spinner()
        bar = self.box(self.search, self.store_source, self.category, self.spinner, vertical=False)
        return self.scrolled(self.box(bar, self.select_bar("store", lambda: self.pool), self.store_list, self.pager("store"), margin=12))

    def build_settings(self):
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=200, vexpand=True)
        stack.add_titled(self.build_general(), "general", self.tr("General"))
        stack.add_titled(self.build_about(), "about", self.tr("About"))
        switcher = Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER, margin_top=12)
        return self.box(switcher, stack)

    def build_about(self):
        data = {"name": "APT Store", "version": "1.0", "icon": "system-software-install"}
        try:
            data.update(json.loads(ABOUT.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError) as e:
            self.main_log.write(f"about.json: {e}", "warn")

        def value(key):
            found = data.get(key, "")
            if isinstance(found, dict):
                found = found.get(self.cfg["lang"], found.get("en", ""))
            return str(found)

        icon = value("icon")
        if not Gtk.IconTheme.get_for_display(self.get_display()).has_icon(icon):
            icon = "system-software-install"
        head = Adw.StatusPage(icon_name=icon,
                              title=GLib.markup_escape_text(value("name")),
                              description=GLib.markup_escape_text(value("description")))
        image = ABOUT.parent / (value("image") or "about.png")
        if image.is_file():
            try:
                head.set_paintable(Gdk.Texture.new_from_filename(str(image)))
            except GLib.Error as e:
                self.main_log.write(f"{image}: {e.message}", "warn")

        rows = self.listbox()
        for key, label in (("version", "Version"), ("developer", "Developer"),
                           ("license", "License"), ("website", "Website"),                            
                           ("repository", "Repository"), ("telegram", "Telegram")):
            if value(key):
                row = Adw.ActionRow(use_markup=False)
                row.set_title(self.tr(label))
                row.set_subtitle(value(key))
                row.set_subtitle_selectable(True)
                rows.append(row)

        links = []
        websites = data.get("websites", [])
        if isinstance(websites, dict):
            links.extend(websites.items())
        elif isinstance(websites, list):
            links.extend((u, u) for u in websites)

        for label, url in links:
            if not str(url).startswith(("https://", "http://")):
                continue
            row = Adw.ActionRow(use_markup=False)
            row.set_title(self.tr(label))
            row.set_subtitle(url)
            row.set_subtitle_selectable(True)
            row.set_activatable(True)
            row.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
            row.connect("activated", lambda *_a, u=url: Gtk.UriLauncher.new(u).launch(self, None, None))
            rows.append(row)

        return self.scrolled(self.box(head, rows, margin=12))
    def build_general(self):
        page = Adw.PreferencesPage()
        general = Adw.PreferencesGroup()
        self.lang_row = Adw.ComboRow(title=self.tr("Language"),
                                     model=Gtk.StringList.new(["Русский", "English"]),
                                     selected=0 if self.cfg["lang"] == "ru" else 1)
        self.lang_row.connect("notify::selected", self.on_language)
        general.add(self.lang_row)
        sources = Adw.PreferencesGroup(title=self.tr("Sources"))
        for src, name in NAMES.items():
            found = src == "apt" or shutil.which(src) is not None
            row = Adw.ActionRow(title=name, subtitle="" if found else self.tr("Not installed in the system"))
            switch = Gtk.Switch(active=found and self.cfg[src], sensitive=found, valign=Gtk.Align.CENTER)
            switch.connect("notify::active", self.on_source, src)
            row.add_suffix(switch)
            sources.add(row)
        actions = Adw.PreferencesGroup()
        commands = [("Update APT lists", None, "apt"), ("Repair dpkg", ["pkexec", "dpkg", "--configure", "-a"], "apt")]
        if shutil.which("flatpak"):
            commands.append(("Add Flathub", ["flatpak", "remote-add", "--if-not-exists", "flathub",
                             "https://dl.flathub.org/repo/flathub.flatpakrepo"], "flatpak"))
        for title, cmd, src in commands:
            row = Adw.ActionRow(title=self.tr(title))
            button = Gtk.Button(label=self.tr("Run"), valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, c=cmd, n=title, x=src: self.run(c or self.apt_command(["update"]), self.tr(n), x) if self.online or n == "Repair dpkg" else self.alert(
                self.tr("App Store"), self.tr("No internet connection. Installing and updating are disabled.")))
            row.add_suffix(button)
            actions.add(row)
        row = Adw.ActionRow(title=self.tr("Interactive input"))
        switch = Gtk.Switch(active=self.interactive, valign=Gtk.Align.CENTER)
        switch.connect("notify::active", self.on_interactive)
        row.add_suffix(switch)
        general.add(row)
        row = Adw.ActionRow(title=self.tr("Sounds"))
        switch = Gtk.Switch(active=self.cfg["sounds"], valign=Gtk.Align.CENTER)
        switch.connect("notify::active", self.on_sounds)
        row.add_suffix(switch)
        general.add(row)
        row = Adw.ActionRow(title=self.tr("Animations"))
        switch = Gtk.Switch(active=self.cfg["animations"], valign=Gtk.Align.CENTER)
        switch.connect("notify::active", self.on_animations)
        row.add_suffix(switch)
        general.add(row)
        cart = Adw.PreferencesGroup()
        menu = Adw.ExpanderRow(title=self.tr("Cart behavior"))
        for name, title in (("cart_auto_open", "Open when the first package is added"),
                            ("cart_open_start", "Open at startup"),
                            ("cart_close_empty", "Close when emptied"),
                            ("cart_close_apply", "Close after applying")):
            row = Adw.ActionRow(title=self.tr(title))
            switch = Gtk.Switch(active=self.cfg[name], valign=Gtk.Align.CENTER)
            switch.connect("notify::active", self.on_cart_option, name)
            row.add_suffix(switch)
            menu.add_row(row)
        cart.add(menu)
        row = Adw.ActionRow(title=self.tr("Packages per page"))
        spin = Gtk.SpinButton.new_with_range(25, 500, 25)
        spin.set_value(self.cfg["page_size"])
        spin.set_valign(Gtk.Align.CENTER)
        spin.connect("value-changed", self.on_page_size)
        row.add_suffix(spin)
        general.add(row)
        for group in (general, cart, sources, actions):
            page.add(group)
        return page

    def build_panel(self):
        self.stage = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.progress = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
        self.percent = Gtk.Label(label="0%", width_chars=5)
        self.log_btn = Gtk.ToggleButton()
        self.log_btn.connect("toggled", self.on_toggle_log)
        self.tabs = Adw.TabView()
        self.tabs.connect("notify::selected-page", lambda *_a: self.show_state())
        self.tabs.connect("close-page", self.on_close_page)
        self.tab_bar = Adw.TabBar(view=self.tabs, autohide=False, expand_tabs=False)
        self.raw_btn = Gtk.ToggleButton()
        self.raw_btn.connect("toggled", lambda b: [x.set_raw(b.get_active()) for x in self.tasks])
        self.copy_btn = Gtk.Button(halign=Gtk.Align.END)
        self.copy_btn.connect("clicked", lambda *_a: self.get_clipboard().set(self.current().text()))
        self.close_btn = Gtk.Button(icon_name="edit-clear-all-symbolic", halign=Gtk.Align.END)
        self.close_btn.connect("clicked", lambda *_a: self.close_all())
        self.revealer = Gtk.Revealer(transition_duration=250,
                                     transition_type=Gtk.RevealerTransitionType.SLIDE_UP, child=self.box(self.tab_bar, self.tabs, self.box(self.raw_btn, self.close_btn, self.copy_btn, vertical=False)))
        self.meter = self.box(self.progress, self.percent, vertical=False)
        self.meter.set_hexpand(True)
        self.cancel_btn = Gtk.Button(icon_name="process-stop-symbolic")
        self.cancel_btn.connect("clicked", lambda *_a: self.cancel())
        self.log_btn.set_halign(Gtk.Align.END)
        self.log_btn.set_hexpand(True)
        row = self.box(self.meter, self.log_btn, self.cancel_btn, vertical=False)
        self.panel = self.box(self.stage, row, self.revealer, margin=8)

    def add_tab(self, task, pinned=False):
        self.tasks.append(task)
        task.tab = self.tabs.append_pinned(task.page) if pinned else self.tabs.append(task.page)
        task.tab.set_title(task.title)
        task.tab.set_tooltip(task.title)
        task.set_raw(self.raw_btn.get_active())
        self.mark(task, "system-software-install" if pinned else "content-loading")
        self.tabs.set_selected_page(task.tab)

    def mark(self, task, icon):
        task.tab.set_icon(Gio.ThemedIcon.new(icon + "-symbolic"))

    def on_close_page(self, view, page):
        task = next(x for x in self.tasks if x.page is page.get_child())
        done = task.state == "done" and task is not self.main_log
        if done:
            self.tasks.remove(task)
        view.close_page_finish(page, done)
        if not done and task is not self.main_log:
            self.ask_close([task])
        return True

    def close_all(self):
        others = [x for x in self.tasks if x is not self.main_log]
        busy = [x for x in others if x.state != "done"]
        if busy:
            self.ask_close(busy, others)
        else:
            self.close_tabs(others)

    def close_tabs(self, tasks):
        for task in [x for x in tasks if x.state == "done" and x in self.tasks]:
            self.tabs.close_page(task.tab)

    def ask_close(self, busy, others=()):
        dialog = Adw.MessageDialog(transient_for=self, heading=self.tr("The operation is still running"),
                                   body="\n".join(x.title for x in busy) + "\n\n" + self.tr("Closing stops it, which can harm the system. An installation may ignore the stop request."))
        dialog.add_response("keep", self.tr("Keep running"))
        if others:
            dialog.add_response("done", self.tr("Close finished only"))
        dialog.add_response("stop", self.tr("Stop and close"))
        dialog.set_response_appearance("stop", Adw.ResponseAppearance.DESTRUCTIVE)

        def response(_dialog, answer):
            if answer == "stop":
                self.stop_all(busy, close=True)
            if answer in ("stop", "done"):
                self.close_tabs(others or busy)

        dialog.connect("response", response)
        self.sound("dialog-warning")
        dialog.present()

    def stop_all(self, tasks, close=False):
        for task in list(tasks):
            task.close_after = close
        for task in list(tasks):
            if task.state == "queued":
                self.drop(task)
        for task in list(tasks):
            if task.state == "running":
                self.stop(task, "abort" if task.src == "snap" else "INT")
        if close:
            self.close_tabs(tasks)

    def current(self):
        page = self.tabs.get_selected_page()
        child = page.get_child() if page else None
        return next((x for x in self.tasks if x.page is child), self.main_log)

    def show_state(self):
        task = self.current()
        spring(self.progress, self.progress.get_fraction(), task.pct / 100, self.progress.set_fraction)
        self.percent.set_text(f"{task.pct:.0f}%")
        self.stage.set_text(task.stage)
        active = task.state != "done"
        for widget in (self.meter, self.cancel_btn):
            appearing = active and not widget.get_visible()
            widget.set_visible(active)
            if appearing:
                fade_in(widget)
        self.stage.set_visible(task is not self.main_log)
        return False

    def set_progress(self, task, pct, text):
        task.pct, task.stage = pct, f"{task.title} — {text}"
        if task is self.current():
            self.show_state()

    def refresh_lists(self):
        def work():
            GLib.idle_add(done, online())

        def done(ok):
            self.set_online(ok)
            if ok and self.enabled("apt"):
                self.run(self.apt_command(["update"]), "apt update", "apt")
            if ok and self.enabled("flatpak"):
                self.run(["flatpak", "update", "--appstream"], "flatpak appstream", "flatpak")
            self.reload()

        threading.Thread(target=work, daemon=True).start()

    def set_online(self, ok):
        self.online = ok
        self.offline.set_visible(not ok)

    def on_language(self, row, _param):
        self.cfg["lang"] = "ru" if row.get_selected() == 0 else "en"
        self.save()
        GLib.idle_add(self.rebuild)

    def rebuild(self):
        kept = self.selection()
        self.build("settings")
        self.restore(kept)
        self.refresh_views()
        return False

    def on_animations(self, switch, _param):
        self.cfg["animations"] = switch.get_active()
        apply(self.cfg["animations"])
        self.save()

    def selection(self):
        sources = [self.source_ids[d][d.get_selected()] for d in (self.inst_source, self.store_source)]
        return (sources, self.category.get_selected(), self.search.get_text(),
                self.inst_search.get_text(), self.updates_only.get_active())

    def restore(self, kept):
        sources, category, search, installed_search, updates = kept
        for drop, source in zip((self.inst_source, self.store_source), sources):
            if source in self.source_ids[drop]:
                drop.set_selected(self.source_ids[drop].index(source))
        self.category.set_selected(category)
        self.search_text = search.strip()
        self.search.set_text(search)
        self.inst_search.set_text(installed_search)
        self.updates_only.set_active(updates)

    def on_page_size(self, spin):
        self.cfg["page_size"] = spin.get_value_as_int()
        self.save()
        self.pages = {"installed": 0, "store": 0}
        if not self.loading:
            self.show_installed()
            self.schedule_search()

    def on_cart_option(self, switch, _param, name):
        self.cfg[name] = switch.get_active()
        self.save()

    def on_sounds(self, switch, _param):
        self.cfg["sounds"] = switch.get_active()
        self.save()

    def on_source(self, switch, _param, src):
        self.cfg[src] = switch.get_active()
        self.save()
        GLib.idle_add(self.rebuild)

    def save(self):
        try:
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            CONFIG.write_text(json.dumps(self.cfg))
        except OSError as e:
            self.alert("Error", str(e))

    def reload(self):
        self.loading = self.checking = True
        self.reload_id += 1
        ticket = self.reload_id
        self.spinner.start()
        self.main_log.write(self.tr("Loading…"))

        def work():
            data = {"apt": [], "flatpak": [], "snap": []}
            error = None
            try:
                for p in apt.Cache():
                    c = p.candidate
                    if c:
                        data["apt"].append(item("apt", p.name, summary=c.summary or "", version=c.version,
                                                section=c.section.split("/")[-1],
                                                installed=p.is_installed, upgradable=p.is_upgradable))
            except Exception as e:
                error = str(e)
            for src, load in (("flatpak", flatpak_installed), ("snap", snap_installed)):
                try:
                    if shutil.which(src):
                        data[src] = load()
                except Exception as e:
                    error = f"{NAMES[src]}: {e}"
            ok = online()
            GLib.idle_add(done, data, error, ok)
            apps, runtimes, snaps = set(), False, set()
            if ok:
                try:
                    if shutil.which("flatpak"):
                        apps, runtimes = flatpak_updates("app"), bool(flatpak_updates("runtime"))
                    if shutil.which("snap"):
                        snaps = snap_updates()
                except Exception as e:
                    GLib.idle_add(self.main_log.write, str(e), "error")
            GLib.idle_add(checked, data, apps, runtimes, snaps)

        def checked(data, apps, runtimes, snaps):
            if ticket != self.reload_id:
                return
            for src, ids in (("flatpak", apps), ("snap", snaps)):
                for i in data[src]:
                    i["upgradable"] = i["id"] in ids
            self.checking, self.runtime_updates = False, runtimes
            if apps or snaps:
                self.refresh_views()
            self.cart_panel.sync(data)

        def done(data, error, ok):
            if ticket != self.reload_id:
                return
            self.local, self.loading = data, False
            self.catalog = None
            self.cart_panel.reset_sizes()
            self.set_online(ok)
            self.main_log.write(", ".join(f"{NAMES[k]}: {len(v)}" for k, v in data.items()), "ok")
            self.refresh_views()
            if error:
                self.main_log.write(error, "error")
                self.alert(self.tr("App Store"), error)

        threading.Thread(target=work, daemon=True).start()

    def refresh_views(self):
        if self.loading:
            self.spinner.start()
            return
        self.show_disks()
        self.show_installed()
        self.schedule_search()

    def show_disks(self):
        self.disks.remove_all()
        paths = [("apt", "/usr"), ("flatpak", "/var/lib/flatpak"),
                 ("flatpak", str(Path(GLib.get_user_data_dir()) / "flatpak")),
                 ("snap", "/var/lib/snapd/snaps")]
        for src, path in paths:
            if not self.enabled(src):
                continue
            real = Path(path)
            while not real.exists():
                real = real.parent
            usage = shutil.disk_usage(real)
            row = Adw.ActionRow(use_markup=False)
            row.set_title(f"{self.tr('Disk space')} · {NAMES[src]} ({path})")
            row.set_subtitle(f"{human(usage.free)} {self.tr('free of')} {human(usage.total)}")
            level = Gtk.LevelBar(width_request=150, valign=Gtk.Align.CENTER)
            row.add_suffix(level)
            spring(level, 0, usage.used / usage.total, level.set_value)
            self.disks.append(row)

    def show_installed(self):
        query = self.inst_search.get_text().strip().lower()
        chosen = self.source_ids[self.inst_source][self.inst_source.get_selected()]
        found = [i for src, items in self.local.items() if self.enabled(src) and chosen in (None, src)
                 for i in items if i["installed"] and query in f"{i['id']} {i['name']}".lower()
                 and (not self.updates_only.get_active() or i["upgradable"])]
        found.sort(key=lambda i: (not i["upgradable"], i["src"] == "apt", i["name"].lower()))
        self.inst_found = found
        self.new_filter("installed", (query, chosen, self.updates_only.get_active()))
        self.show_page("installed")

    def on_search(self):
        text = self.search.get_text().strip()
        if text and not self.search_text and CATEGORIES[self.category.get_selected()][1] == "favorite":
            self.category.set_selected(1)
        self.search_text = text
        self.schedule_search()

    def favorite_items(self, chosen, low):
        have = {(i["src"], i["id"]): i for items in self.local.values() for i in items}
        found = []
        for ident, saved in self.favorites.items():
            src = ident[0]
            if not self.enabled(src) or chosen not in (None, src):
                continue
            i = have.get(ident)
            if not i and src != "apt" and (src == "snap" or saved.get("remote")):
                i = item(src, ident[1], saved.get("name"), saved.get("summary", ""), saved.get("version", ""),
                         remote=saved.get("remote"), classic=saved["classic"])
            if i and low in f"{i['id']} {i['name']} {i['summary']}".lower():
                found.append(i)
        return sorted(found, key=lambda i: i["name"].lower())

    def on_star(self, button, i):
        ident = (i["src"], i["id"])
        if button.get_active():
            self.favorites[ident] = {k: i[k] for k in favorites.FIELDS if isinstance(i.get(k), str)}
            self.favorites[ident]["classic"] = bool(i.get("classic"))
        else:
            self.favorites.pop(ident, None)
        self.style_star(button)
        try:
            favorites.save(self.favorites)
        except OSError as e:
            self.alert("Error", str(e))
        if CATEGORIES[self.category.get_selected()][1] == "favorite":
            self.schedule_search()

    def style_star(self, button):
        on = button.get_active()
        button.set_icon_name("starred-symbolic" if on else "non-starred-symbolic")
        button.set_tooltip_text(self.tr("Remove from favorites" if on else "Add to favorites"))

    def schedule_search(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(450, self.do_search)

    def do_search(self):
        self.timer = 0
        if self.loading:
            return False
        self.search_id += 1
        ticket = self.search_id
        query = self.search.get_text().strip()
        chosen = self.source_ids[self.store_source][self.store_source.get_selected()]
        value = CATEGORIES[self.category.get_selected()][1]
        favorite = value == "favorite"
        section = value if not favorite and chosen in (None, "apt") else None
        low = query.lower()
        self.new_filter("store", (low, chosen, value))
        if favorite:
            self.show_store(self.favorite_items(chosen, low), [])
            self.spinner.stop()
            return False
        found = []
        if self.enabled("apt") and chosen in (None, "apt"):
            found = [i for i in self.local["apt"]
                     if (not section or i["section"] == section)
                     and (low in i["id"] or low in i["summary"].lower())]
            found.sort(key=lambda i: (i["id"] != low, not i["id"].startswith(low), i["id"]))
        others = [s for s in ("flatpak", "snap") if not section and self.enabled(s) and chosen in (None, s)]
        catalog = self.catalog or []
        installed = [i for s in others for i in self.local[s]]
        if not query:
            extra = installed + (catalog if "flatpak" in others else [])
            self.show_store(found, list({(i["src"], i["id"]): i for i in reversed(extra)}.values()))
        else:
            self.show_store(found, [])
        fetch = self.online and others and (query or ("flatpak" in others and self.catalog is None))
        if not fetch:
            self.spinner.stop()
            return False
        self.spinner.start()

        def work():
            results = []
            for src in others:
                try:
                    if query:
                        results += (flatpak_search if src == "flatpak" else snap_search)(query)[:30]
                    elif src == "flatpak":
                        results += flatpak_catalog()
                except Exception as e:
                    GLib.idle_add(self.main_log.write, f"{NAMES[src]}: {e}", "error")
            GLib.idle_add(done, results)

        def done(results):
            if ticket != self.search_id:
                return
            have = {(i["src"], i["id"]): i for i in installed}
            if not query:
                self.catalog = results
                self.schedule_search()
            else:
                self.show_store(found, [have.get((i["src"], i["id"]), i) for i in results])
            self.spinner.stop()

        threading.Thread(target=work, daemon=True).start()
        return False

    def show_store(self, apt_items, other_items):
        self.pool = other_items + apt_items
        self.show_page("store")

    def fill(self, lst, items):
        lst.remove_all()
        self.cart_panel.boxes[lst] = []
        fade_in(lst)
        theme = Gtk.IconTheme.get_for_display(self.get_display())
        for i in items:
            row = Adw.ExpanderRow(use_markup=False)
            row.set_title(i["name"])
            row.set_subtitle(f"{NAMES[i['src']]} · {i['summary']}")
            icon = i["id"] if theme.has_icon(i["id"]) else "package-x-generic"
            row.add_prefix(Gtk.Image(icon_name=icon, pixel_size=36))
            row.add_prefix(self.cart_panel.checkbox(lst, i))
            self.cart_panel.draggable(row, i)
            star = Gtk.ToggleButton(active=(i["src"], i["id"]) in self.favorites, valign=Gtk.Align.CENTER)
            star.add_css_class("flat")
            self.style_star(star)
            star.connect("toggled", self.on_star, i)
            row.add_suffix(star)
            actions = ["Update"] if i["upgradable"] else []
            actions.append("Remove" if i["installed"] else "Install")
            for action in actions:
                icon_name = {"Update": "software-update-available-symbolic", "Remove": "user-trash-symbolic",
                             "Install": "list-add-symbolic"}[action]
                button = Gtk.Button(child=Adw.ButtonContent(label=self.tr(action), icon_name=icon_name),
                                    valign=Gtk.Align.CENTER)
                button.add_css_class("destructive-action" if action == "Remove" else "suggested-action")
                button.connect("clicked", lambda _b, a=action, x=i: self.confirm(a, x))
                row.add_suffix(button)
            text = f"{i['id']}\n{i['version']}"
            info = Gtk.Label(label=text, xalign=0, wrap=True, selectable=True,
                             margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
            row.add_row(info)
            if i["src"] == "apt":
                row.connect("notify::expanded", self.describe, info, i["id"])
            lst.append(row)

    def describe(self, row, _param, label, name):
        if not row.get_expanded() or getattr(label, "loaded", False):
            return
        label.loaded = True

        def work():
            lines = output("apt-cache", "show", "--no-all-versions", name)
            found = []
            for line in lines:
                if re.match(r"Description(-[a-z]{2}(_[A-Z]{2})?)?:", line):
                    found.append(line.split(":", 1)[1].strip())
                elif found and line.startswith(" "):
                    found.append("" if line.strip() == "." else line.strip())
                elif found:
                    break
            GLib.idle_add(label.set_text, label.get_text() + "\n\n" + "\n".join(found))

        threading.Thread(target=work, daemon=True).start()

    def apt_command(self, args):
        if self.interactive:
            return ["pkexec", "env", "LC_ALL=C.UTF-8", "DEBIAN_FRONTEND=readline", "PAGER=cat", "sh", "-c", 'exec apt-get "$@" 3>&1', "sh",
                    "-o", "quiet=1", "-o", "APT::Status-Fd=3", "-o", "Dpkg::Use-Pty=0"] + args
        return ["pkexec", "env", "LC_ALL=C", "DEBIAN_FRONTEND=noninteractive", "sh", "-c", 'exec apt-get "$@" 3>&1', "sh", "-y",
                "-o", "quiet=1", "-o", "APT::Status-Fd=3", "-o", "Dpkg::Use-Pty=0", "-o", "DPkg::Lock::Timeout=60",
                "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"] + args

    def confirm(self, action, i):
        self.batch([(i, action)])

    def alert(self, heading, body):
        dialog = Adw.MessageDialog(transient_for=self, heading=heading, body=body)
        dialog.add_response("ok", "OK")
        dialog.present()

    def on_close(self, _window):
        busy = [x for x in self.tasks if x.state != "done"]
        if not busy:
            return False
        dialog = Adw.MessageDialog(transient_for=self, heading=self.tr("The operation is still running"),
                                   body=self.tr("Closing stops it, which can harm the system. An installation may ignore the stop request."))
        dialog.add_response("keep", self.tr("Keep running"))
        dialog.add_response("stop", self.tr("Stop and close"))
        dialog.set_response_appearance("stop", Adw.ResponseAppearance.DESTRUCTIVE)

        def response(_dialog, answer):
            if answer == "stop":
                self.quitting = True
                self.stop_all([x for x in self.tasks if x.state != "done"])
                if all(x.state == "done" for x in self.tasks):
                    self.destroy()

        dialog.connect("response", response)
        dialog.present()
        return True
