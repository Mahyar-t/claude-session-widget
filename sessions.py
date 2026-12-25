# /// script
# requires-python = ">=3.9"
# dependencies = ["psutil>=6"]
# ///
"""Finds all Claude Code sessions on this computer and what they run.

Sessions come from ~/.claude/sessions. A run is found by the variable
CLAUDE_CODE_SESSION_ID, which every process started by a session inherits. This also
finds runs that were detached (nohup) and are no longer children of the session.
Nothing is written to Claude Code's files and nothing is sent over the network.
"""
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import psutil

WINDOWS = sys.platform == "win32"
CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
MIN_RUN_SECONDS = 10          # shorter commands are not listed
QUIET_SECONDS = 30 * 60       # no output and no CPU for this long: marked as quiet

SHELLS = {"bash", "sh", "zsh", "dash", "fish", "cmd", "powershell", "pwsh", "nohup", "timeout", "env", "setsid"}
HELPERS = SHELLS | {"sleep", "tail", "grep", "cat", "tee", "head", "cut", "tr", "awk", "sed", "find", "ps",
                    "date", "tasklist", "wsl", "uv", "uvx", "chcp", "xargs", "jq"}
IGNORED = {"conhost", "wslhost", "openconsole"}

# ---------------------------------------------------------------- processes


if WINDOWS:
    from ctypes import wintypes as W

    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _nt = ctypes.WinDLL("ntdll")

    class _Entry(ctypes.Structure):
        _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", ctypes.c_size_t),
                    ("module", W.DWORD), ("threads", W.DWORD), ("ppid", W.DWORD), ("priority", W.LONG),
                    ("flags", W.DWORD), ("exe", W.WCHAR * 260)]

    _k.CreateToolhelp32Snapshot.restype = W.HANDLE
    _k.OpenProcess.restype = W.HANDLE
    _k.GetCurrentProcess.restype = W.HANDLE
    _k.CloseHandle.argtypes = [W.HANDLE]
    for _f in (_k.Process32FirstW, _k.Process32NextW):
        _f.argtypes = [W.HANDLE, ctypes.POINTER(_Entry)]
    _k.ReadProcessMemory.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    _k.DuplicateHandle.argtypes = [W.HANDLE, W.HANDLE, W.HANDLE, ctypes.POINTER(W.HANDLE), W.DWORD, W.BOOL, W.DWORD]
    _k.GetFileType.argtypes = [W.HANDLE]
    _k.GetFinalPathNameByHandleW.argtypes = [W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD]
    _nt.NtQueryInformationProcess.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.ULONG, ctypes.c_void_p]
    _ACCESS = 0x0400 | 0x0010 | 0x0040  # query, read memory, duplicate handles

    def snapshot():
        """All processes as (pid, parent pid, name). Much faster here than psutil."""
        handle = _k.CreateToolhelp32Snapshot(2, 0)
        entry, rows = _Entry(), []
        entry.size = ctypes.sizeof(_Entry)
        more = _k.Process32FirstW(handle, ctypes.byref(entry))
        while more:
            rows.append((entry.pid, entry.ppid, entry.exe))
            more = _k.Process32NextW(handle, ctypes.byref(entry))
        _k.CloseHandle(handle)
        return rows

    def accessible(pid):
        handle = _k.OpenProcess(_ACCESS, False, pid)
        if handle:
            _k.CloseHandle(handle)
        return bool(handle)

    def output_file(pid):
        """The file that standard output (or standard error) of a process goes to, or None."""
        process = _k.OpenProcess(_ACCESS, False, pid)
        if not process:
            return None
        try:
            basic, value = (ctypes.c_size_t * 6)(), ctypes.c_size_t()
            if _nt.NtQueryInformationProcess(process, 0, basic, ctypes.sizeof(basic), None):
                return None
            _k.ReadProcessMemory(process, basic[1] + 0x20, ctypes.byref(value), 8, None)
            parameters = value.value
            for offset in (0x28, 0x30):  # StandardOutput, StandardError (64-bit Windows)
                value.value = 0
                _k.ReadProcessMemory(process, parameters + offset, ctypes.byref(value), 8, None)
                copy = W.HANDLE()
                if not value.value or not _k.DuplicateHandle(process, value.value, _k.GetCurrentProcess(),
                                                             ctypes.byref(copy), 0, False, 2):
                    continue
                try:
                    if _k.GetFileType(copy) == 1:  # a file on disk, not a pipe or a console
                        text = ctypes.create_unicode_buffer(2048)
                        if _k.GetFinalPathNameByHandleW(copy, text, 2048, 0):
                            return re.sub(r"^\\\\\?\\(UNC\\)?", lambda m: "\\\\" if m[1] else "", text.value)
                finally:
                    _k.CloseHandle(copy)
        finally:
            _k.CloseHandle(process)
        return None
else:
    def snapshot():
        return [(p.pid, p.info["ppid"], p.info["name"] or "") for p in psutil.process_iter(["ppid", "name"])]

    def accessible(pid):
        return True

    def output_file(pid):
        for descriptor in (1, 2):  # Linux; macOS has no /proc
            try:
                path = os.readlink(f"/proc/{pid}/fd/{descriptor}")
            except OSError:
                continue
            if path.startswith("/") and not path.startswith("/dev/"):
                return path
        return None


TASK_PATH = re.compile(r"[\\/]([0-9a-f]{8}-[0-9a-f-]{27})[\\/]tasks[\\/]([\w-]+)\.output$")
SCRATCH_PATH = re.compile(r"[\\/]claude[\\/]s[\\/](\d+)[\\/]")


def short_name(exe):
    return re.sub(r"\.exe$", "", exe.lower())


class Processes:
    """Processes that belong to sessions. Each new process is examined only once."""

    def __init__(self):
        self.known = {}
        self.scratch = {}  # scratch folder number -> session id
        self.cpu = {}

    def examine(self, pid, ppid, exe):
        info = {"pid": pid, "ppid": ppid, "name": short_name(exe), "session": None, "readable": False}
        if info["name"] in IGNORED or pid == os.getpid() or not accessible(pid):
            return info
        try:
            process = psutil.Process(pid)
            info["created"] = process.create_time()
            info["readable"] = True
            info["session"] = process.environ().get("CLAUDE_CODE_SESSION_ID")
        except (psutil.Error, OSError):
            pass
        return info

    def runs(self):
        rows = snapshot()
        fresh = {}
        for pid, ppid, exe in rows:
            key = (pid, ppid, exe)
            fresh[key] = self.known.get(key) or self.examine(*key)
        self.known = fresh
        by_pid = {p["pid"]: p for p in fresh.values() if p["readable"]}
        kept = {}
        for p in by_pid.values():
            if p["name"] == "claude" or not (p["session"] or p["name"] in SHELLS):
                continue
            p["out"] = output_file(p["pid"])
            kept[p["pid"]] = p
            scratch = SCRATCH_PATH.search(p["out"] or "")
            if scratch and p["session"]:
                self.scratch[scratch[1]] = p["session"]

        def parent(p):
            q = by_pid.get(p["ppid"])
            return q if q and q["created"] <= p["created"] else None  # a pid can be reused

        groups = {}
        for p in kept.values():
            top = p
            while parent(top) and parent(top)["pid"] in kept:
                top = parent(top)
            groups.setdefault(top["pid"], []).append(p)

        found, attended = [], set()
        for pid, members in groups.items():
            top = by_pid[pid]
            above = parent(top)
            if above and above["name"] == "claude" and top["name"] not in SHELLS:
                continue  # an MCP server, not a run
            session = next((m["session"] for m in members if m["session"]), None)
            task = None
            for m in members:
                path = m["out"] or ""
                match, scratch = TASK_PATH.search(path), SCRATCH_PATH.search(path)
                if match:
                    session, task = session or match[1], task or match[2]
                elif scratch:
                    session = session or self.scratch.get(scratch[1])
            if above and above["name"] == "claude":
                attended.add(task)
            if not session or time.time() - top["created"] < MIN_RUN_SECONDS:
                continue
            run = self.describe(top, members, session, task)
            if run:
                found.append(run)
        for run in found:
            # The Claude process of this background command has ended, so nobody waits for it. Git Bash detaches
            # the parts of a command that it starts with '&', so one attended part is enough.
            run["leftover"] = bool(run["waiting_loop"] and run["task"] and run["task"] not in attended)
        alive = {(m["pid"], m["created"]) for m in kept.values()}
        self.cpu = {key: value for key, value in self.cpu.items() if key in alive}
        return found

    def describe(self, top, members, session, task):
        members.sort(key=lambda m: m["created"])
        now, cpu, memory = time.time(), 0.0, 0
        for m in members:
            try:
                process = psutil.Process(m["pid"])
                if "command" not in m:
                    m["command"], m["cwd"] = process.cmdline(), process.cwd()
                used = sum(process.cpu_times()[:2])
                memory += process.memory_info().rss
            except (psutil.Error, OSError):
                m.setdefault("command", [])
                m.setdefault("cwd", "")
                continue
            key = (m["pid"], m["created"])
            before = self.cpu.get(key)
            self.cpu[key] = (now, used)
            if before and now > before[0]:
                cpu += (used - before[1]) / (now - before[0])
        # A Windows virtual environment starts Python twice with the same arguments.
        workers, seen = [], set()
        for m in members:
            title = run_title(m["command"])
            if m["name"] not in HELPERS and title and title not in seen:
                seen.add(title)
                workers.append((title, m))
        if any("mcp" in title.lower().split("/")[-1] and not m["out"] for title, m in workers):
            return None
        logs = {m["out"] for m in members if m["out"]}
        log = max(logs, key=modified, default=None)
        last = workers[-1][1] if workers else members[0]
        return {
            "session": session, "task": task, "log": log, "cpu": cpu, "memory": memory,
            "started": top["created"], "waiting_loop": not workers,
            "title": workers[0][0] if workers else "", "script": shell_script(members), "step": workers[-1][0] if len(workers) > 1 else "",
            "command": subprocess.list2cmdline(last["command"]),
            "cwd": next((m["cwd"] for m in reversed(members) if m["cwd"]), ""),
            "members": [(m["pid"], m["created"], m["name"]) for m in members],
            "id": f"{top['pid']}-{top['created']:.0f}",
        }


INTERPRETER = re.compile(r"^(python|pythonw|pypy|node|ruby|perl|julia|rscript|java|deno|bun)[\d.]*(\.exe)?$", re.I)


def run_title(command):
    """'python -u benchmarks/run.py --out x' -> 'run.py --out x'."""
    if not command:
        return ""
    words = list(command)
    if INTERPRETER.match(re.split(r"[\\/]", words[0])[-1]) and len(words) > 1:
        words = words[1:]
        while len(words) > 1 and words[0].startswith("-"):
            if words[0] == "-c":
                return "python -c " + " ".join(words[1].split())[:60]
            words = words[1:]
    words[0] = re.split(r"[\\/]", words[0])[-1]
    return " ".join(words)


def shell_script(members):
    """The script file that a shell runs, such as 'after_forty.sh'."""
    for m in members:
        if m["name"] in SHELLS and len(m["command"]) > 1 and not m["command"][1].startswith(("-", "/")):
            return run_title(m["command"][1:])
    return ""


def modified(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def stop_run(run):
    """Stop all processes of a run. Returns the names of those that are still alive."""
    targets = []
    for pid, created, name in run["members"]:
        try:
            process = psutil.Process(pid)
            if abs(process.create_time() - created) > 1 or process.name().lower().startswith("claude"):
                continue
            targets += [process] + process.children(recursive=True)
        except psutil.Error:
            pass
    targets = list(dict.fromkeys(targets))
    for process in targets:  # oldest first, so that a shell loop cannot start the next step
        try:
            process.kill()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(targets, timeout=5)
    return [str(p.pid) for p in alive]


# ---------------------------------------------------------------- stage of a run

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
BAR = re.compile(r"(\d{1,3})%\|")                                                      # tqdm
PERCENT = re.compile(r"\b(?:progress|complete|completed|done)\W{0,3}(\d{1,3})(?:\.\d+)?\s?%"
                     r"|(\d{1,3})(?:\.\d+)?\s?%\s*(?:done|complete|finished)", re.I)
BRACKET = re.compile(r"[\[(]\s*(\d+)\s*(?:/|of)\s*(\d+)\s*[\])]")
COUNT = re.compile(r"\b(?:step|stage|epoch|iteration|iter|sample|seed|run|task|job|batch|case|file|point|box|voltage)s?"
                   r"\W{0,3}(\d+)\s*(?:/|of)\s*(\d+)\b", re.I)
ERROR = re.compile(r"^Traceback \(most recent|^\w*(Error|Exception)\b.*:|\bFAILED\b|^fatal:", re.M)


def tail(path, size=32768):
    with open(path, "rb") as handle:
        handle.seek(0, 2)
        handle.seek(max(0, handle.tell() - size))
        return handle.read().decode("utf-8", "replace")


def log_lines(text):
    lines = [ANSI.sub("", line).split("\r")[-1].strip() for line in text.replace("\r\n", "\n").split("\n")]
    return [line for line in lines if line]


def progress(lines):
    """(fraction, label) from the newest line that states its progress, else None.

    Only unambiguous forms count. A number such as '+1.93%' in a result is not progress.
    """
    for line in reversed(lines[-200:]):
        bar = BAR.search(line)
        percent = PERCENT.search(line)
        if bar or percent:
            value = int(bar[1] if bar else percent[1] or percent[2])
            if value <= 100:
                return value / 100, f"{value}%"
        count = BRACKET.search(line) or COUNT.search(line)
        if count and 0 <= int(count[1]) <= int(count[2]) and int(count[2]) > 1:
            return int(count[1]) / int(count[2]), f"{count[1]} of {count[2]}"
    return None


def add_stage(run):
    run.update(lines=[], progress=None, error=False, written=None)
    if run["log"]:
        try:
            run["lines"] = log_lines(tail(run["log"]))
            run["written"] = modified(run["log"])
        except OSError:
            pass
        run["progress"] = progress(run["lines"])
        run["error"] = bool(ERROR.search("\n".join(run["lines"][-15:])))
    newest = max(run["written"] or 0, run["started"])
    run["quiet"] = not run["waiting_loop"] and time.time() - newest > QUIET_SECONDS and run["cpu"] < 0.01


# ---------------------------------------------------------------- sessions


class Transcripts:
    """Last prompt, reply and tool call of a session, read from the end of its transcript."""

    def __init__(self):
        self.paths, self.cache, self.tasks, self.searched, self.counts = {}, {}, {}, {}, {}

    def path(self, session):
        if session not in self.paths:
            found = next((CLAUDE / "projects").glob(f"*/{session}.jsonl"), None)
            if not found:
                return None
            self.paths[session] = found
        return self.paths[session]

    def read(self, session):
        path = self.path(session)
        if not path:
            return {}
        stamp = modified(path)
        if self.cache.get(session, (None,))[0] != stamp:
            self.cache[session] = stamp, self.parse(tail(path, 1 << 19))
        return self.cache[session][1]

    def tokens(self, session):
        path = self.path(session)
        if not path:
            return None
        if session not in self.counts:
            self.counts[session] = Tokens(path)
        try:
            return self.counts[session].update().values()
        except OSError:
            return None

    @staticmethod
    def parse(text):
        result = {"prompt": "", "reply": "", "tool": "", "plan": "", "steps": None, "title": ""}
        for line in text.split("\n"):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            result["title"] = event.get("customTitle") or event.get("aiTitle") or result["title"]
            message = event.get("message")
            if event.get("isSidechain") or event.get("isMeta") or not isinstance(message, dict):
                continue
            content = message.get("content")
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                words = (block.get("text") or "").strip()
                if block.get("type") == "text" and words:
                    if event.get("type") == "assistant":
                        result["reply"] = words
                    elif event.get("type") == "user" and not words.startswith("<") and not event.get("origin"):
                        result["prompt"], result["tool"] = words, ""
                elif block.get("type") == "tool_use":
                    given = block.get("input") or {}
                    todos = given.get("todos")
                    if isinstance(todos, list) and todos:
                        done = sum(t.get("status") == "completed" for t in todos)
                        current = next((t.get("content", "") for t in todos if t.get("status") == "in_progress"), "")
                        result["steps"] = [done, len(todos)]
                        result["plan"] = f"Plan {done} of {len(todos)} done. {current}".strip()
                        continue
                    about = given.get("description") or given.get("file_path") or given.get("pattern") or \
                        given.get("query") or given.get("url") or given.get("command") or ""
                    if given.get("file_path"):
                        about = re.split(r"[\\/]", about)[-1]
                    result["tool"] = f"{block.get('name')}: {' '.join(str(about).split())[:160]}".rstrip(": ")
        return result

    def task_name(self, session, task):
        """The description Claude gave to a background command."""
        path = self.path(session)
        if not task or not path:
            return ""
        if (session, task) not in self.tasks and self.searched.get((session, task)) != modified(path):
            self.searched[session, task] = modified(path)
            calls = {}
            with open(path, "rb") as handle:
                for line in handle:
                    if b"run_in_background" not in line and b"background" not in line:
                        continue
                    try:
                        content = json.loads(line)["message"]["content"]
                    except (ValueError, KeyError, TypeError):
                        continue
                    for block in content if isinstance(content, list) else []:
                        if not isinstance(block, dict):
                            continue
                        if block.get("type") == "tool_use":
                            calls[block.get("id")] = (block.get("input") or {}).get("description")
                        elif block.get("type") == "tool_result":
                            match = re.search(r"\(?ID: ([\w-]+)", str(block.get("content")))
                            if match and calls.get(block.get("tool_use_id")):
                                self.tasks[session, match[1]] = calls[block["tool_use_id"]]
        return self.tasks.get((session, task), "")

    def agents(self, session):
        path = self.path(session)
        folder = path.with_suffix("") / "subagents" if path else None
        if not folder or not folder.is_dir():
            return 0
        return sum(time.time() - modified(f) < 120 for f in folder.glob("agent-*.jsonl"))


def context_window(model, used):
    """Tokens that fit in a conversation with this model. Claude Code does not record it."""
    old = re.search(r"claude-(\d|haiku-4|(opus|sonnet)-4(-[0-5])?(-\d{8})?$)", model)
    return 200_000 if old and used <= 200_000 else 1_000_000


class Tokens:
    """Counts the tokens of one session. Reads only what was added to its transcript since the last time."""
    CHUNK = 32 << 20  # a long transcript is read in several scans

    def __init__(self, path):
        self.path, self.position, self.reply, self.model = path, 0, None, ""
        self.read = self.written = self.replies = self.context = self.summaries = 0
        self.history = deque(maxlen=240)

    def update(self):
        with open(self.path, "rb") as handle:
            handle.seek(self.position)
            data = handle.read(self.CHUNK)
        data = data[:data.rfind(b"\n") + 1]  # the last line may be half written
        self.position += len(data)
        for line in data.split(b"\n"):
            if b'"usage"' in line or b'"compact_boundary"' in line:
                try:
                    self.add(json.loads(line))
                except (ValueError, AttributeError, TypeError):
                    pass
        return self

    def add(self, event):
        if event.get("isSidechain"):
            return
        if event.get("subtype") == "compact_boundary":
            self.summaries += 1
            self.context = (event.get("compactMetadata") or {}).get("postTokens") or 0
            return
        message = event.get("message") or {}
        usage = message.get("usage")
        if event.get("type") != "assistant" or not usage or message.get("model") == "<synthetic>":
            return
        read = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        written = usage.get("output_tokens") or 0
        if self.reply and self.reply[0] == message.get("id"):  # one reply takes several lines
            self.read -= self.reply[1]
            self.written -= self.reply[2]
            self.history.pop()
        else:
            self.replies += 1
        self.reply, self.model = (message.get("id"), read, written), message.get("model") or ""
        self.read += read
        self.written += written
        self.context = read + written
        self.history.append(written)

    def values(self):
        return {"read": self.read, "written": self.written, "replies": self.replies, "context": self.context,
                "window": context_window(self.model, self.context), "summaries": self.summaries,
                "history": list(self.history)}


def open_sessions():
    found = []
    for path in (CLAUDE / "sessions").glob("*.json"):
        try:
            record = json.loads(path.read_text("utf-8"))
            if record.get("sessionId") and psutil.pid_exists(record["pid"]):
                found.append(record)
        except (OSError, ValueError, KeyError):
            pass  # being rewritten
    return found


def open_folders():
    """The folders that are open in the windows of VS Code."""
    folders = []
    for path in (CLAUDE / "ide").glob("*.lock"):
        try:
            folders += json.loads(path.read_text("utf-8"))["workspaceFolders"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return folders


def name_projects(sessions, folders):
    """Give every session the name of its project: the open folder that contains it, or else its own folder."""
    def key(path):
        return os.path.normcase(os.path.normpath(path))

    paths = {}
    for s in sessions:
        around = [f for f in folders if s["cwd"] and (key(s["cwd"]) + os.sep).startswith(key(f).rstrip(os.sep) + os.sep)]
        paths[s["id"]] = max(around, key=len, default=s["cwd"])
    parts = {key(p): Path(os.path.normpath(p)).parts for p in paths.values() if p}
    for s in sessions:
        own = parts.get(key(paths[s["id"]])) if paths[s["id"]] else None
        # Projects in folders of the same name also get the folders above it
        length = next((n for n in range(1, len(own)) if sum(p[-n:] == own[-n:] for p in parts.values()) == 1), len(own)) if own else 0
        s["project"] = "/".join(own[-length:]) if own else "Unknown folder"


class Scanner:
    def __init__(self):
        self.processes, self.transcripts = Processes(), Transcripts()
        self.load = defaultdict(lambda: deque(maxlen=240))  # processor use of every run in the last scans

    def scan(self):
        runs = self.processes.runs()
        for run in runs:
            add_stage(run)
            self.load[run["id"]].append(round(run["cpu"], 2))
            run["load"] = list(self.load[run["id"]])
            if run["waiting_loop"] or not run["title"]:
                run["title"] = self.transcripts.task_name(run["session"], run["task"]) or \
                    run["script"] or "Shell command"
        sessions = []
        for record in open_sessions():
            session = record["sessionId"]
            sessions.append({
                "id": session, "name": record.get("name") or session[:8], "cwd": record.get("cwd") or "",
                "status": record.get("status") or "unknown", "waiting_for": record.get("waitingFor") or "",
                "since": (record.get("statusUpdatedAt") or record.get("startedAt") or 0) / 1000,
                "where": record.get("entrypoint") or "", "open": True,
                "agents": self.transcripts.agents(session), "last": self.transcripts.read(session),
            })
        known = {s["id"] for s in sessions}
        for session in {r["session"] for r in runs} - known:
            last = self.transcripts.read(session)
            sessions.append({
                "id": session, "name": last.get("title") or session[:8], "status": "closed", "waiting_for": "",
                "cwd": next(r["cwd"] for r in runs if r["session"] == session), "since": 0, "where": "",
                "open": False, "agents": 0, "last": last})
        for s in sessions:
            s["tokens"] = self.transcripts.tokens(s["id"])
            s["runs"] = sorted((r for r in runs if r["session"] == s["id"]),
                               key=lambda r: (r["waiting_loop"], r["started"]))
        order = {"waiting": 0, "busy": 1}
        sessions.sort(key=lambda s: (order.get(s["status"], 2), not any(not r["waiting_loop"] for r in s["runs"]),
                                     -s["since"]))
        name_projects(sessions, open_folders())
        return sessions


# ---------------------------------------------------------------- text shown in the list


def duration(seconds):
    minutes = int(max(0, seconds) // 60)
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 48 * 60:
        return f"{minutes // 60} h {minutes % 60:02d}"
    return f"{minutes // 1440} days"


def one_line(text, length=200):
    return " ".join(plain(text).split())[:length]


def plain(text):
    """Without Markdown marks: emphasis, code quotes, headings and link targets."""
    text = re.sub(r"\[([^\]\n]+)\]\([^)\n]+\)", r"\1", text)
    return re.sub(r"\*\*|`|^#+ ", "", text, flags=re.M)


def session_row(s):
    state = {"busy": "Working", "waiting": "Needs you", "idle": "Idle", "closed": "Closed"}.get(s["status"], s["status"])
    last = s["last"]
    if s["status"] == "waiting":
        doing = s["waiting_for"] or last.get("reply", "")
    elif s["status"] == "busy":
        doing = last.get("tool") or last.get("reply", "")
        if last.get("plan"):
            doing = f"{last['plan']}  |  {doing}"
    else:
        doing = last.get("reply", "")
    if s["agents"]:
        doing = f"[{s['agents']} agent{'s' * (s['agents'] > 1)}] {doing}"
    return state, one_line(doing), duration(time.time() - s["since"]) if s["since"] else ""


def run_row(run):
    if run["leftover"]:
        state = "Leftover"
    elif run["waiting_loop"]:
        state = "Waiting"
    elif run["error"]:
        state = "Error in log"
    elif run["quiet"]:
        state = "Quiet"
    else:
        state = "Running"
    parts = []
    if run["progress"]:
        fraction, label = run["progress"]
        filled = round(fraction * 10)
        parts.append("■" * filled + "□" * (10 - filled) + " " + label)
    if run["step"]:
        parts.append("now: " + run["step"])
    if run["lines"]:
        parts.append(run["lines"][-1])
    elif not run["log"]:
        parts.append("no output file")
    return state, one_line("  |  ".join(parts)), duration(time.time() - run["started"])


def split_title(title):
    """('run.py', '--out seed_2 --cutoff 5'): options with paths cut to their last part."""
    script, _, options = title.partition(" ")
    words = [re.split(r"[\\/]", word.rstrip("\\/"))[-1] for word in options.split()]
    return script, " ".join(words)


def time_left(run):
    """An estimate from the time so far. None if the run does not say how much is done."""
    done = run["progress"][0] if run["progress"] else 0
    return duration((time.time() - run["started"]) * (1 - done) / done) if 0.02 <= done < 1 else ""


def card(session):
    """The session as plain texts and numbers for the panel in VS Code."""
    state, doing, age = session_row(session)
    last, runs = session["last"], []
    for run in session["runs"]:
        run_state, _, run_age = run_row(run)
        script, options = split_title(run["title"])
        runs.append({
            "id": str(run["id"]), "title": run["title"], "script": script, "options": options, "state": run_state,
            "age": run_age, "loop": run["waiting_loop"] and not run["leftover"], "progress": run["progress"],
            "left": time_left(run), "load": run.get("load", []),
            "step": " ".join(split_title(run["step"])) if run["step"] else "", "lines": run["lines"][-8:],
            "cpu": round(run["cpu"], 1), "memory": round(run["memory"] / 2**30, 1), "log": run["log"], "cwd": run["cwd"],
            "written": duration(time.time() - run["written"]) if run["written"] else "", "command": run["command"][:700]})
    texts = {"prompt": last.get("prompt"), "action": last.get("plan") or last.get("tool"), "reply": last.get("reply")}
    return {"id": session["id"], "name": session["name"], "cwd": session["cwd"], "project": session["project"], "state": state, "doing": doing,
            "age": age, "vscode": session["where"] == "claude-vscode", "runs": runs, "tokens": session.get("tokens"), "steps": last.get("steps"),
            **{key: plain(text or "").strip()[:700] for key, text in texts.items()}}


# ---------------------------------------------------------------- actions


def clean_environment():
    return {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ELECTRON_", "VSCODE_"))}


def open_path(path):
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def open_in_vscode(session):
    """Bring the VS Code window of the project to the front, then show the session in it."""
    folder = os.path.normcase(os.path.normpath(session["cwd"]))
    windows = {os.path.normcase(os.path.normpath(f)) for f in open_folders()}
    code = shutil.which("code")
    if not code or folder not in windows:
        raise RuntimeError(f"no VS Code window has {session['cwd']} open")
    # The link goes to the VS Code window in front. In a wrong window it would start the
    # same session a second time, so the right window must be in front first.
    subprocess.run([code, session["cwd"]], env=clean_environment(), timeout=20,
                   creationflags=0x08000000 if WINDOWS else 0)
    if WINDOWS:
        name = os.path.basename(session["cwd"].rstrip("\\/")).lower()
        for _ in range(25):
            title = ctypes.create_unicode_buffer(512)
            ctypes.windll.user32.GetWindowTextW(ctypes.windll.user32.GetForegroundWindow(), title, 512)
            if name in title.value.lower() and "visual studio code" in title.value.lower():
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("the VS Code window did not come to the front")
    else:
        time.sleep(1)
    open_path(f"vscode://anthropic.claude-code/open?session={session['id']}")


def print_list(sessions):
    for s in sessions:
        print(" | ".join((s["name"], *session_row(s))))
        for run in s["runs"]:
            print("    " + " | ".join((run["title"][:90], *run_row(run))))


def serve():
    """Write one line of JSON per scan, and carry out the commands that arrive as lines of JSON.

    The program ends when its input closes, so it cannot outlive the VS Code window that started it.
    """
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    scanner, wake, lock, sessions = Scanner(), threading.Event(), threading.Lock(), []

    def send(message):
        with lock:
            print(json.dumps(message), flush=True)

    def carry_out(command):
        if "stop" in command:
            run = next((r for s in sessions for r in s["runs"] if str(r["id"]) == command["stop"]), None)
            alive = stop_run(run) if run else []
            if alive:
                raise RuntimeError("could not stop process " + ", ".join(alive))
        elif "open" in command:
            open_in_vscode(next(s for s in sessions if s["id"] == command["open"]))

    def attempt(line):
        try:
            carry_out(json.loads(line))
        except Exception as error:  # the panel shows the reason
            send({"error": str(error) or type(error).__name__})
        wake.set()

    def listen():
        for line in sys.stdin:
            threading.Thread(target=attempt, args=(line,), daemon=True).start()
        os._exit(0)

    threading.Thread(target=listen, daemon=True).start()
    while True:
        try:
            sessions[:] = scanner.scan()
            send({"sessions": [card(s) for s in sessions]})
        except OSError as error:
            send({"error": str(error)})
        wake.wait(4)
        wake.clear()


if __name__ == "__main__":
    serve()
