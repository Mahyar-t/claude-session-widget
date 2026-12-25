"""Draw preview.png from made-up data, without a window on the screen.

uv run --no-project --with psutil --with PySide6-Essentials python make_preview.py [output.png]
"""
import math
import sys
import tempfile
import time
from pathlib import Path

import session_widget as w
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QRadialGradient
from PySide6.QtWidgets import QApplication

NOW = time.time()


def run(key, title, minutes=83, **changes):
    return {"id": key, "session": "", "task": None, "log": "run.log", "cpu": 3.9, "memory": 2.1e9, "leftover": False,
            "started": NOW - 60 * minutes, "waiting_loop": False, "title": title, "step": "", "cwd": "C:\\work\\web-shop",
            "command": "C:\\envs\\shop\\python.exe -u " + title, "members": [], "lines": [], "progress": None,
            "error": False, "written": NOW - 60, "quiet": False,
            "load": [3.9 + 0.5 * math.sin(i / 3) for i in range(240)], **changes}


def session(key, name, status, runs=(), minutes=11, tool="", reply="", waiting_for="", context=250_000,
            prompt="Make small versions of all photos", project="web-shop"):
    replies = context // 2500
    return {"id": key, "name": name, "cwd": "C:\\work\\" + project, "project": project, "status": status, "waiting_for": waiting_for,
            "since": NOW - 60 * minutes, "where": "claude-vscode", "open": True, "agents": 0, "runs": list(runs),
            "tokens": {"read": context * 90, "written": context * 4 // 5, "replies": replies, "context": context,
                       "window": 1_000_000, "summaries": context // 200_000,
                       "history": [900 + 700 * (i * i % 7) + context // 400 for i in range(240)]},
            "last": {"prompt": prompt, "reply": reply, "tool": tool, "plan": "", "title": ""}}


SESSIONS = [
    session("a", "Update the login page", "waiting", waiting_for="Which color should the button have?", context=118_000, project="restaurant-site"),
    session("b", "Resize the product photos", "busy", [
        run("resize", "resize.py --out photos/small --width 800", progress=(0.48, "12 of 25"),
            lines=["[10/25] mug.jpg, 84 KB", "[11/25] lamp.jpg, 91 KB", "[12/25] chair.jpg, 78 KB"]),
        run("upload", "upload.py --target test", 4, error=True, lines=["ConnectionError: the server did not answer"]),
        run("wait", "Wait until the photos are ready", waiting_loop=True)], tool="Edit: gallery.html"),
    session("c", "Test the web shop", "idle", [
        run("tests", "run_tests.py --all", 46, lines=["checkout page: passed"])], 35,
        reply="The tests are running. I will list the failed ones when they finish.", context=862_000),
    session("d", "Commit messages", "idle", minutes=52, context=101_000, prompt="Write a short message for this change"),
    session("e", "Write the user guide", "idle", minutes=130),
    session("f", "Translate the menu", "idle", minutes=170, context=64_000, project="restaurant-site",
            prompt="Translate the menu into French"),
    session("g", "Plan the summer sale", "idle", minutes=200, context=392_000),
    session("h", "Clean up old files", "idle", minutes=260, context=177_000, project="restaurant-site"),
]


def draw(compact=False, expanded=None, size=(440, 720)):
    with tempfile.TemporaryDirectory() as folder:
        panel = w.Panel(settings=QSettings(folder + "/s.ini", QSettings.Format.IniFormat))
        panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        panel.resize(*size)
        panel.set_compact(compact)
        panel.expanded = expanded
        panel.receive(SESSIONS)
        panel.show()
        if not compact:
            panel.resize(*size)  # the panel chooses its own height before it is shown
        panel.glass = True
        for _ in range(5):
            QApplication.processEvents()
        picture = panel.grab().toImage()
        panel.hide()
        return picture


def backdrop(width, height):
    """A blurred desktop, as Windows would show it behind the glass."""
    sheet = QImage(width, height, QImage.Format.Format_RGB32)
    sheet.fill(QColor("#22384f"))
    painter = QPainter(sheet)
    for x, y, radius, colour in ((0.05, 0.1, 0.6, "#3f8fb0"), (0.75, 0.0, 0.5, "#e2a06a"), (0.95, 0.8, 0.6, "#2f7f78"),
                                 (0.3, 0.95, 0.5, "#8c5f86")):
        blob = QRadialGradient(QPointF(x * width, y * height), radius * width)
        blob.setColorAt(0, QColor(colour))
        end = QColor(colour)
        end.setAlpha(0)
        blob.setColorAt(1, end)
        painter.fillRect(sheet.rect(), blob)
    painter.end()
    return sheet


if __name__ == "__main__":
    app = QApplication([])
    app.setStyle("Fusion")
    if w.core.WINDOWS:
        app.setFont(QFont("Segoe UI", 9))
    pictures = [draw(expanded="resize", size=(440, 1010)), draw(compact=True)]
    sheet = backdrop(sum(p.width() for p in pictures) + 90, pictures[0].height() + 60)
    painter, left = QPainter(sheet), 30
    for picture in pictures:
        painter.drawImage(left, 30, picture)
        left += picture.width() + 30
    painter.end()
    target = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).with_name("preview.png"))
    print(target, sheet.save(target))
