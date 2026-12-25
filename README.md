# Session & Run Manager for Claude Code

Lists every open Claude Code session on this computer, from all projects, and the calculations each one
is running: as a panel in the side bar of VS Code, or as a floating window.

![The panel in VS Code, with made-up sessions](panel.png)

![The floating window and its small strip, with made-up sessions](preview.png)

**Install in VS Code:** [Session & Run Manager for Claude Code](https://marketplace.visualstudio.com/items?itemName=MahyarTaherpour.session-widget-for-claude-code)

The extension brings its own copy of [uv](https://docs.astral.sh/uv/) if you don't have it.

**Floating window without VS Code:** double-click `Claude sessions.cmd`. It needs [uv](https://docs.astral.sh/uv/), which
fetches Python and the two packages by itself (about 80 MB at the first start). `uv run --script session_widget.py --list` prints the
same list as text.

## What it shows

The panel in VS Code has two tabs. **Active** has the sessions that need you, are working, or have a
program running. **Idle** has the others, one line each. The three cards at the top of **Active** count
these sessions; click a card to hide or show its sessions.

If the sessions belong to more than one project, they are listed below the name of their project. Click the name to
fold the project. The project is the folder open in VS Code that contains the session, or else the folder of the session.

| State of a session | Meaning |
| --- | --- |
| Needs you | Claude asked a question or waits for a permission |
| Working | Claude is busy |
| Running (panel only) | Claude has finished its turn, but a program of the session still runs |
| Idle | Claude has finished its turn |
| Closed | The session is closed, but something it started is still running |

| State of a run | Meaning |
| --- | --- |
| Running | A program is running. The stage is its newest line of output |
| Waiting loop | A shell that only waits for something else. The panel lists them in the details of the session, the window after a click on "Show" |
| Error in log | The last lines of output contain an error |
| Quiet | No output for 30 minutes and no processor use: it may be stuck |
| Leftover | A background command whose Claude process has ended. Nobody reads its result |

**Progress bar:** it appears when a program prints its progress in a clear form, such as
`[3/25]`, `sample 3 of 25`, `progress: 12%`, or a tqdm bar. Other numbers are not interpreted.
The panel also estimates the time left, from the time the run has taken so far. Without such output it shows the
processor use instead.

**Tokens (panel only):** the ring shows how full the context window of a session is. Beside it are the tokens
written, in total and in each of the last replies, the tokens read, the number of replies, and how often the
conversation was summarized. The counts come from the transcript, without subagents. Claude Code does
not record the size of the context window, so it is derived from the name of the model.

## What you can do

Click a session or a run to open its details. In the panel, long texts are folded; click one to read it. In the floating window, the arrows at the
top shrink it to a small strip with only names, states and progress. Click a session there to
open the large panel at it. The pin keeps the window above all others.

On Windows the window is frosted glass. It is solid when "Transparency effects" is off in the Windows
settings, and on macOS and Linux.

- **Open session:** brings its VS Code window to the front and shows the session.
- **Open log / Folder:** for this run or session.
- **Copy command:** `claude --resume <id>`, for a terminal.
- **Stop run:** stops all processes of the run, after a question. A script or waiting loop that
  started the run is often a separate entry, and can start the next step.

It cannot close a session or send it a message.

## How it works

Open sessions are read from `~/.claude/sessions`, and the last action from the transcripts. Runs are
found by the variable `CLAUDE_CODE_SESSION_ID`, which every process started by a session inherits,
so runs detached with `nohup` are included. The log is the file that the program's output
goes to. Nothing about your sessions is sent over the network, and Claude Code's files are only read.

These files are internal to Claude Code (checked with version 2.1.358), so an update can break the
widget. It was tested on Windows 10. The Linux and macOS code is untested, and macOS shows no logs.

## VS Code extension

`vscode/uv.js` holds the version and checksums of the uv release that is downloaded when uv is missing.

It needs VS Code 1.106 or newer. It adds a panel to the secondary side bar and a **Claude sessions** button
to the status bar. While the panel is visible, `extension.js` runs `sessions.py`, which sends one line of JSON
per scan; `panel.js` draws it, and `dots.js` draws the charts. The number of waiting sessions is read without Python, also while the panel is closed.

- Build: `python build_vsix.py`
- Install on one computer: `code --install-extension session-widget-for-claude-code-0.4.0.vsix`
- Publish: at <https://marketplace.visualstudio.com/manage>, choose **New extension > Visual Studio Code** and upload the `.vsix`.
  Raise `version` in `vscode/package.json` before every update.

Tests: `uv run --no-project --with psutil --with PySide6-Essentials python -m unittest -v`

`sessions.py` finds the sessions and runs, `session_widget.py` draws the floating window, and `make_preview.py`
redraws `preview.png`.

## License

MIT, see `LICENSE`. The fonts Doto and DM Mono in `vscode/fonts` have the SIL Open Font License. This is an unofficial tool, not made by Anthropic.
