"""The widget must stay where the learner put it when monitors sleep and wake."""

import ctypes
import ctypes.wintypes
import sys

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication

from hangulflow.database import open_database
from hangulflow.paths import seed_vocabulary_path
from hangulflow.repository import VocabRepository
from hangulflow.rotation import WordSession
from hangulflow.settings import Settings, SettingsStore
from hangulflow.ui import desktop_layer, theme
from hangulflow.ui.widget import VocabWidget, fit_on_screen

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows window messages")


@pytest.fixture
def make_widget(tmp_path):
    app = QApplication.instance() or QApplication([])
    conn = open_database(tmp_path / "t.db")
    repo = VocabRepository(conn)
    repo.import_seed(seed_vocabulary_path())
    store = SettingsStore(tmp_path / "settings.json")
    made = []

    def make(**values):
        area = app.primaryScreen().availableGeometry()
        values.setdefault("x", area.left() + 200)
        values.setdefault("y", area.top() + 100)
        widget = VocabWidget(repo, WordSession(repo), Settings(**values), store, theme.detect_fonts())
        widget.show()
        app.processEvents()
        made.append(widget)
        return widget

    yield make, store
    for widget in made:
        widget._save_timer.stop()
        widget.hide()
        widget.deleteLater()
    app.processEvents()
    conn.close()


def os_move(widget, dx, dy):
    """Move the window the way Windows does, behind Qt's back."""
    ctypes.windll.user32.SetWindowPos(
        ctypes.c_void_p(int(widget.winId())), None, *physical(widget, dx, dy), 0, 0,
        desktop_layer.SWP_NOSIZE | desktop_layer.SWP_NOZORDER | desktop_layer.SWP_NOACTIVATE,
    )
    QApplication.processEvents()


def physical(widget, dx, dy):
    rect = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(int(widget.winId())), ctypes.byref(rect))
    return rect.left + dx, rect.top + dy


def send(widget, message):
    ctypes.windll.user32.SendMessageW(ctypes.c_void_p(int(widget.winId())), message, 0, 0)


def test_move_by_windows_is_undone_and_never_saved(make_widget):
    make, store = make_widget
    widget = make()
    home = widget.pos()
    widget._on_screens_changed()
    os_move(widget, 60, 40)
    assert widget.pos() != home
    widget.save_now()
    assert (store.load().x, store.load().y) == (home.x(), home.y())
    assert widget._settle_timer.isActive()
    widget._return_home()
    assert widget.pos() == home


def test_late_move_by_windows_after_waking_is_undone_too(make_widget):
    widget = make_widget[0]()
    home = widget.pos()
    widget._on_screens_changed()
    widget._settle_timer.stop()          # already settled once...
    os_move(widget, 60, 40)              # ...then Windows moves it again
    assert widget._settle_timer.isActive()
    widget._return_home()
    assert widget.pos() == home


def test_drag_by_the_learner_becomes_the_new_home(make_widget):
    make, store = make_widget
    widget = make()
    send(widget, desktop_layer.WM_ENTERSIZEMOVE)
    os_move(widget, 60, 40)
    widget._return_home()                # a monitor change mid-drag must not fight the learner
    dragged = widget.pos()
    send(widget, desktop_layer.WM_EXITSIZEMOVE)
    widget.save_now()
    assert (store.load().x, store.load().y) == (dragged.x(), dragged.y())
    widget._return_home()
    assert widget.pos() == dragged


def test_home_on_a_sleeping_monitor_is_kept_while_showing_elsewhere(make_widget):
    make, store = make_widget
    widget = make(x=50_000, y=50_000)    # no such monitor right now
    assert QApplication.screenAt(widget.pos() + QPoint(40, 20)) is not None
    widget.save_now()
    assert (store.load().x, store.load().y) == (50_000, 50_000)


def test_fit_on_a_smaller_screen():
    small = QRect(0, 0, 1600, 860)
    card = QRect(1499, 10, 340, 300)
    assert fit_on_screen(card, small, [small]) == QPoint(1260, 10)          # would be cut off
    assert fit_on_screen(QRect(900, 700, 340, 300), small, [small]) == QPoint(900, 560)
    beside = QRect(1600, 0, 1920, 1080)
    assert fit_on_screen(card, small, [small, beside]) == card.topLeft()    # spans two monitors: all visible


def test_smaller_remote_screen_keeps_widget_inside_and_remembers_home(make_widget):
    make, store = make_widget
    area = QApplication.primaryScreen().availableGeometry()
    x = area.right() - 100                       # partly past the edge of the primary monitor
    widget = make(x=x)
    assert widget.x() == x                       # usual monitors: exactly where the learner put it
    widget._home_layout = []                     # pretend the monitors have changed since
    expected = fit_on_screen(widget.geometry(), area, [s.availableGeometry() for s in QApplication.screens()])
    widget._return_home()
    assert widget.pos() == expected
    widget.save_now()
    assert store.load().x == x
    widget._home_layout = widget._screen_layout()   # monitors are back
    widget._return_home()
    assert widget.x() == x
