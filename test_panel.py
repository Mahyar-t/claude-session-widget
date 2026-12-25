"""The panel with made-up data. No window appears on the screen."""
import tempfile
import time
import unittest
from unittest import mock

import session_widget as w
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

app = QApplication.instance() or QApplication([])


def run(key, **changes):
    return {"id": key, "session": "a", "task": None, "log": "x.log", "cpu": 1.0, "memory": 1e9, "leftover": False,
            "started": time.time() - 100, "waiting_loop": False, "title": "sweep.py --out results/seed_2", "step": "",
            "command": "python sweep.py", "cwd": "C:/x", "members": [], "lines": ["[2/8] seed 2"],
            "progress": (0.25, "2 of 8"), "error": False, "written": time.time(), "quiet": False, **changes}


def session(key, status, runs=()):
    return {"id": key, "name": "Session " + key, "cwd": "C:/x", "status": status, "waiting_for": "", "since": time.time(),
            "where": "claude-vscode", "open": True, "agents": 0, "runs": list(runs),
            "last": {"prompt": "p", "reply": "r", "tool": "", "plan": "", "title": ""}}


class PanelTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.panel = w.Panel(settings=QSettings(folder.name + "/s.ini", QSettings.Format.IniFormat))
        self.panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.panel.show()
        self.data = [session("a", "waiting"), session("b", "busy", [run("r"), run("l", waiting_loop=True)]), session("c", "idle")]
        self.panel.receive(self.data)

    def press(self, view, text):
        app.processEvents()  # Qt shows new parts only then
        next(b for b in view.findChildren(QPushButton) if b.text() == text and b.isVisible()).click()

    def test_groups_and_header(self):
        self.assertEqual(self.panel.headline.text(), "1 session needs you")
        self.assertEqual([s.cards.count() for s in (self.panel.needs, self.panel.active, self.panel.idle)], [1, 1, 1])
        self.panel.receive([session("a", "idle")])
        self.assertEqual(self.panel.headline.text(), "No runs in progress")
        self.assertEqual(list(self.panel.views), ["a"])

    def test_waiting_loops_are_hidden_until_asked(self):
        view = self.panel.views["b"]
        self.assertEqual(list(view.runs), ["r"])
        view.loops.clicked.emit()
        self.assertEqual(list(view.runs), ["r", "l"])

    def test_stop_needs_a_second_click(self):
        self.panel.toggle("r")
        view = self.panel.views["b"].runs["r"]
        with mock.patch.object(w.core, "stop_run", return_value=[]) as stop:
            self.press(view, "Stop run")
            self.panel.receive(self.data)  # an update must not close the question
            self.press(view, "Keep running")
            stop.assert_not_called()
            self.press(view, "Stop run")
            self.press(view, "Stop run")
            time.sleep(0.2)
            stop.assert_called_once_with(self.data[1]["runs"][0])

    def test_nothing_is_wider_than_the_panel(self):
        self.panel.resize(self.panel.minimumSize())
        for key in ("a", "r"):
            self.panel.expanded = key
            self.panel.refresh()
            app.processEvents()
            self.assertLessEqual(self.panel.scroll.widget().width(), self.panel.scroll.viewport().width())

    def test_small_strip_and_back(self):
        size = self.panel.size()
        self.panel.shrink.click()
        self.assertEqual(self.panel.width(), w.STRIP_WIDTH)
        self.assertLess(self.panel.height(), 200)
        self.assertEqual(self.panel.title.text(), "1 session needs you")
        row = self.panel.strip_views["b"]
        self.assertEqual((row.state.text(), row.bars[0].fraction, row.bars[1].isVisible()), ("25%", 0.25, False))
        self.panel.receive(self.data[:1])  # the strip follows its content
        self.assertEqual(list(self.panel.strip_views), ["a"])
        self.panel.receive(self.data)
        QTest.mouseClick(self.panel.strip_views["b"], Qt.MouseButton.LeftButton)
        self.assertEqual((self.panel.compact, self.panel.expanded, self.panel.size()), (False, "b", size))

    def test_failure_is_shown(self):
        self.panel.fail("OSError: no access")
        self.assertEqual(self.panel.summary.text(), "OSError: no access")


if __name__ == "__main__":
    unittest.main()
