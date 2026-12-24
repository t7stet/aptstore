#!/usr/bin/env python3
import locale

import gi
from gi.repository import GLib

GLib.set_prgname("aptstore")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw

from window import Store


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="aptstore")

    def do_activate(self):
        (self.props.active_window or Store(self)).present()


if __name__ == "__main__":
    locale.setlocale(locale.LC_ALL, "")
    App().run()
