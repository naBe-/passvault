from passvault_gnome.clipboard import ClipboardGuard


class Fake:
    def __init__(self):
        self.text = None
        self.timers = []  # [seconds, callback, cancelled-flag-list]

    def set_text(self, t):
        self.text = t

    def read_text(self, cb):
        cb(self.text)

    def schedule(self, seconds, cb):
        t = [seconds, cb, False]
        self.timers.append(t)

        def cancel():
            t[2] = True
        return cancel

    def fire(self, i):
        seconds, cb, cancelled = self.timers[i]
        if not cancelled:
            cb()


def guard():
    f = Fake()
    return f, ClipboardGuard(f.set_text, f.read_text, f.schedule)


def test_clipboard_clears_after_timeout():
    f, g = guard()
    g.copy("pw", 45)
    assert f.text == "pw" and f.timers[0][0] == 45
    f.fire(0)
    assert f.text == ""


def test_clipboard_keeps_text_copied_elsewhere():
    f, g = guard()
    g.copy("pw", 45)
    f.text = "user stuff"
    f.fire(0)
    assert f.text == "user stuff"


def test_clipboard_second_copy_cancels_first_timer():
    f, g = guard()
    g.copy("A", 45)
    g.copy("B", 45)
    f.fire(0)
    assert f.text == "B"
    f.fire(1)
    assert f.text == ""


def test_clipboard_flush_clears_held_secret():
    f, g = guard()
    g.copy("pw", 45)
    g.flush()
    assert f.text == ""
    assert f.timers[0][2] is True


def test_clipboard_flush_leaves_foreign_text():
    f, g = guard()
    g.copy("pw", 45)
    f.text = "other"
    g.flush()
    assert f.text == "other"
    g2f, g2 = guard()
    g2.flush()  # nothing copied yet
    assert g2f.text is None
