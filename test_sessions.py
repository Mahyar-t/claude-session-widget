"""Run: uv run --no-project --with psutil python -m unittest -v"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import sessions as w

SESSION = "00000000-1111-2222-3333-444444444444"


class Progress(unittest.TestCase):
    def test_stated_progress(self):
        for line, expected in (("[3/10] seed 3", (0.3, "3 of 10")), ("sample 5 of 20 done", (0.25, "5 of 20")),
                               (" 40%|####      | 4/10", (0.4, "40%")), ("Progress: 75 %", (0.75, "75%"))):
            self.assertEqual(w.progress([line]), expected, line)

    def test_results_are_not_progress(self):
        for line in ("first 1.0362e-07, second 1.0562e-07 (+1.93%)", "last change 0.2%, value 1.8e-07",
                     "25/12 01:54 started", "results/seed_3/4/report.json", "8,1186,1.48274e-07,1.257e-02,16"):
            self.assertIsNone(w.progress([line]), line)

    def test_newest_line_wins(self):
        self.assertEqual(w.progress(["[1/4]", "[2/4]", "value 3e-8"]), (0.5, "2 of 4"))


class Transcript(unittest.TestCase):
    def test_last_action(self):
        def event(kind, content, **extra):
            return json.dumps({"type": kind, "message": {"content": content}, **extra})
        text = "\n".join((
            '"cut line"}', event("user", "Run the sweep"),
            event("assistant", [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": [
                {"content": "a", "status": "completed"}, {"content": "fit", "status": "in_progress"}]}}]),
            event("assistant", [{"type": "tool_use", "name": "Bash", "input": {"command": "x", "description": "Run it"}}]),
            event("user", "<task-notification>x</task-notification>"),
            event("assistant", [{"type": "text", "text": "subagent"}], isSidechain=True)))
        last = w.Transcripts.parse(text)
        self.assertEqual((last["prompt"], last["tool"], last["plan"], last["reply"]),
                         ("Run the sweep", "Bash: Run it", "Plan 1 of 2 done. fit", ""))


class Tokens(unittest.TestCase):
    def test_counts_only_what_was_added(self):
        def reply(key, read, written, **extra):
            usage = {"input_tokens": 1, "cache_creation_input_tokens": 9, "cache_read_input_tokens": read - 10, "output_tokens": written}
            return json.dumps({"type": "assistant", "message": {"id": key, "model": "claude-opus-5-6", "usage": usage}, **extra}) + "\n"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "x.jsonl")
            # The first reply takes two lines. The subagent and the half written last line do not count.
            path.write_text(reply("a", 100, 5) + reply("a", 100, 20) + reply("s", 900, 90, isSidechain=True) + reply("b", 300, 30)[:40])
            tokens = w.Tokens(path)
            first = tokens.update().values()
            self.assertEqual((first["read"], first["written"], first["replies"], first["context"]), (100, 20, 1, 120))
            with open(path, "a") as handle:
                handle.write(reply("b", 300, 30)[40:])
            second = tokens.update().values()
            self.assertEqual((second["read"], second["written"], second["history"], second["context"]), (400, 50, [20, 30], 330))
            with open(path, "a") as handle:
                handle.write(json.dumps({"subtype": "compact_boundary", "compactMetadata": {"postTokens": 40}}) + "\n")
            third = tokens.update().values()
            self.assertEqual((third["context"], third["summaries"], third["written"]), (40, 1, 50))

    def test_context_window(self):
        for model, used, window in (("claude-opus-5-6", 5, 1_000_000), ("claude-sonnet-4-5-20250929", 5, 200_000),
                                    ("claude-haiku-4-5", 5, 200_000), ("claude-opus-4-6", 5, 1_000_000), ("claude-opus-4-5", 300_000, 1_000_000)):
            self.assertEqual(w.context_window(model, used), window, model)


class Runs(unittest.TestCase):
    """Starts a detached two-step process tree and checks that it is found and stopped."""

    def test_detached_run_is_found_and_stopped(self):
        old, w.MIN_RUN_SECONDS = w.MIN_RUN_SECONDS, 0
        try:
            with tempfile.TemporaryDirectory() as folder:
                child = Path(folder, "child.py")
                child.write_text("import time\nprint('[2/5] step', flush=True)\ntime.sleep(60)\n")
                parent = Path(folder, "parent.py")
                parent.write_text("import subprocess, sys\nsubprocess.run([sys.executable, 'child.py'])\n")
                log = Path(folder, "run.log")
                environment = {**os.environ, "CLAUDE_CODE_SESSION_ID": SESSION}
                # The launcher exits at once, so the run has no living parent, as with nohup.
                launcher = "import subprocess, sys; subprocess.Popen([sys.executable, 'parent.py'], " \
                           "stdout=open('run.log', 'w'), stderr=subprocess.STDOUT)"
                subprocess.run([sys.executable, "-c", launcher], cwd=folder, env=environment, check=True)
                processes, runs = w.Processes(), []
                for _ in range(40):
                    runs = [r for r in processes.runs() if r["session"] == SESSION]
                    if runs and runs[0]["step"] and log.stat().st_size:
                        break
                    time.sleep(0.25)
                self.assertEqual(len(runs), 1)
                run = runs[0]
                w.add_stage(run)
                self.assertFalse(run["leftover"])
                self.assertEqual((run["title"], run["step"]), ("parent.py", "child.py"))
                self.assertTrue(os.path.samefile(run["log"], log))
                self.assertEqual(run["progress"], (0.4, "2 of 5"))
                self.assertEqual(w.stop_run(run), [])
                time.sleep(0.3)
                self.assertEqual([r for r in processes.runs() if r["session"] == SESSION], [])
        finally:
            w.MIN_RUN_SECONDS = old


class Projects(unittest.TestCase):
    def names(self, folders, *paths):
        sessions = [{"id": str(i), "cwd": path and os.path.join(tempfile.gettempdir(), path)} for i, path in enumerate(paths)]
        w.name_projects(sessions, [os.path.join(tempfile.gettempdir(), f) for f in folders])
        return [s["project"] for s in sessions]

    def test_folder_that_is_open_in_vscode(self):
        self.assertEqual(self.names(["shop", "blog"], "shop", "shop/tests/unit", "blog", "shop2", ""),
                         ["shop", "shop", "blog", "shop2", "Unknown folder"])
        self.assertEqual(self.names(["shop", "shop/admin"], "shop/admin/src"), ["admin"])

    def test_same_name_in_two_places(self):
        self.assertEqual(self.names([], "a/app", "b/app", "a/app", "blog"), ["a/app", "b/app", "a/app", "blog"])

    @unittest.skipUnless(w.WINDOWS, "paths differ in case only on Windows")
    def test_case_of_a_path(self):
        self.assertEqual(len(set(self.names([], "Shop", "shop"))), 1)


class Serve(unittest.TestCase):
    def test_sends_scans_and_ends_with_its_input(self):
        program = subprocess.Popen([sys.executable, w.__file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(program.stdout.close)
        self.assertIsInstance(json.loads(program.stdout.readline())["sessions"], list)
        program.stdin.write(b'{"open": "unknown"}\n')
        program.stdin.flush()
        self.assertTrue(any("error" in json.loads(program.stdout.readline()) for _ in range(3)))
        program.stdin.close()
        self.assertEqual(program.wait(10), 0)


if __name__ == "__main__":
    unittest.main()
