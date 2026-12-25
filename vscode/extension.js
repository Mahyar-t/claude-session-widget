// A panel in the secondary side bar with all Claude Code sessions. sessions.py finds them; uv runs it.
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');
const vscode = require('vscode');
const { findUv, getUv } = require('./uv');

const VIEW = 'claudeSessionWidget.view';
const UV_HELP = 'https://docs.astral.sh/uv/getting-started/installation/';

/** Runs sessions.py while the panel is visible and passes on every message. */
class Feed {
  constructor(storage, receive) { [this.storage, this.receive] = [storage, receive]; }

  async start() {
    this.wanted = true;
    let uv;
    try {
      uv = await getUv(this.storage, { started: () => this.receive({ setup: true }) });
    } catch (error) {
      if (this.wanted) this.receive({ problem: `uv, which the panel needs, could not be set up. ${error.message}`, help: true });
      return;
    }
    if (this.child || !this.wanted) return; // started or closed during the download
    const child = spawn(uv, ['run', '--quiet', '--script', path.join(__dirname, 'sessions.py')],
      { cwd: os.homedir(), windowsHide: true });
    this.child = child;
    let rest = '', errors = '';
    child.stdout.setEncoding('utf8').on('data', text => {
      const lines = (rest + text).split('\n');
      rest = lines.pop();
      if (this.child === child) lines.filter(Boolean).forEach(line => this.receive(JSON.parse(line)));
    });
    child.stderr.setEncoding('utf8').on('data', text => { errors = (errors + text).slice(-1500); });
    child.stdin.on('error', () => {}); // it ended by itself; 'close' reports that
    const ended = reason => {
      if (this.child !== child) return; // stopped on purpose
      this.child = undefined;
      this.receive({ problem: reason });
    };
    child.on('error', error => ended(error.message));
    child.on('close', () => ended(errors.trim().split('\n').pop() || 'The session scanner stopped.'));
  }

  send(command) { if (this.child) this.child.stdin.write(JSON.stringify(command) + '\n'); }

  stop() {
    this.wanted = false;
    const child = this.child;
    this.child = undefined;
    if (child) child.stdin.end(); // sessions.py ends with its input
  }
}

class Panel {
  constructor(folder, storage) {
    this.folder = folder;
    this.sessions = undefined;
    this.waiting = 0;
    this.feed = new Feed(storage, message => {
      if (message.sessions) this.sessions = message.sessions;
      if (this.view) this.view.webview.postMessage(message);
    });
  }

  resolveWebviewView(view) {
    this.view = view;
    const file = name => view.webview.asWebviewUri(vscode.Uri.file(path.join(this.folder, name)));
    const nonce = crypto.randomBytes(16).toString('hex');
    view.webview.options = { enableScripts: true, localResourceRoots: [vscode.Uri.file(this.folder)] };
    view.webview.onDidReceiveMessage(message => this.act(message));
    view.onDidChangeVisibility(() => view.visible ? this.feed.start() : this.feed.stop());
    view.onDidDispose(() => { this.view = undefined; this.feed.stop(); });
    view.webview.html = `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${view.webview.cspSource}; font-src ${view.webview.cspSource}; script-src 'nonce-${nonce}'">
      <link rel="stylesheet" href="${file('panel.css')}"></head>
      <body><main id="panel"></main><script nonce="${nonce}" src="${file('dots.js')}"></script>
      <script nonce="${nonce}" src="${file('panel.js')}"></script></body></html>`;
    this.showWaiting(this.waiting);
  }

  /** The number on the icon of the panel. */
  showWaiting(count) {
    this.waiting = count;
    if (this.view) this.view.badge = count ? { value: count, tooltip: `${count} waiting for you` } : undefined;
  }

  async act({ action, id }) {
    if (action === 'ready') {
      if (this.sessions) this.view.webview.postMessage({ sessions: this.sessions });
      this.feed.start();
      return;
    }
    if (action === 'retry') return this.feed.start();
    if (action === 'help') return vscode.env.openExternal(vscode.Uri.parse(UV_HELP));
    // The page sends only an id. Paths and commands come from the scanner.
    const sessions = this.sessions || [];
    const session = sessions.find(s => s.id === id);
    const run = sessions.flatMap(s => s.runs).find(r => r.id === id);
    try {
      if (action === 'open' && session) this.openSession(session);
      if (action === 'copy' && session) await vscode.env.clipboard.writeText(`claude --resume ${session.id}`);
      if (action === 'folder' && (session || run)) await vscode.env.openExternal(vscode.Uri.file((session || run).cwd));
      if (action === 'log' && run) await vscode.window.showTextDocument(vscode.Uri.file(run.log), { preview: true });
      if (action === 'stop' && run) this.feed.send({ stop: run.id });
    } catch (error) {
      vscode.window.showErrorMessage(`Claude sessions: ${error.message}`);
    }
  }

  openSession(session) {
    const same = folder => path.relative(folder.uri.fsPath, session.cwd) === '';
    if ((vscode.workspace.workspaceFolders || []).some(same)) {
      vscode.env.openExternal(vscode.Uri.parse(`${vscode.env.uriScheme}://anthropic.claude-code/open?session=${session.id}`));
    } else {
      this.feed.send({ open: session.id }); // brings the window of that project to the front first
    }
  }
}

/** How many sessions wait for the user. Reads only small files, so it can run while the panel is closed. */
async function countWaiting() {
  const folder = path.join(process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), '.claude'), 'sessions');
  const names = await fs.promises.readdir(folder).catch(() => []);
  const waits = await Promise.all(names.filter(name => name.endsWith('.json')).map(async name => {
    try {
      const record = JSON.parse(await fs.promises.readFile(path.join(folder, name), 'utf8'));
      if (record.status !== 'waiting') return false;
      try { process.kill(record.pid, 0); } catch (error) { return error.code === 'EPERM'; } // 0 only asks if it exists
      return true;
    } catch { return false; } // being rewritten
  }));
  return waits.filter(Boolean).length;
}

async function openWindow(storage) {
  try {
    const title = 'Claude sessions: downloading uv, once';
    const uv = findUv(storage, true) || await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title },
      () => getUv(storage, { windowless: true }));
    // Detached, so that the window stays open when this VS Code window closes.
    const child = spawn(uv, ['run', '--script', path.join(__dirname, 'session_widget.py')],
      { cwd: os.homedir(), detached: true, stdio: 'ignore' });
    child.on('error', error => vscode.window.showErrorMessage(`The floating window did not start: ${error.message}`));
    child.unref();
    vscode.window.setStatusBarMessage('Starting the floating window. The first start downloads about 80 MB.', 8000);
  } catch (error) {
    const choice = await vscode.window.showErrorMessage(`The floating window needs uv. ${error.message}`, 'How to install uv');
    if (choice) vscode.env.openExternal(vscode.Uri.parse(UV_HELP));
  }
}

exports.activate = context => {
  const storage = context.globalStorageUri.fsPath;
  const panel = new Panel(__dirname, storage);
  const button = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 50);
  button.command = VIEW + '.focus';
  button.tooltip = 'Show all Claude Code sessions and what they run';
  const update = async () => {
    const count = await countWaiting();
    button.text = count ? `$(bell-dot) ${count} waiting for you` : '$(list-tree) Claude sessions';
    if (count !== panel.waiting) panel.showWaiting(count);
  };
  button.text = '$(list-tree) Claude sessions';
  button.show();
  update();
  const timer = setInterval(update, 4000);
  context.subscriptions.push(button, { dispose: () => { clearInterval(timer); panel.feed.stop(); } },
    vscode.window.registerWebviewViewProvider(VIEW, panel),
    vscode.commands.registerCommand('claudeSessionWidget.open', () => openWindow(storage)));
};
