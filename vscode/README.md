# Session & Run Manager for Claude Code

A panel in the secondary side bar, beside your chat panels, that lists every open Claude Code session on your computer, from all
projects, and the programs each one is running. It also finds programs that were detached with
`nohup` and are no longer attached to their session.

![The panel in the side bar, with made-up sessions](https://raw.githubusercontent.com/Mahyar-t/claude-session-widget/main/panel.png)

**Open it:** click **Claude sessions** at the right of the status bar, or its icon in the secondary side
bar. When a session waits for you, the status bar and the icon show it.

**You need:** Claude Code. The panel also uses [uv](https://docs.astral.sh/uv/) to run Python. If you don't
have uv, the first start downloads it from its official GitHub release (about 20 MB), checks the file, and
keeps it in the extension's own folder. uv then fetches Python, if needed, and one package.

## What you see

- **Active and Idle tabs:** Active has the sessions that need you, are working, or have a program running.
  Click one of the three cards at the top to hide or show its sessions.
- **Projects:** with more than one project, the sessions are listed below the name of their project. Click a name
  to fold it.
- **Tokens:** how full the context window of each session is, and how many tokens it has read and written.
- **Runs:** a progress bar with the estimated time left, when a program prints its progress, such as `[3/25]`,
  `sample 3 of 25` or a tqdm bar. Other runs show their processor use. Runs with an error in their log, or
  without output for 30 minutes, are marked.
- **Floating window:** the button at the top of the panel opens the same list in a window that stays above
  all others. Its first start downloads about 80 MB.

Click a session or a run for its details, such as your last request or the newest output. From there you can open the session in VS Code, open its log
or folder, copy the command that resumes it in a terminal, or stop a run.

## Good to know

- Nothing about your sessions is sent over the network, and Claude Code's files are only read.
- It reads files that are internal to Claude Code (checked with version 2.1.358), so an update of
  Claude Code can break it.
- It was tested on Windows 10. The Linux and macOS code is untested, and macOS shows no logs.
- It cannot close a session or send it a message.

Problems and ideas: [GitHub issues](https://github.com/Mahyar-t/claude-session-widget/issues).

This is an unofficial tool, not made by or affiliated with Anthropic. MIT license; the fonts Doto and DM Mono
have the SIL Open Font License.
