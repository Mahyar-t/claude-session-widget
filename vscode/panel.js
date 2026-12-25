// Draws the sessions that the extension sends. All text goes in as text, never as HTML.
const vscode = acquireVsCodeApi();
const main = document.getElementById('panel');
const state = Object.assign({ open: '', tab: 'active', off: [], closed: [] }, vscode.getState());
const unfolded = new Set(); // long texts that are shown; folded again when a card is opened or closed
let sessions, problem, setup = false, notice = '', asking = '', copied = '', received = Date.now();

const short = n => n >= 9.995e5 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}K` : String(n);
const percent = share => share > 0 && share < 0.01 ? '<1%' : `${Math.round(100 * share)}%`;
const count = (number, word) => `${number} ${word}${number === 1 ? '' : 's'}`;

function el(tag, name, ...children) {
  const node = document.createElement(tag);
  if (name) node.className = name;
  node.append(...children.filter(child => child !== null && child !== undefined && child !== ''));
  return node;
}

function action(name, id, label, look) {
  const node = el('button', look || 'pill', label);
  node.dataset.act = name;
  node.dataset.id = id;
  return node;
}

function row(name, id, open, look, ...children) {
  const node = action(name, id, '', look);
  node.append(...children.filter(Boolean));
  node.setAttribute('aria-expanded', String(open));
  return node;
}

/** Small labels with their values below, in one line. */
const facts = pairs => el('dl', '', ...pairs.map(([label, value]) => el('div', '', el('dt', '', label), el('dd', '', value))));
const pair = (left, right) => el('span', 'pair', el('span', '', left), el('span', '', right));

/** A long text behind one line with its title. */
function fold(id, title, text, tag = 'p') {
  const key = `${id} ${title}`, open = unfolded.has(key);
  return el('div', 'fold', row('fold', key, open, 'title', el('span', '', title), el('span', 'sign', open ? '−' : '+')), open ? el(tag, '', text) : '');
}

function runView(run) {
  const open = state.open === run.id, trouble = ['Error in log', 'Quiet', 'Leftover'].includes(run.state);
  const [share, label] = run.progress || [];
  const known = share !== undefined, cores = `${run.cpu.toFixed(1)} cores`;
  const status = trouble ? el('b', 'alarm', run.state) : '';
  const view = el('div', 'run', row('toggle', run.id, open, 'head',
    el('span', 'line', el('span', 'script', run.loop ? run.title : run.script), status, el('span', known ? 'number' : 'age', known ? percent(share) : run.age)),
    known ? chart('meter', 'progress', `${percent(share)} done`, { share, hot: true })
      : run.loop ? '' : chart('columns', 'load', `Processor use, now ${cores}`, { values: run.load, slots: 48 }),
    known ? pair(label.endsWith('%') ? `running ${run.age}` : label, run.left ? `≈ ${run.left} left` : '')
      : run.loop ? '' : pair(cores, 'steps unknown')));
  if (!open) return view;
  const details = el('div', 'details');
  details.append(facts([['Running for', run.age], ['Memory', `${run.memory.toFixed(1)} GB`], ['Output', run.lines.length ? `${run.written} ago` : 'none']]));
  if (run.step) details.append(fold(run.id, 'Now running', run.step));
  if (run.lines.length) details.append(fold(run.id, 'Newest output', run.lines.join('\n'), 'pre'));
  details.append(fold(run.id, 'Command', run.command));
  if (!known && !run.loop) {
    details.append(el('p', 'soft', 'For a progress bar, the program must print how far it is, such as [3/25].'));
  }
  if (asking === run.id) {
    details.append(el('p', '', 'Stop this run? Its unsaved results are lost. A script or loop that started it can start the next step.'),
      el('div', 'actions', action('keep', run.id, 'Keep running'), action('stop', run.id, 'Stop run', 'pill hot')));
  } else {
    details.append(el('div', 'actions', run.log ? action('log', run.id, 'Open log') : '',
      action('folder', run.id, 'Folder'), action('ask', run.id, 'Stop run', 'pill last')));
  }
  view.append(details);
  return view;
}

function tokensView(tokens) {
  const share = tokens.context / tokens.window;
  return el('div', 'tokens',
    el('div', 'gauge', chart('ring', 'ring', `Context ${percent(share)} full`, { share }),
      el('span', 'middle', el('b', '', percent(share)), el('small', '', 'context'))),
    el('div', 'written', el('span', 'line', el('span', 'number', short(tokens.written)), el('small', '', 'written')),
      chart('columns', 'replies', 'Tokens written in each of the last replies', { values: tokens.history, slots: 36 })),
    facts([['Context', `${short(tokens.context)} of ${short(tokens.window)}`], ['Read', short(tokens.read)],
      ['Replies', String(tokens.replies)], ['Summarized', `${tokens.summaries}×`]]));
}

function detailsOf(session) {
  const details = el('div', 'details');
  for (const [title, text] of [['You asked', session.prompt], ['Last action', session.action], ['Last reply', session.reply], ['Project', session.cwd]]) {
    if (text) details.append(fold(session.id, title, text));
  }
  const loops = session.runs.filter(run => run.loop);
  if (loops.length) details.append(el('h3', '', count(loops.length, 'waiting loop')), ...loops.map(runView));
  details.append(el('div', 'actions', session.vscode ? action('open', session.id, 'Open session') : '',
    action('folder', session.id, 'Folder'), action('copy', session.id, copied === session.id ? 'Copied' : 'Copy command')));
  return details;
}

const isOpen = session => state.open === session.id || session.runs.some(run => run.loop && run.id === state.open);

function sessionView(session) {
  const needs = session.state === 'Needs you', working = session.state === 'Working', open = isOpen(session);
  // Claude has finished its reply, but a program of the session still runs
  const label = needs || working ? `${session.state} ${session.age}`.trim() : 'Running';
  const light = needs ? 'light hot' : working ? 'light on' : 'light';
  const card = el('section', needs ? 'card needs' : 'card', row('toggle', session.id, open, 'head',
    el('span', 'line', el('span', light), el('span', 'name', session.name), el('span', 'state', label)),
    needs && session.doing ? el('span', 'question', session.doing) : ''));
  if (session.steps) {
    const [done, all] = session.steps;
    card.append(el('div', 'run', el('span', 'line', el('span', 'script', 'Task list'), el('span', 'number', `${done}/${all}`)),
      chart('meter', 'progress', `${done} of ${all} done`, { share: done / all, hot: true })));
  }
  if (session.tokens && session.tokens.replies) card.append(tokensView(session.tokens));
  card.append(...session.runs.filter(run => !run.loop).map(runView));
  if (open) card.append(detailsOf(session));
  return card;
}

/** A quiet session needs one line: its name and how full its context is. */
function idleView(session) {
  const tokens = session.tokens, share = tokens ? tokens.context / tokens.window : 0, open = isOpen(session);
  const item = el('div', 'idle', row('toggle', session.id, open, 'head', el('span', 'line', el('span', 'name', session.name),
    el('small', '', tokens ? percent(share) : '')), chart('meter', 'thin', `Context ${percent(share)} full`, { share })));
  if (open) {
    if (tokens && tokens.replies) item.append(tokensView(tokens));
    item.append(detailsOf(session));
  }
  return item;
}

function message(title, text, ...buttons) {
  return [el('section', 'card', el('h1', '', title), el('p', 'soft', text), buttons.length ? el('div', 'actions', ...buttons) : '')];
}

function tabsView(active, idle, needs) {
  const tab = (name, label, number, look) => {
    const node = action('tab', name, '', state.tab === name ? 'tab chosen' : 'tab');
    node.append(el('span', '', label), el('b', look, String(number)));
    node.setAttribute('role', 'tab');
    node.setAttribute('aria-selected', String(state.tab === name));
    return node;
  };
  const bar = el('nav', 'tabs', tab('active', 'Active', active, needs ? 'hot' : ''), tab('idle', 'Idle', idle, ''));
  bar.setAttribute('role', 'tablist');
  return bar;
}

/** A card with the number of sessions in a group. A click shows or hides the group. */
function groupView(name, number, label, hint) {
  const on = !state.off.includes(name), node = action('group', name, '', on ? 'card group' : 'card group off');
  node.append(el('b', name === 'needs' && number ? 'hot' : '', String(number)), el('small', '', label));
  node.title = `${hint}. Click to ${on ? 'hide' : 'show'} them.`;
  node.setAttribute('role', 'switch');
  node.setAttribute('aria-checked', String(on));
  node.setAttribute('aria-label', `${number} ${label}`);
  return node;
}

/** The sessions, below the names of their projects if there is more than one. */
function projectsView(list, viewOf) {
  if (new Set(sessions.map(session => session.project)).size < 2) return viewOf(list);
  const projects = new Map();
  for (const session of list) projects.set(session.project, [...projects.get(session.project) || [], session]);
  const needs = name => projects.get(name).some(session => session.state === 'Needs you');
  return [...projects.keys()].sort((a, b) => needs(b) - needs(a) || a.localeCompare(b)).flatMap(name => {
    const own = projects.get(name), open = !state.closed.includes(name);
    const heading = row('project', name, open, 'project', el('span', 'name', name), el('b', needs(name) ? 'hot' : '', String(own.length)),
      el('span', 'sign', open ? '−' : '+'));
    heading.title = `${count(own.length, 'session')} of this project. Click to ${open ? 'hide' : 'show'} ${own.length === 1 ? 'it' : 'them'}.`;
    return [heading, ...open ? viewOf(own) : []];
  });
}

function build() {
  if (problem) {
    return message('Not connected', problem.problem, action('retry', '', 'Try again', 'pill hot'), problem.help ? action('help', '', 'How to install uv') : '');
  }
  if (!sessions) {
    return message(setup ? 'Setting up' : 'Starting',
      setup ? 'Downloading uv, which runs the panel. This happens only once (about 20 MB).' : 'The first start can take a minute.');
  }
  const groups = { needs: [], working: [], running: [], idle: [] };
  for (const session of sessions) {
    groups[session.state === 'Needs you' ? 'needs' : session.state === 'Working' ? 'working'
      : session.runs.some(run => !run.loop) ? 'running' : 'idle'].push(session);
  }
  const { needs, working, running, idle } = groups, active = [...needs, ...working, ...running];
  const trouble = notice || (Date.now() - received > 60000 ? 'No update for over a minute' : '');
  const parts = [tabsView(active.length, idle.length, needs.length)];
  if (trouble) parts.push(el('section', 'card', el('p', 'alarm', trouble)));
  if (state.tab === 'idle') {
    parts.push(...(idle.length ? projectsView(idle, list => [el('section', 'card', el('span', 'pair', el('span', '', 'Session'), el('span', '', 'Context used')),
      ...list.map(idleView))]) : [el('section', 'card', el('p', 'soft', 'No idle sessions.'))]));
    return parts;
  }
  parts.push(el('div', 'groups', groupView('needs', needs.length, needs.length === 1 ? 'needs you' : 'need you', 'Sessions that wait for your answer'),
    groupView('working', working.length, 'working', 'Sessions in which Claude works now'),
    groupView('running', running.length, 'running', 'Claude has finished, but a program of the session still runs')));
  const shown = Object.keys(groups).filter(name => name !== 'idle' && !state.off.includes(name)).flatMap(name => groups[name]);
  parts.push(...projectsView(shown, list => list.map(sessionView)));
  const hidden = active.length - shown.length;
  if (!shown.length) parts.push(el('section', 'card', el('p', 'soft', hidden ? `${count(hidden, 'session')} hidden. Click a card above to see ${hidden === 1 ? 'it' : 'them'}.` : 'No active sessions.')));
  return parts;
}

function render() {
  const parts = build(), focus = document.activeElement && { ...document.activeElement.dataset };
  parts.forEach((part, index) => { // unchanged parts stay, with their selected text
    const old = main.children[index];
    part.drawn = part.outerHTML; // drawing changes a canvas, so the page itself cannot be compared later
    if (!old) main.append(part);
    else if (old.drawn !== part.drawn) old.replaceWith(part);
  });
  while (main.children.length > parts.length) main.lastChild.remove();
  drawAll();
  if (focus && focus.act && document.activeElement === document.body) {
    const next = { ask: 'keep', keep: 'ask' }[focus.act] || focus.act;
    const again = [...main.querySelectorAll('button')].find(b => b.dataset.id === focus.id && b.dataset.act === next);
    if (again) again.focus();
  }
}

main.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button) return;
  const { act, id } = button.dataset;
  if (act === 'toggle') {
    [state.open, asking] = [state.open === id ? '' : id, ''];
    unfolded.clear();
  } else if (act === 'fold') unfolded.delete(id) || unfolded.add(id);
  else if (act === 'tab') state.tab = id;
  else if (act === 'group') state.off = state.off.includes(id) ? state.off.filter(name => name !== id) : [...state.off, id];
  else if (act === 'project') state.closed = state.closed.includes(id) ? state.closed.filter(name => name !== id) : [...state.closed, id];
  else if (act === 'ask') asking = id;
  else if (act === 'keep') asking = '';
  else vscode.postMessage({ action: act, id });
  if (act === 'stop') asking = '';
  if (act === 'retry') problem = undefined;
  if (act === 'copy') {
    copied = id;
    setTimeout(() => { copied = ''; render(); }, 1500);
  }
  vscode.setState(state);
  render();
});

window.addEventListener('message', ({ data }) => {
  if (data.sessions) [sessions, problem, received] = [data.sessions, undefined, Date.now()];
  if (data.problem) problem = data;
  if (data.setup) setup = true;
  if (data.error) {
    notice = data.error;
    setTimeout(() => { notice = ''; render(); }, 10000);
  }
  render();
});

new ResizeObserver(drawAll).observe(main);
setInterval(render, 30000); // shows when updates stay away
render();
vscode.postMessage({ action: 'ready' });
