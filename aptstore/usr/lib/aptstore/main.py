#!/usr/bin/env python3
import locale
import sys

import gi
from gi.repository import GLib

GLib.set_prgname("aptstore")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gio

from window import Store


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="aptstore", flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def do_activate(self):
        (self.props.active_window or Store(self)).present()

    def do_open(self, files, *_args):
        self.do_activate()
        for file in files:
            self.props.active_window.open_deb(file)


if __name__ == "__main__":
    locale.setlocale(locale.LC_ALL, "")
    App().run(sys.argv)
