import codecs
import os
import time

from gi.repository import Gtk

LIMIT = 500_000


def text_view():
    view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                        wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=8, right_margin=8)
    buf = view.get_buffer()
    buf.create_mark("end", buf.get_end_iter(), False)
    return view


def append(view, text, tag=None):
    buf = view.get_buffer()
    if tag:
        buf.insert_with_tags_by_name(buf.get_end_iter(), text, tag)
    else:
        buf.insert(buf.get_end_iter(), text)
    if buf.get_char_count() > LIMIT:
        buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(buf.get_char_count() - LIMIT))
    view.scroll_mark_onscreen(buf.get_mark("end"))


class LogView:
    def __init__(self, title):
        self.title, self.state, self.pct, self.stage = title, "done", 0, title
        self.pretty, self.raw = text_view(), text_view()
        for tag, color in (("error", "#e01b24"), ("warn", "#c88800"), ("ok", "#26a269"), ("get", "#3584e4")):
            self.pretty.get_buffer().create_tag(tag, foreground=color)
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.views = Gtk.Stack(vexpand=True)
        for name, view in (("pretty", self.pretty), ("raw", self.raw)):
            self.views.add_named(Gtk.ScrolledWindow(child=view, min_content_height=120), name)
        self.page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.page.append(self.views)

    def write(self, line, tag=None):
        append(self.pretty, line + "\n", tag)

    def feed(self, data):
        text = self.decoder.decode(data) if isinstance(data, bytes) else data
        append(self.raw, text.replace("\r\n", "\n").replace("\r", "\n").replace("\x1b", "␛").replace("\0", "␀"))

    def set_raw(self, raw):
        self.views.set_visible_child_name("raw" if raw else "pretty")

    def text(self):
        buf = self.views.get_visible_child().get_child().get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)


class Task(LogView):
    def __init__(self, title, src, cmd, total=0, interactive=False):
        super().__init__(title)
        self.src, self.cmd, self.total, self.interactive = src, cmd, total, interactive
        self.state = "queued"
        self.errors, self.speed, self.sample, self.last_key = False, 0, (time.monotonic(), 0), None
        self.master = self.proc = None
        self.cancelled = self.close_after = False
        self.prompt = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.entry = Gtk.Entry(hexpand=True)
        self.send = Gtk.Button()
        self.input = Gtk.Box(spacing=6, visible=False)
        self.input.append(self.entry)
        self.input.append(self.send)
        self.page.append(self.prompt)
        self.page.append(self.input)
        self.entry.connect("activate", self.answer)
        self.send.connect("clicked", self.answer)

    def answer(self, _widget):
        if self.master is None:
            return
        try:
            os.write(self.master, (self.entry.get_text() + "\n").encode())
        except OSError as e:
            self.write(str(e), "error")
        self.entry.set_text("")
        self.prompt.set_text("")
