import fcntl
import os
import pty
import re
import shutil
import signal
import subprocess
import termios
import threading
import time

from gi.repository import Adw, GLib

from backends import human, play, snap_change
from config import ANSI_RE, FLATPAK_RE, GET_RE, SPEED_RE, NOISE_RE, STATUS_RE
from tasks import Task


class Operations:
    def run(self, cmd, title, src, total=0):
        if cmd[0] == "pkexec" and not shutil.which("pkexec"):
            self.alert("pkexec", self.tr("pkexec not found"))
            return
        if any(getattr(x, "cmd", None) == cmd and x.state != "done" for x in self.tasks):
            self.alert(title, self.tr("Already in queue"))
            return
        task = Task(title, src, cmd, total, self.interactive)
        task.entry.set_placeholder_text(self.tr("Answer the program…"))
        task.send.set_label(self.tr("Send"))
        self.add_tab(task)
        task.write("$ " + " ".join(cmd))
        self.set_progress(task, 0, self.tr("Queued"))
        self.start_queued()

    def start_queued(self):
        busy = {x.src for x in self.tasks if x.state == "running"}
        for task in self.tasks:
            if task.state == "queued" and task.src not in busy:
                busy.add(task.src)
                task.state = "running"
                task.tab.set_loading(True)
                self.mark(task, "emblem-synchronizing")
                self.set_progress(task, 0, self.tr("Running"))
                self.execute(task)

    def execute(self, task):
        task.input.set_visible(task.interactive)

        def work():
            master = slave = None
            try:
                master, slave = pty.openpty()
                task.proc = proc = subprocess.Popen(
                    task.cmd, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                    preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
                    env={**os.environ, "COLUMNS": "100", "TERM": "dumb"})
                os.close(slave)
                slave = None
                task.master = master
                rest = b""
                while True:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    GLib.idle_add(task.feed, chunk)
                    *lines, rest = re.split(rb"[\r\n]+", rest + chunk)
                    for raw in lines:
                        GLib.idle_add(self.handle_line, task, raw.decode(errors="replace"))
                    if task.interactive:
                        GLib.idle_add(task.prompt.set_text, ANSI_RE.sub("", rest.decode(errors="replace")))
                GLib.idle_add(self.handle_line, task, rest.decode(errors="replace"))
                code = proc.wait()
            except (OSError, subprocess.SubprocessError) as e:
                GLib.idle_add(task.write, str(e), "error")
                code = 1
            finally:
                task.master = None
                for fd in (master, slave):
                    if fd is not None:
                        os.close(fd)
            GLib.idle_add(self.finish, task, code)

        threading.Thread(target=work, daemon=True).start()

    def handle_line(self, task, line):
        line = ANSI_RE.sub("", line).rstrip()
        if not line:
            return
        if task.src == "apt":
            self.handle_apt(task, line)
            return
        if task.src == "flatpak" and self.handle_flatpak(task, line):
            return
        match = re.search(r"(\d{1,3})%", line)
        if match:
            self.set_progress(task, min(100, int(match[1])), line.strip())
        key = NOISE_RE.sub("", line)
        failed = "error" in line.lower()
        if task.interactive or failed or (key and key != task.last_key):
            task.last_key = key
            task.write(line, "error" if failed else None)

    def handle_flatpak(self, task, line):
        match = FLATPAK_RE.match(line)
        if not match:
            return False
        verb, number, count, rest, pct = match.groups()
        number, count, pct = int(number or 1), int(count or 1), min(100, int(pct))
        text = self.tr(verb)
        if count > 1:
            text += f" {number} {self.tr('of')} {count}"
        if task.last_key != text:
            task.last_key = text
            task.write("⬇ " + text, "get")
        speed = SPEED_RE.search(rest)
        if speed and not speed[0].startswith("0 "):
            text += f" · {speed[0]}"
        self.set_progress(task, (number - 1 + pct / 100) / count * 100, text)
        return True

    def handle_apt(self, task, line):
        status = STATUS_RE.match(line)
        if status:
            kind, _pkg, pct, message = status.groups()
            pct = float(pct)
            if kind == "dlstatus":
                text = self.tr("Downloading")
                if task.total:
                    done = task.total * pct / 100
                    now, (then, before) = time.monotonic(), task.sample
                    if now - then >= 1:
                        task.speed = max(0, (done - before) / (now - then))
                        task.sample = (now, done)
                    text += f" · {human(done)} {self.tr('of')} {human(task.total)}"
                    if task.speed:
                        text += f" · {human(task.speed)}/s"
                self.set_progress(task, pct, text)
            elif kind == "pmstatus":
                self.set_progress(task, pct, message)
            else:
                task.write(f"✖ {message}", "error")
            return
        get = GET_RE.match(line)
        if get:
            task.write("⬇ [{}] {} {} ({})".format(*get.groups()), "get")
        elif line.startswith(("E:", "Err:", "dpkg: error")):
            task.errors = True
            task.write(f"✖ {line}", "error")
        elif line.startswith(("W:", "dpkg: warning")):
            task.write(f"⚠ {line}", "warn")
        elif not line.startswith("(Reading database"):
            task.write(line, "ok" if line.startswith("Fetched ") else None)

    def finish(self, task, code):
        task.state = "done"
        task.input.set_visible(False)
        task.prompt.set_text("")
        if task.cancelled and code:
            result, tag = self.tr("Cancelled"), "warn"
        elif code:
            result, tag = self.tr("Failed (code {})").format(code), "error"
        elif task.errors:
            result, tag = self.tr("Finished with errors"), "warn"
        else:
            result, tag = self.tr("Done"), "ok"
        self.set_progress(task, 100 if not code else task.pct, result)
        task.write(result, tag)
        task.tab.set_loading(False)
        self.mark(task, "process-stop" if task.cancelled and code else
                  {"ok": "object-select", "warn": "dialog-warning", "error": "dialog-error"}[tag])
        self.sound("complete" if tag == "ok" else "dialog-error")
        if tag != "ok":
            self.log_btn.set_active(True)
        self.start_queued()
        if task.close_after:
            self.close_tabs([task])
        if self.quitting and all(x.state == "done" for x in self.tasks):
            self.destroy()
            return
        if all(x.state == "done" for x in self.tasks):
            self.reload()

    def on_toggle_log(self, button):
        shown = button.get_active()
        self.revealer.set_reveal_child(shown)
        button.set_label(self.tr("Hide logs" if shown else "Show logs"))

    def on_interactive(self, switch, _param):
        if not switch.get_active():
            self.interactive = False
            return
        if self.interactive:
            return
        dialog = Adw.MessageDialog(transient_for=self, heading="⚠ " + self.tr("Interactive input"),
                                   body=self.tr("Input goes to programs running as root. A wrong answer can remove system packages or break the system. Never paste commands you do not understand."))
        dialog.add_response("cancel", self.tr("Cancel"))
        dialog.add_response("ok", self.tr("Enable"))
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)

        def response(_dialog, answer):
            self.interactive = answer == "ok"
            switch.set_active(self.interactive)

        dialog.connect("response", response)
        self.sound("dialog-warning")
        dialog.present()

    def sound(self, name):
        if self.cfg["sounds"]:
            play(name)

    def cancel(self):
        task = self.current()
        if task.state == "queued":
            self.drop(task)
        if task.state != "running":
            return
        if task.src == "snap":
            choices = [("abort", self.tr("Abort snap change"))]
        else:
            choices = [("INT", "SIGINT"), ("TERM", "SIGTERM"), ("KILL", "SIGKILL")]
        dialog = Adw.MessageDialog(transient_for=self, heading=self.tr("Cancel operation") + "?",
                                   body=self.tr("Interrupting an installation can leave the system broken (fix: Settings, Repair dpkg). SIGINT asks politely and may be ignored. SIGTERM stops the process. SIGKILL kills it instantly and is the most dangerous. SIGTERM and SIGKILL for root processes ask for the password again."))
        dialog.add_response("no", self.tr("Keep running"))
        for key, label in choices:
            dialog.add_response(key, label)
            dialog.set_response_appearance(key, Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _d, answer: answer != "no" and self.stop(task, answer))
        self.sound("dialog-warning")
        dialog.present()

    def drop(self, task):
        task.state = "done"
        self.set_progress(task, 0, self.tr("Cancelled"))
        task.write(self.tr("Cancelled"), "warn")
        self.mark(task, "process-stop")

    def stop(self, task, how):
        if task.state != "running" or task.proc is None or task.proc.poll() is not None:
            return
        root = task.cmd[0] == "pkexec"
        task.cancelled = True
        task.write(f"■ {how}", "warn")
        try:
            if how == "abort":
                change = snap_change(task.cmd[3] if len(task.cmd) > 3 else "")
                if not change:
                    self.alert(self.tr("Cannot cancel"), "snapd")
                    return
                self.helper(task, ["pkexec", "snap", "abort", change])
            elif how == "INT" and task.master is not None:
                os.write(task.master, b"\x03")
                GLib.timeout_add_seconds(8, self.hint, task)
            elif root:
                self.helper(task, ["pkexec", "kill", "-s", how, "--", f"-{task.proc.pid}"])
            else:
                os.killpg(task.proc.pid, getattr(signal, "SIG" + how))
        except OSError as e:
            self.alert(self.tr("Cannot cancel"), str(e))

    def hint(self, task):
        if task.state == "running":
            task.write(self.tr("Still running. The cancel button offers stronger signals."), "warn")
            self.log_btn.set_active(True)
        return False

    def helper(self, task, cmd):
        def work():
            done = subprocess.run(cmd, capture_output=True, text=True)
            GLib.idle_add(task.write, f"$ {' '.join(cmd)} [{done.returncode}] {done.stderr.strip()}")

        threading.Thread(target=work, daemon=True).start()
