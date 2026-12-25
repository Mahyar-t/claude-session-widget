# /// script
# requires-python = ">=3.9"
# dependencies = ["psutil>=6", "PySide6-Essentials>=6.5"]
# ///
"""Always-on-top panel with all Claude Code sessions on this computer and what they run."""
import ctypes
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import sessions as core

if "--list" in sys.argv:  # text only, without a window
    sys.stdout.reconfigure(encoding="utf-8")
    core.print_list(core.Scanner().scan())
    sys.exit()

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QLinearGradient, QPainter,  # noqa: E402
                           QPen, QRadialGradient)
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,  # noqa: E402
                               QSizePolicy, QVBoxLayout, QWidget)

SCAN_SECONDS = 4
STALE_SECONDS = 60
INSTANCE = "claude-session-widget-" + re.sub(r"\W", "", os.environ.get("USERNAME") or os.environ.get("USER") or "")

# ---------------------------------------------------------------- appearance

THEME = {"back": "#10131b", "text": "#f1f4fa", "dim": "#b3bccd", "run": "#5fe3b1", "work": "#82bdff",
         "need": "#ffc861", "error": "#ff9a93"}
RADIUS = 14
STRIP_WIDTH = 300
STRIP_ROWS = 8


def tint(tone, alpha):
    colour = QColor(THEME[tone])
    colour.setAlpha(alpha)
    return colour


def style():
    def rgba(tone, alpha):
        return "rgba({},{},{},{})".format(*tint(tone, alpha).getRgb())
    tones = "".join(f"""
[tone="{t}"] {{ color: {THEME[t]}; }}
#pill[tone="{t}"] {{ background: {rgba(t, 38)}; }}
""" for t in ("dim", "run", "work", "need", "error"))
    return tones + f"""
QWidget {{ color: {THEME["text"]}; font-size: 9.5pt; }}
QScrollArea, #list {{ background: transparent; border: none; }}
QLabel {{ background: transparent; }}
#title {{ font-size: 9pt; font-weight: 600; }}
#headline {{ font-size: 18pt; font-weight: 600; }}
#name {{ font-size: 10.5pt; font-weight: 600; }}
#script {{ font-weight: 600; }}
#percent {{ font-size: 12pt; font-weight: 600; }}
#small, #section {{ font-size: 8.5pt; }}
#section {{ font-weight: 600; }}
#pill {{ font-size: 8.5pt; font-weight: 600; border-radius: 9px; padding: 2px 9px; }}
#card {{ background: rgba(255,255,255,15); border: 1px solid rgba(255,255,255,22); border-radius: 12px; }}
#card[tone="need"] {{ background: {rgba("need", 26)}; border-color: {rgba("need", 90)}; }}
#card[tone="idle"] {{ background: transparent; border-color: transparent; }}
#row {{ background: transparent; border: 1px solid transparent; border-radius: 8px; }}
#row:hover {{ background: rgba(255,255,255,16); }}
#row:focus {{ border-color: {THEME["work"]}; }}
#output {{ background: rgba(0,0,0,90); border-radius: 8px; padding: 9px; }}
#rule {{ background: rgba(255,255,255,20); }}
QPushButton {{ background: rgba(255,255,255,24); border: 1px solid rgba(255,255,255,18); border-radius: 8px;
               padding: 5px 11px; }}
QPushButton:hover {{ background: rgba(255,255,255,42); }}
QPushButton:focus {{ border-color: {THEME["work"]}; }}
QPushButton#danger {{ color: {THEME["error"]}; }}
QPushButton#stop {{ background: {THEME["error"]}; color: {THEME["back"]}; font-weight: 600; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 1px; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,50); border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {THEME["back"]}; color: {THEME["text"]}; border: 1px solid #3a4152; padding: 4px; }}
"""


class Accent(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int), ("colour", ctypes.c_uint), ("animation", ctypes.c_int)]


class Attribute(ctypes.Structure):
    _fields_ = [("name", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]


def frost(window):
    """Blur what is behind the window. False if this computer cannot or should not do it."""
    if not core.WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            allowed = winreg.QueryValueEx(key, "EnableTransparency")[0]
    except OSError:
        allowed = True
    # Acrylic (4) ignores the round corners of Windows 10 and moves with a delay there. Plain blur (3) does not.
    kind = 4 if sys.getwindowsversion().build >= 22000 else 3
    accent = Accent(kind if allowed else 0, 0, 0x01000000, 0)
    attribute = Attribute(19, ctypes.addressof(accent), ctypes.sizeof(accent))
    handle = ctypes.c_void_p(int(window.winId()))
    try:
        done = ctypes.windll.user32.SetWindowCompositionAttribute(handle, ctypes.byref(attribute))
    except AttributeError:
        return False
    return bool(done and allowed)


def round_corners(window):
    if not core.WINDOWS:
        return
    handle = ctypes.c_void_p(int(window.winId()))
    if sys.getwindowsversion().build >= 22000:
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 33, ctypes.byref(ctypes.c_int(2)), 4)
        return
    scale = window.devicePixelRatioF()
    width, height, corner = (round(v * scale) for v in (window.width(), window.height(), 2 * RADIUS))
    gdi = ctypes.windll.gdi32
    gdi.CreateRoundRectRgn.restype = ctypes.c_void_p
    region = gdi.CreateRoundRectRgn(0, 0, width + 1, height + 1, corner, corner)
    ctypes.windll.user32.SetWindowRgn(handle, ctypes.c_void_p(region), True)  # Windows now owns the region


def set_tone(label, tone):
    if label.property("tone") != tone:
        label.setProperty("tone", tone)
        label.style().unpolish(label)
        label.style().polish(label)


class Line(QLabel):
    """One line of text that ends in '...' when the panel is too narrow."""

    def __init__(self, name="", tone=""):
        super().__init__()
        self.setObjectName(name)
        self.setProperty("tone", tone)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class Mark(QWidget):
    """A dot in the colour of the state."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(QSize(16, 19))  # as high as the text beside it
        self.tone, self.hollow = "dim", False

    def set(self, tone, hollow=False):
        if (tone, hollow) != (self.tone, self.hollow):
            self.tone, self.hollow = tone, hollow
            self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        centre = QPointF(8, 10)
        if self.hollow:
            painter.setPen(QPen(QColor(THEME[self.tone]), 1.5))
            painter.drawEllipse(centre, 3.3, 3.3)
            return
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint(self.tone, 55))
        painter.drawEllipse(centre, 7, 7)
        painter.setBrush(QColor(THEME[self.tone]))
        painter.drawEllipse(centre, 3.6, 3.6)


class Bar(QWidget):
    """How much of a run is done."""

    def __init__(self, height=7):
        super().__init__()
        self.setFixedHeight(height)
        self.tone, self.fraction = "run", 0.0

    def set(self, tone, fraction):
        if (tone, fraction) != (self.tone, self.fraction):
            self.tone, self.fraction = tone, fraction
            self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        height = self.height()
        painter.setBrush(QColor(255, 255, 255, 34))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), height), height / 2, height / 2)
        if self.fraction > 0:
            width = max(height, self.width() * min(self.fraction, 1))
            fill = QLinearGradient(0, 0, width, 0)
            fill.setColorAt(0, tint(self.tone, 130))
            fill.setColorAt(1, QColor(THEME[self.tone]))
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(0, 0, width, height), height / 2, height / 2)


class IconButton(QPushButton):
    """A small window button. Its picture is a few lines on a 10 x 10 grid."""
    LINES = {"close": [(1, 1, 9, 9), (9, 1, 1, 9)], "minimize": [(1, 5, 9, 5)],
             "shrink": [(1, 6, 4, 6), (4, 6, 4, 9), (9, 4, 6, 4), (6, 4, 6, 1), (4, 6, 0.5, 9.5), (6, 4, 9.5, 0.5)],
             "grow": [(6, 1, 9, 1), (9, 1, 9, 4), (1, 6, 1, 9), (1, 9, 4, 9), (9, 1, 5.7, 4.3), (1, 9, 4.3, 5.7)],
             "pin": [(3, 1, 7, 1), (3.6, 1, 3.6, 4.6), (6.4, 1, 6.4, 4.6), (3.6, 4.6, 2, 6.4), (6.4, 4.6, 8, 6.4),
                     (2, 6.4, 8, 6.4), (5, 6.4, 5, 9.6)]}

    def __init__(self, icon, tip, action=None):
        super().__init__()
        self.setFixedSize(28, 26)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set(icon, tip)
        if action:
            self.clicked.connect(lambda: action())

    def set(self, icon, tip):
        self.icon_name = icon
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lit = self.underMouse() or self.isChecked()
        if lit or self.hasFocus():
            painter.setPen(QPen(QColor(THEME["work"]), 1) if self.hasFocus() else Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 34 if lit else 0))
            painter.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 7, 7)
        painter.setPen(QPen(QColor(THEME["text" if lit else "dim"]), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.translate((self.width() - 10) / 2, (self.height() - 10) / 2)
        for x1, y1, x2, y2 in self.LINES[self.icon_name]:
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))


class Edge(QWidget):
    """An invisible part of the window's edge that changes its size."""

    def __init__(self, window, left, top, right, bottom):
        super().__init__(window)
        self.sides, edge = (left, top, right, bottom), Qt.Edge
        self.edges = Qt.Edge(0)
        for on, side in zip(self.sides, (edge.LeftEdge, edge.TopEdge, edge.RightEdge, edge.BottomEdge)):
            if on:
                self.edges |= side
        shape = Qt.CursorShape
        self.setCursor(shape.SizeHorCursor if not (top or bottom) else shape.SizeVerCursor if not (left or right) else
                       shape.SizeFDiagCursor if left == top else shape.SizeBDiagCursor)

    def place(self, width, height, thick=5, corner=12):
        left, top, right, bottom = self.sides
        if (left or right) and (top or bottom):
            self.setGeometry(width - corner if right else 0, height - corner if bottom else 0, corner, corner)
        elif left or right:
            self.setGeometry(width - thick if right else 0, corner, thick, height - 2 * corner)
        else:
            self.setGeometry(corner, height - thick if bottom else 0, width - 2 * corner, thick)
        self.raise_()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemResize(self.edges)


class Row(QFrame):
    """An area that opens and closes its details, with the mouse or the keyboard."""
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("row")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def mousePressEvent(self, event):
        event.accept()  # otherwise the press would move the window

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


def column(parent, spacing=0, margins=(0, 0, 0, 0)):
    layout = QVBoxLayout(parent)
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    return layout


def text_block(name="", tone="", mono=False):
    label = QLabel()
    label.setObjectName(name)
    label.setProperty("tone", tone)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
    if mono:
        label.setStyleSheet(f"font-family: '{mono_family()}'; font-size: 8.5pt;")
    return label


def mono_family():
    families = QFontDatabase.families()
    return next((f for f in ("Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono") if f in families), "monospace")


def breakable(text):
    """Lets a long path or option wrap at its separators."""
    return re.sub(r"([\\/_])", "\\1\u200b", text)


def button(text, action, name=""):
    result = QPushButton(text)
    result.setObjectName(name)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    result.clicked.connect(lambda: action())
    return result


def arrange(layout, widgets):
    """Put the widgets in this order and touch only those that moved."""
    for position, widget in enumerate(widgets):
        if layout.indexOf(widget) != position:
            layout.removeWidget(widget)
            layout.insertWidget(position, widget)


# ---------------------------------------------------------------- parts of the panel


class RunView(QWidget):
    def __init__(self, panel, key):
        super().__init__()
        self.panel, self.key, self.run, self.confirming = panel, key, None, False
        outer = column(self)
        self.row = Row()
        self.row.clicked.connect(lambda: panel.toggle(key))
        grid = QHBoxLayout(self.row)
        grid.setContentsMargins(6, 5, 6, 5)
        grid.setSpacing(8)
        self.mark = Mark()
        grid.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(1)
        first = QHBoxLayout()
        first.setSpacing(6)
        self.script, self.options = QLabel(), Line(tone="dim")
        self.script.setObjectName("script")
        self.script.setTextFormat(Qt.TextFormat.PlainText)
        self.name = Line()
        self.time = QLabel()
        self.time.setProperty("tone", "dim")
        first.addWidget(self.script)
        first.addWidget(self.options, 1)
        first.addWidget(self.name, 1)
        first.addWidget(self.time)
        words.addLayout(first)
        self.progress = QWidget()
        progress = QHBoxLayout(self.progress)
        progress.setContentsMargins(0, 1, 0, 1)
        progress.setSpacing(10)
        self.bar, self.percent = Bar(), QLabel()
        self.percent.setObjectName("percent")
        progress.addWidget(self.bar, 1)
        progress.addWidget(self.percent)
        words.addWidget(self.progress)
        second = QHBoxLayout()
        second.setSpacing(8)
        self.stage, self.output = QLabel(), Line("small", "dim")
        self.stage.setObjectName("small")
        second.addWidget(self.stage)
        second.addWidget(self.output, 1)
        words.addLayout(second)
        grid.addLayout(words, 1)
        outer.addWidget(self.row)

        self.details = QWidget()
        inner = column(self.details, 8, (30, 4, 8, 10))
        self.log = text_block("output", mono=True)
        self.facts, self.command = text_block(tone="dim"), text_block(tone="dim", mono=True)
        for widget in (self.log, self.facts, self.command):
            inner.addWidget(widget)
        self.actions = QWidget()
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        self.open_log = button("Open log", lambda: panel.open_log(self.run))
        actions.addWidget(self.open_log)
        actions.addWidget(button("Folder", lambda: panel.attempt(core.open_path, self.run["cwd"])))
        actions.addStretch(1)
        actions.addWidget(button("Stop run", lambda: self.confirm(True), "danger"))
        inner.addWidget(self.actions)
        self.question = QWidget()
        question = column(self.question, 8)
        warning = text_block()
        warning.setText("Stop this run? Its unsaved results are lost. A script or loop that started it "
                        "can start the next step.")
        question.addWidget(warning)
        choice = QHBoxLayout()
        self.keep = button("Keep running", lambda: self.confirm(False))
        choice.addWidget(self.keep)
        choice.addStretch(1)
        choice.addWidget(button("Stop run", self.stop, "stop"))
        question.addLayout(choice)
        inner.addWidget(self.question)
        outer.addWidget(self.details)

    def confirm(self, asking):
        self.confirming = asking
        self.show_details()
        if asking:
            self.keep.setFocus()

    def stop(self):
        self.confirm(False)
        self.panel.stop(self.run)

    def refresh(self, run):
        self.run = run
        state, _, age = core.run_row(run)
        loop = run["waiting_loop"]
        tone = {"Running": "run", "Error in log": "error", "Quiet": "need", "Leftover": "need"}.get(state, "dim")
        script, options = core.split_title(run["title"])
        self.script.setVisible(not loop)
        self.options.setVisible(not loop)
        self.name.setVisible(loop)
        self.script.setText(script)
        self.options.setText(options)
        self.name.setText(run["title"])
        set_tone(self.name, "" if state == "Leftover" else "dim")
        self.time.setText(age)
        self.mark.set(tone, loop)
        self.progress.setVisible(bool(run["progress"]))
        if run["progress"]:
            self.bar.set(tone, run["progress"][0])
            self.percent.setText(f"{100 * run['progress'][0]:.0f}%")
            set_tone(self.percent, tone)
        stage = "" if state in ("Running", "Waiting") else state
        if run["progress"]:
            # "12%" would only repeat the number beside the bar
            counted = "" if run["progress"][1].endswith("%") else run["progress"][1]
            stage = ", ".join(filter(None, (stage, counted)))
        self.stage.setText(stage)
        self.stage.setVisible(bool(stage))
        set_tone(self.stage, tone)
        newest = run["lines"][-1] if run["lines"] else ""
        if run["step"]:
            newest = "Now " + " ".join(core.split_title(run["step"])) + ("    " + newest if newest else "")
        self.output.setText(newest or ("" if loop else "No output yet"))
        self.output.setVisible(not loop or state == "Leftover")
        self.row.setAccessibleName(f"{run['title']}, {state}, {age}, {stage} {newest}")
        self.show_details()

    def show_details(self):
        is_open = self.panel.expanded == self.key
        self.details.setVisible(is_open)
        if not is_open:
            self.confirming = False
            return
        run = self.run
        self.log.setText("\n".join(run["lines"][-8:]))
        self.log.setVisible(bool(run["lines"]))
        facts = [f"{run['cpu']:.1f} processor cores", f"{run['memory'] / 2**30:.1f} GB memory"]
        if run["written"]:
            facts.append(f"last output {core.duration(time.time() - run['written'])} ago")
        self.facts.setText(", ".join(facts))
        self.command.setText(breakable(run["command"][:700]))
        self.open_log.setEnabled(bool(run["log"]))
        self.actions.setVisible(not self.confirming)
        self.question.setVisible(self.confirming)


class SessionView(QFrame):
    def __init__(self, panel, key):
        super().__init__()
        self.setObjectName("card")
        self.panel, self.key, self.session, self.runs = panel, key, None, {}
        outer = column(self, 2, (6, 6, 6, 6))
        self.row = Row()
        self.row.clicked.connect(lambda: panel.toggle(key))
        grid = QHBoxLayout(self.row)
        grid.setContentsMargins(6, 5, 6, 5)
        grid.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(3)
        first = QHBoxLayout()
        first.setSpacing(8)
        self.name, self.state = Line("name"), QLabel()
        self.state.setObjectName("pill")
        first.addWidget(self.name, 1)
        first.addWidget(self.state)
        words.addLayout(first)
        self.doing = Line(tone="dim")
        words.addWidget(self.doing)
        grid.addLayout(words, 1)
        outer.addWidget(self.row)

        self.details = QWidget()
        inner = column(self.details, 4, (7, 4, 7, 10))
        self.parts = []
        for title in ("Project", "You asked", "Last action", "Last reply"):
            label, value = QLabel(title), text_block()
            label.setProperty("tone", "dim")
            inner.addWidget(label)
            inner.addWidget(value)
            inner.addSpacing(4)
            self.parts.append((label, value))
        actions = QHBoxLayout()
        self.open = button("Open session", lambda: panel.attempt(core.open_in_vscode, self.session))
        actions.addWidget(self.open)
        actions.addWidget(button("Folder", lambda: panel.attempt(core.open_path, self.session["cwd"])))
        self.copy = button("Copy command", self.copy_resume)
        self.copy.setToolTip(f"claude --resume {key}, to continue this session in a terminal")
        actions.addWidget(self.copy)
        actions.addStretch(1)
        inner.addLayout(actions)
        outer.addWidget(self.details)

        self.rule = QFrame()
        self.rule.setObjectName("rule")
        self.rule.setFixedHeight(1)
        outer.addWidget(self.rule)
        self.run_box = QWidget()
        self.run_list = column(self.run_box)
        outer.addWidget(self.run_box)
        self.loops = Row()
        loops = QHBoxLayout(self.loops)
        loops.setContentsMargins(30, 3, 6, 3)
        self.loops_text = Line(tone="dim")
        loops.addWidget(self.loops_text)
        self.loops.clicked.connect(lambda: panel.toggle_loops(key))
        outer.addWidget(self.loops)

    def copy_resume(self):
        QApplication.clipboard().setText(f"claude --resume {self.key}")
        self.copy.setText("Copied")
        QTimer.singleShot(1500, lambda: self.copy.setText("Copy command"))

    def refresh(self, session):
        self.session = session
        state, doing, age = core.session_row(session)
        tone = {"Needs you": "need", "Working": "work"}.get(state, "dim")
        needs = state == "Needs you"
        idle = tone == "dim" and not session["runs"]
        busy = [r for r in session["runs"] if not r["waiting_loop"] or r["leftover"]]
        loops = [r for r in session["runs"] if r["waiting_loop"] and not r["leftover"]]
        if tone == "dim" and busy:  # the session waits, its programs do not
            tone, state, age = "run", "Running", ""
        set_tone(self, "need" if needs else "idle" if idle else "")
        self.name.setObjectName("idle" if idle else "name")
        set_tone(self.name, "dim" if idle else "")
        self.state.setObjectName("small" if idle else "pill")
        self.name.setText(session["name"])
        self.name.setToolTip(session["name"])
        self.state.setText(age if idle and state == "Idle" else f"{state} {age}".strip())
        self.state.setProperty("tone", None)  # also applies the changed name
        set_tone(self.state, tone)
        self.doing.setText(doing)
        # A quiet session without runs needs one line only.
        self.doing.setVisible(bool(doing) and not idle)
        set_tone(self.doing, "" if needs else "dim")
        self.row.setAccessibleName(f"{session['name']}, {state} {age}. {doing}")
        is_open = self.panel.expanded == self.key
        self.details.setVisible(is_open)
        if is_open:
            last = session["last"]
            values = (session["cwd"], last.get("prompt", ""), last.get("plan") or last.get("tool", ""), last.get("reply", ""))
            for (label, value), text in zip(self.parts, values):
                text = core.plain(text).strip()
                value.setText(breakable(text[:700] + ("..." if len(text) > 700 else "")))
                label.setVisible(bool(text))
                value.setVisible(bool(text))
            self.open.setVisible(session["where"] == "claude-vscode")
        show_loops = self.key in self.panel.open_loops
        shown = busy + (loops if show_loops else [])
        for key in set(self.runs) - {r["id"] for r in shown}:
            old = self.runs.pop(key)
            old.hide()
            old.deleteLater()
        for run in shown:
            if run["id"] not in self.runs:
                self.runs[run["id"]] = RunView(self.panel, run["id"])
            self.runs[run["id"]].refresh(run)
        arrange(self.run_list, [self.runs[r["id"]] for r in shown])
        self.run_box.setVisible(bool(shown))
        self.rule.setVisible(bool(session["runs"]))
        self.loops.setVisible(bool(loops))
        count = f"{len(loops)} waiting loop{'s' * (len(loops) > 1)}"
        self.loops_text.setText(("Hide " if show_loops else "Show ") + count)
        self.loops.setAccessibleName(self.loops_text.text())


class Section(QWidget):
    """A heading with its sessions. The idle section can be closed."""

    def __init__(self, title, panel, closes=False):
        super().__init__()
        self.title, self.closes, self.panel = title, closes, panel
        outer = column(self, 6, (0, 0, 0, 10))
        self.heading = Row() if closes else QFrame()
        line = QHBoxLayout(self.heading)
        line.setContentsMargins(6, 2, 6, 2)
        self.label = Line("section", "dim")
        line.addWidget(self.label)
        if closes:
            self.heading.clicked.connect(panel.toggle_idle)
        outer.addWidget(self.heading)
        self.box = QWidget()
        self.cards = column(self.box, 0 if closes else 8)
        outer.addWidget(self.box)

    def refresh(self, views):
        self.setVisible(bool(views))
        is_open = not self.closes or self.panel.idle_open
        self.label.setText(f"{self.title}, {len(views)}" + ("" if not self.closes else "    Hide" if is_open else "    Show"))
        self.heading.setAccessibleName(self.label.text())
        arrange(self.cards, views)
        self.box.setVisible(is_open)


class StripRow(Row):
    """One session in the small window: its name, its state and the progress of its runs."""

    def __init__(self, panel, key):
        super().__init__()
        self.clicked.connect(lambda: panel.show_session(key))
        inner = column(self, 5, (8, 6, 10, 7))
        line = QHBoxLayout()
        line.setSpacing(7)
        self.mark, self.name, self.state = Mark(), Line(), QLabel()
        self.state.setObjectName("script")
        line.addWidget(self.mark)
        line.addWidget(self.name, 1)
        line.addWidget(self.state)
        inner.addLayout(line)
        self.bars = [Bar(5) for _ in range(3)]
        for bar in self.bars:
            inner.addWidget(bar)

    def refresh(self, session):
        state = core.session_row(session)[0]
        runs = [r for r in session["runs"] if not r["waiting_loop"]]
        measured = [r for r in runs if r["progress"]][:len(self.bars)]
        count = f"{len(runs)} run{'s' * (len(runs) != 1)}"
        if state == "Needs you":
            tone, text = "need", state
        elif any(r["error"] for r in runs):
            tone, text = "error", "Error in log"
        elif runs:
            tone, text = "run", f"{100 * measured[0]['progress'][0]:.0f}%" if measured and len(runs) == 1 else count
        else:
            tone, text = ("work" if state == "Working" else "dim"), state
        self.mark.set(tone, tone == "dim")
        self.name.setText(session["name"])
        self.state.setText(text)
        set_tone(self.state, tone)
        for bar, run in zip(self.bars, measured + [None] * len(self.bars)):
            bar.setVisible(bool(run))
            if run:
                bar.set("error" if run["error"] else "run", run["progress"][0])
        self.setAccessibleName(f"{session['name']}, {text}. Open the large window")


class Bridge(QObject):
    scanned = Signal(object)
    failed = Signal(str)


class Panel(QWidget):
    def __init__(self, scanner=None, settings=None):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint |
                            Qt.WindowType.WindowMinimizeButtonHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Claude sessions")
        self.setStyleSheet(style())
        self.settings = settings or QSettings("claude-session-widget", "panel")
        self.expanded, self.open_loops = None, set()
        self.idle_open = self.settings.value("idle_open", True, bool)
        self.sessions, self.views, self.strip_views, self.updated, self.failure = [], {}, {}, time.time(), ""
        self.compact, self.glass, self.glow = False, False, "work"
        self.wake, self.bridge = threading.Event(), Bridge()
        self.bridge.scanned.connect(self.receive)
        self.bridge.failed.connect(self.fail)

        outer = column(self)
        top = QHBoxLayout()
        top.setContentsMargins(18, 10, 10, 0)
        top.setSpacing(2)
        self.title = Line("title", "dim")
        self.title.setText("Claude sessions")
        self.pin = IconButton("pin", "Keep this window above all others")
        self.pin.setCheckable(True)
        self.pin.setChecked(self.settings.value("on_top", True, bool))
        self.pin.toggled.connect(self.set_on_top)
        self.shrink = IconButton("shrink", "", lambda: self.set_compact(not self.compact))
        top.addWidget(self.title, 1)
        top.addWidget(self.pin)
        top.addWidget(self.shrink)
        top.addWidget(IconButton("minimize", "Minimize", self.showMinimized))
        top.addWidget(IconButton("close", "Close. Your sessions and runs continue", self.close))
        outer.addLayout(top)
        self.header = QWidget()
        words = column(self.header, 1, (18, 2, 18, 14))
        self.headline, self.summary = Line("headline"), Line(tone="dim")
        self.headline.setText("Looking for sessions")
        words.addWidget(self.headline)
        words.addWidget(self.summary)
        outer.addWidget(self.header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("list")
        inner = column(content, 0, (12, 0, 4, 6))
        self.needs, self.active = Section("Needs you", self), Section("Active", self)
        self.idle = Section("Idle", self, closes=True)
        for section in (self.needs, self.active, self.idle):
            inner.addWidget(section)
        inner.addStretch(1)
        self.scroll.setWidget(content)
        self.scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(self.scroll, 1)
        self.strip = QWidget()
        self.strip_list = column(self.strip, 1, (8, 4, 8, 10))
        self.more = Line("small", "dim")
        self.more.setContentsMargins(0, 0, 0, 0)
        self.strip_list.addWidget(self.more)
        outer.addWidget(self.strip)
        outer.addSpacing(6)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setFocus()  # otherwise the first button has the focus frame from the start
        self.edges = [Edge(self, x < 0, y < 0, x > 0, y > 0) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y]

        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.pin.isChecked())
        self.full_size = self.settings.value("full_size") or QSize(440, 700)
        self.set_compact(self.settings.value("compact", False, bool), anchor=False)
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.move_inside(self.settings.value("position") or QPoint(area.right() - self.width() - 24, area.top() + 24))
        self.clock = QTimer(self, interval=5000)
        self.clock.timeout.connect(self.show_header)
        self.clock.start()
        if scanner:
            threading.Thread(target=self.work, args=(scanner,), daemon=True).start()

    # ---- data

    def work(self, scanner):
        while True:
            try:
                self.bridge.scanned.emit(scanner.scan())
            except RuntimeError:
                return  # the window is gone
            except Exception as error:  # keep the panel alive and show the reason
                self.bridge.failed.emit(f"{type(error).__name__}: {error}")
            self.wake.wait(SCAN_SECONDS)
            self.wake.clear()

    def receive(self, found):
        self.sessions, self.updated, self.failure = found, time.time(), ""
        self.refresh()

    def fail(self, message):
        self.failure = message
        self.show_header()

    def refresh(self):
        self.setUpdatesEnabled(False)
        groups = {"needs": [], "active": [], "idle": []}
        for session in self.sessions:
            key = session["id"]
            if key not in self.views:
                self.views[key] = SessionView(self, key)
            self.views[key].refresh(session)
            group = "needs" if session["status"] == "waiting" else \
                "active" if session["status"] == "busy" or session["runs"] else "idle"
            groups[group].append(self.views[key])
        for key in set(self.views) - {s["id"] for s in self.sessions}:
            old = self.views.pop(key)
            old.hide()
            old.deleteLater()
        self.needs.refresh(groups["needs"])
        self.active.refresh(groups["active"])
        self.idle.refresh(groups["idle"])
        self.refresh_strip([v.session for v in groups["needs"] + groups["active"]])
        self.show_header()
        self.setUpdatesEnabled(True)

    def refresh_strip(self, sessions):
        shown = sessions[:STRIP_ROWS]
        for key in set(self.strip_views) - {s["id"] for s in shown}:
            old = self.strip_views.pop(key)
            old.hide()
            old.deleteLater()
        for session in shown:
            if session["id"] not in self.strip_views:
                self.strip_views[session["id"]] = StripRow(self, session["id"])
            self.strip_views[session["id"]].refresh(session)
        arrange(self.strip_list, [self.strip_views[s["id"]] for s in shown])
        hidden = len(sessions) - len(shown)
        self.more.setText(f"   and {hidden} more" if hidden else "   All sessions are idle")
        self.more.setVisible(bool(hidden) or not shown)
        self.fit_strip()

    def fit_strip(self):
        if self.compact:
            self.strip.layout().activate()
            self.layout().activate()
            self.setFixedSize(STRIP_WIDTH, self.layout().sizeHint().height())

    def show_header(self):
        age = time.time() - self.updated
        if self.failure or age > STALE_SECONDS:
            self.summary.setText(self.failure or f"No update for {core.duration(age)}. Close and start the widget again.")
            set_tone(self.summary, "error")
            self.name_window(self.summary.text(), "error")
            return
        needs = sum(s["status"] == "waiting" for s in self.sessions)
        working = sum(s["status"] == "busy" for s in self.sessions)
        runs = sum(not r["waiting_loop"] for s in self.sessions for r in s["runs"])

        def count(number, word):
            return f"{number or 'No'} {word}{'s' * (number != 1)}"
        calculations = f"{count(runs, 'run')} in progress"
        self.headline.setText(f"{count(needs, 'session')} need{'s' * (needs == 1)} you" if needs else calculations)
        set_tone(self.headline, "need" if needs else "")
        rest = f"{working} of {count(len(self.sessions), 'session')} working"
        self.summary.setText(f"{calculations}, {rest}" if needs else rest)
        set_tone(self.summary, "dim")
        self.setWindowTitle(f"({needs}) Claude sessions" if needs else "Claude sessions")
        self.name_window(self.headline.text(), "need" if needs else "run" if runs else "work")

    def name_window(self, text, tone):
        """The small window has no headline, so its title says the same."""
        self.title.setText(text if self.compact else "Claude sessions")
        set_tone(self.title, tone if self.compact and tone in ("need", "error") else "" if self.compact else "dim")
        if tone != self.glow:
            self.glow = tone
            self.update()

    # ---- actions

    def toggle(self, key):
        self.expanded = None if self.expanded == key else key
        self.refresh()

    def show_session(self, key):
        """Open the large window at this session."""
        self.set_compact(False)
        self.expanded = key
        self.refresh()
        QTimer.singleShot(0, lambda: key in self.views and self.scroll.ensureWidgetVisible(self.views[key]))

    def toggle_loops(self, key):
        self.open_loops ^= {key}
        self.refresh()

    def toggle_idle(self):
        self.idle_open = not self.idle_open
        self.refresh()

    def attempt(self, action, *arguments):
        """Run a slow action outside the window's thread. An error appears in the header."""
        def body():
            try:
                action(*arguments)
            except Exception as error:
                self.bridge.failed.emit(f"{type(error).__name__}: {error}")
        threading.Thread(target=body, daemon=True).start()

    def open_log(self, run):
        # .output files have no associated program on Windows
        if core.WINDOWS:
            self.attempt(subprocess.Popen, ["notepad", run["log"]])
        else:
            self.attempt(core.open_path, run["log"])

    def stop(self, run):
        def body():
            alive = core.stop_run(run)
            self.wake.set()
            if alive:
                raise RuntimeError("could not stop process " + ", ".join(alive))
        self.attempt(body)

    # ---- window

    def set_compact(self, compact, anchor=True):
        """Change between the panel and the small strip. The corner nearest to the screen's side stays in place."""
        screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        corner = self.geometry().topRight() if self.geometry().center().x() > screen.center().x() else None
        if compact and not self.compact and anchor:
            self.full_size = self.size()
        self.compact = compact
        self.shrink.set("grow" if compact else "shrink", "Show the large panel" if compact else "Shrink to a small strip")
        self.header.setVisible(not compact)
        self.scroll.setVisible(not compact)
        self.pin.setVisible(not compact)
        self.strip.setVisible(compact)
        for edge in self.edges:
            edge.setVisible(not compact)
        if compact:
            self.fit_strip()
        else:
            self.setMinimumSize(360, 300)
            self.setMaximumSize(16777215, 16777215)
            self.resize(self.full_size)
        self.show_header()
        if anchor:
            place = self.pos()
            if corner:
                place.setX(corner.x() - self.width() + 1)
            self.move_inside(place)

    def move_inside(self, place):
        """Move the window, but keep it on a screen."""
        screen = QGuiApplication.screenAt(place + QPoint(self.width() // 2, 20)) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(max(area.left(), min(place.x(), area.right() + 1 - self.width())),
                  max(area.top(), min(place.y(), area.bottom() + 1 - self.height())))

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(Qt.PenStyle.NoPen)
        light = QRadialGradient(QPointF(self.width() * 0.2, 0), max(self.width() * 0.9, 260))
        light.setColorAt(0, tint(self.glow, 46))
        light.setColorAt(1, tint(self.glow, 0))
        for brush in (tint("back", 212 if self.glass else 250), light):
            painter.setBrush(brush)
            painter.drawRoundedRect(area, RADIUS, RADIUS)
        rim = QLinearGradient(0, 0, 0, self.height())
        rim.setColorAt(0, QColor(255, 255, 255, 80))
        rim.setColorAt(1, QColor(255, 255, 255, 28))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(rim, 1))
        painter.drawRoundedRect(area, RADIUS, RADIUS)

    def showEvent(self, event):
        super().showEvent(event)
        self.glass = frost(self)
        round_corners(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for edge in self.edges:
            edge.place(self.width(), self.height())
        if self.isVisible():
            round_corners(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.windowHandle().startSystemMove()

    def set_on_top(self, on_top):
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on_top)
        self.show()

    def come_forward(self):
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self.settings.setValue("full_size", self.full_size if self.compact else self.size())
        self.settings.setValue("position", self.pos())
        self.settings.setValue("compact", self.compact)
        self.settings.setValue("on_top", self.pin.isChecked())
        self.settings.setValue("idle_open", self.idle_open)
        event.accept()


def main():
    if core.WINDOWS:  # own taskbar button and icon instead of Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("claude.session.widget")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    if core.WINDOWS:
        app.setFont(QFont("Segoe UI", 9))
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.png"))))
    socket = QLocalSocket()
    if core.WINDOWS:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    socket.connectToServer(INSTANCE)
    if socket.waitForConnected(300):  # already open: that window comes to the front
        return 0
    QLocalServer.removeServer(INSTANCE)
    server = QLocalServer()
    server.listen(INSTANCE)
    panel = Panel(core.Scanner())

    def visit():
        connection = server.nextPendingConnection()
        connection.disconnected.connect(connection.deleteLater)
        panel.come_forward()
    server.newConnection.connect(visit)
    panel.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
