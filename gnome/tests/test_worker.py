import threading
import time

from gi.repository import GLib

from passvault_gnome.worker import Latest, run_async


def spin(cond, timeout=5):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        ctx.iteration(False)
        time.sleep(0.005)
    return cond()


def test_worker_delivers_on_main_thread():
    got = []
    run_async(lambda: threading.current_thread() is threading.main_thread() or 42,
              lambda v: got.append((v, threading.current_thread() is threading.main_thread())),
              lambda e: got.append(e))
    assert spin(lambda: got)
    assert got == [(42, True)]


def test_worker_reports_errors():
    got = []

    def boom():
        raise ValueError("x")

    run_async(boom, got.append, got.append)
    assert spin(lambda: got)
    assert isinstance(got[0], ValueError)


def test_worker_does_not_block_main_loop():
    ticks, done = [], []

    def tick():
        ticks.append(1)
        return True

    src = GLib.timeout_add(50, tick)
    run_async(lambda: time.sleep(1), done.append, done.append)
    assert spin(lambda: done, 5)
    GLib.source_remove(src)
    assert len(ticks) >= 5


def test_latest_drops_stale():
    l = Latest()
    a = l.next()
    b = l.next()
    assert not l.is_current(a) and l.is_current(b)
