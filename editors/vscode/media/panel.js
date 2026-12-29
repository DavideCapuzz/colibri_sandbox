'use strict';
const vscode = acquireVsCodeApi();
const $ = (id) => document.getElementById(id);
const log = $('log');
let answer = null;   // the bubble the model is writing into
let activity = null; // the folded list of steps that new steps are added to
let started = 0;     // when the running request was sent
let clock = null;

// Follow new text, unless the reader has scrolled up to look at something.
let follow = true;
log.addEventListener('scroll', () => { follow = log.scrollHeight - log.scrollTop - log.clientHeight < 40; });
function toEnd() {
  if (follow) log.scrollTop = log.scrollHeight;
}

// The chat as shown, saved with the view's state so that a window reload keeps it.
let entries = [];
let answerEntry = null;
function remember(entry) {
  entries.push(entry);
  if (entries.length > 200) entries.splice(0, entries.length - 200);
  save();
  return entry;
}
function save() {
  vscode.setState({ entries });
}

function add(className, text) {
  const node = document.createElement('div');
  node.className = className;
  node.textContent = text;
  log.appendChild(node);
  activity = null;
  toEnd();
  return node;
}

// Steps the assistant reports ("· read 12 files") fold into one line that shows the
// latest; click it to see them all. What it did without asking stays in view.
function isStep(text) {
  return text.startsWith('\u00b7 ') && !text.startsWith('\u00b7 auto:');
}
function showNote(text) {
  if (!isStep(text)) return add('note', text);
  if (!activity) {
    const box = add('activity', '');
    const details = box.appendChild(document.createElement('details'));
    const summary = details.appendChild(document.createElement('summary'));
    activity = {
      latest: summary.appendChild(document.createElement('span')),
      count: summary.appendChild(document.createElement('small')),
      list: details.appendChild(document.createElement('div')),
    };
  }
  const step = text.slice(2);
  activity.list.appendChild(document.createElement('div')).textContent = step;
  activity.latest.textContent = step;
  const steps = activity.list.childElementCount;
  activity.count.textContent = steps > 1 ? `${steps} steps` : '';
  toEnd();
  return null;
}

// What you typed: your lines as they are, with ``` blocks, `code` and **bold** shown.
function renderTyped(node, text) {
  node.textContent = '';
  text.split(/^[ \t]*```[^\n]*$/m).forEach((chunk, index) => {
    const body = chunk.replace(/^\n|\n$/g, '');
    if (index % 2) {
      node.appendChild(document.createElement('pre')).textContent = body;
    } else if (body) {
      inline(node.appendChild(document.createElement('div')), body);
    }
  });
}

// Several pasted lines that look like code or a log get a ``` block around them, which
// keeps their shape here and tells the model where they start and end.
function looksLikeCode(text) {
  const lines = text.split('\n').filter((line) => line.trim());
  if (lines.length < 2 || text.includes('```')) return false;
  const marked = lines.filter((line) => /^(\s{2,}|\t)|[{};]\s*$|^\s*(\$|>>>|#include|import |from \S+ import|def |class |function |const |let |Traceback|File ")|^\S+@\S+:.*\$ /.test(line));
  return marked.length * 2 >= lines.length;
}

// The box grows with what is typed, up to the height in panel.css.
function grow() {
  const input = $('input');
  input.style.height = 'auto';
  input.style.height = `${input.scrollHeight + 2}px`;
}

function working(text) {
  $('liveText').textContent = text;
}

function tick() {
  const seconds = Math.floor((Date.now() - started) / 1000);
  $('elapsed').textContent = seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

function busy(on) {
  $('send').disabled = on;
  $('send').hidden = on;
  $('stop').hidden = !on;
  $('live').hidden = !on;
  clearInterval(clock);
  if (on) {
    started = Date.now();
    working('Working\u2026');
    tick();
    clock = setInterval(tick, 1000);
  }
}

function confirmCard(m, entry) {
  const card = add('card', '');
  const title = document.createElement('strong');
  title.textContent = m.title;
  card.appendChild(title);
  if (m.warning) {
    const warning = document.createElement('div');
    warning.className = 'warning';
    warning.textContent = 'Warning: ' + m.warning;
    card.appendChild(warning);
  }
  const detail = document.createElement('pre');
  for (const line of m.detail.split('\n')) {
    const row = document.createElement('span');
    if (m.kind === 'edit' && line.startsWith('+') && !line.startsWith('+++')) row.className = 'added';
    if (m.kind === 'edit' && line.startsWith('-') && !line.startsWith('---')) row.className = 'removed';
    row.textContent = line + '\n';
    detail.appendChild(row);
  }
  card.appendChild(detail);
  const buttons = document.createElement('div');
  buttons.className = 'buttons';
  const button = (label, click) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.addEventListener('click', click);
    buttons.appendChild(b);
    return b;
  };
  const reply = (ok) => () => {
    vscode.postMessage({ type: 'confirm', id: m.id, ok });
    working('Working\u2026');
    buttons.textContent = entry.result = ok ? ({ edit: 'Applied', web: 'Allowed', mcp: 'Allowed', create: 'Created' }[m.kind] || 'Running') : 'Rejected';
    save();
  };
  button({ edit: 'Apply', web: 'Allow', mcp: 'Allow', create: 'Create' }[m.kind] || 'Run', reply(true));
  button('Reject', reply(false));
  if (m.kind === 'edit') button('Open diff', () => vscode.postMessage({ type: 'diff', id: m.id }));
  if (entry.result) buttons.textContent = entry.result;
  card.appendChild(buttons);
  toEnd();
}

// The little Markdown a model writes: code blocks, headings, bold and `code`. Built from
// text nodes, never innerHTML, so an answer cannot put markup into the page.
function inline(parent, text) {
  // bold may hold `code`, and code may hold ** (as in f(**options))
  for (const part of text.split(/(`[^`\n]+`|\*\*(?:`[^`\n]*`|[^*\n`]|\*(?!\*))+\*\*)/)) {
    const code = part.length > 2 && part.startsWith('`') && part.endsWith('`');
    const bold = part.length > 4 && part.startsWith('**') && part.endsWith('**');
    if (!code && !bold) { parent.appendChild(document.createTextNode(part)); continue; }
    const node = document.createElement(code ? 'code' : 'strong');
    if (code) node.textContent = part.slice(1, -1);
    else inline(node, part.slice(2, -2));
    parent.appendChild(node);
  }
}
function render(node, text) {
  node.textContent = '';
  text.split(/^[ \t]*```[^\n]*$/m).forEach((chunk, index) => {
    if (index % 2) {
      const code = chunk.replace(/^\n|\n$/g, '');
      const block = node.appendChild(document.createElement('div'));
      block.className = 'code';
      const copy = block.appendChild(document.createElement('button'));
      copy.type = 'button';
      copy.textContent = 'Copy';
      copy.addEventListener('click', () => navigator.clipboard.writeText(code).then(() => { copy.textContent = 'Copied'; }));
      block.appendChild(document.createElement('pre')).textContent = code;
      return;
    }
    let table = null;
    for (const line of chunk.replace(/^\n+|\n+$/g, '').split('\n')) {
      if (/^\s*\|.*\|\s*$/.test(line)) {
        if (/^[\s|:-]+$/.test(line)) continue;          // the ruler under the header
        const tag = table ? 'td' : 'th';
        if (!table) node.appendChild(table = document.createElement('table'));
        const row = table.insertRow();
        for (const text of line.trim().slice(1, -1).split('|')) {
          const cell = row.appendChild(document.createElement(tag));
          inline(cell, text.trim());
        }
        continue;
      }
      table = null;
      const row = document.createElement('div');
      const heading = /^#{1,6}\s+(.*)/.exec(line);
      const item = /^(\s*)[-*+]\s+(.*)/.exec(line);
      if (/^\s*---+\s*$/.test(line)) row.appendChild(document.createElement('hr'));
      else if (item) {
        row.className = 'item';
        row.style.marginLeft = `${Math.min(item[1].length, 12) / 2}em`;
        inline(row, item[2]);
      } else inline(row, heading ? heading[1] : line || '\u00a0');
      if (heading) row.className = 'heading';
      node.appendChild(row);
    }
  });
}

window.addEventListener('message', ({ data: m }) => {
  if (m.type === 'ready') {
    const folder = m.root.split(/[\\/]/).filter(Boolean).pop() || m.root;
    $('status').textContent = `${folder} · ${m.files} files · context ${m.ctx}`
      + (m.ctx < 8192 ? ' (start the server with --ctx 8192)' : '');
    $('status').title = `${m.model}\n${m.root}`;
  } else if (m.type === 'delta') {
    if (!answer) {
      answer = add('answer', '');
      answer.source = '';
      answerEntry = remember({ kind: 'answer', text: '' });
    }
    answer.source += m.text;
    answerEntry.text = answer.source;
    save();
    render(answer, answer.source);
    working('Writing the answer\u2026');
    toEnd();
  } else if (m.type === 'note' && m.text.startsWith('(working')) {
    // the "still busy" message is not a step: it only changes the live line
    working(m.text.replace(/^\(working,[^:]*:\s*|\)$/g, '').replace(/^./, (c) => c.toUpperCase()) + '\u2026');
  } else if (m.type === 'note') {
    answer = null;
    const note = showNote(m.text);
    if (m.transient && note) note.classList.add('transient');
    if (!m.transient) remember({ kind: 'note', text: m.text });
    if (isStep(m.text)) working(m.text.slice(2));
  } else if (m.type === 'confirm') {
    answer = null;
    const detail = m.detail.length > 6000 ? m.detail.slice(0, 6000) + '\n[cut]' : m.detail;
    confirmCard(m, remember({ kind: 'confirm', card: { title: m.title, warning: m.warning, detail, kind: m.kind, id: m.id } }));
    working('Waiting for your answer above');
  } else if (m.type === 'error') {
    answer = null;
    add('error', m.message);
    remember({ kind: 'error', text: m.message });
  } else if (m.type === 'server') {
    showServer(m.state);
  } else if (m.type === 'done') {
    answer = null;
    busy(false);
    for (const b of log.querySelectorAll('.buttons')) if (b.querySelector('button')) b.textContent = 'Cancelled';
    for (const e of entries) if (e.kind === 'confirm' && !e.result) e.result = 'Cancelled';
    save();
  } else if (m.type === 'clear') {
    answer = null;
    log.textContent = '';
    activity = null;
    follow = true;
    entries = [];
    save();
    busy(false);
  } else if (m.type === 'openFile') {
    $('fileName').textContent = m.name ? `Include ${m.name}` : 'Include open file';
    $('withFile').disabled = !m.name;
    if (!m.name) $('withFile').checked = false;
  } else if (m.type === 'settings') {
    $('keepAwake').checked = m.keepAwake;
    $('mode').value = m.mode;
  } else if (m.type === 'prefill') {
    $('withFile').checked = !$('withFile').disabled;
    $('input').value = m.text;
    grow();
    $('input').focus();
  }
});

$('form').addEventListener('submit', (e) => {
  e.preventDefault();
  const text = $('input').value.trim();
  if (!text || $('send').disabled) return;
  renderTyped(add('user', ''), text);
  remember({ kind: 'user', text });
  follow = true;
  toEnd();
  $('input').value = '';
  grow();
  busy(true);
  vscode.postMessage({ type: 'ask', text, withFile: $('withFile').checked, web: $('web').checked, auto: $('auto').checked, continuous: $('continuous').checked, mode: $('mode').value });
});
$('input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $('form').requestSubmit();
  }
});
$('input').addEventListener('input', grow);
$('input').addEventListener('paste', (e) => {
  const pasted = e.clipboardData.getData('text/plain').replace(/\r\n?/g, '\n');
  if (!looksLikeCode(pasted)) return;
  e.preventDefault();
  const input = $('input');
  const before = input.value.slice(0, input.selectionStart);
  if ((before.match(/^[ \t]*```/gm) || []).length % 2) {      // already inside a block
    input.setRangeText(pasted, input.selectionStart, input.selectionEnd, 'end');
  } else {
    const block = `${before && !before.endsWith('\n') ? '\n' : ''}\`\`\`\n${pasted.replace(/\n+$/, '')}\n\`\`\`\n`;
    input.setRangeText(block, input.selectionStart, input.selectionEnd, 'end');
  }
  grow();
});
$('mode').addEventListener('change', () => vscode.postMessage({ type: 'mode', mode: $('mode').value }));
$('keepAwake').addEventListener('change', () => vscode.postMessage({ type: 'keepAwake', on: $('keepAwake').checked }));
$('stop').addEventListener('click', () => vscode.postMessage({ type: 'stop' }));
const SERVER = {
  stopped: ['Server stopped', 'Start server'],
  starting: ['Loading the model…', 'Stop server'],
  running: ['Server running', 'Stop server'],
  stopping: ['Stopping the server…', ''],
  external: ['Server running (outside VS Code)', ''],
};
let serverState = 'stopped';
function showServer(state) {
  serverState = state;
  if (state !== 'stopped') for (const note of log.querySelectorAll('.transient')) note.remove();
  const [label, button] = SERVER[state];
  $('serverState').textContent = label;
  $('server').className = state;
  $('serverButton').textContent = button;
  $('serverButton').hidden = !button;
  $('serverLog').hidden = state === 'external';
  if (state === 'stopped' || state === 'stopping') $('status').textContent = '';
}
$('serverButton').addEventListener('click', () => vscode.postMessage({ type: serverState === 'stopped' ? 'startServer' : 'stopServer' }));
$('serverLog').addEventListener('click', () => vscode.postMessage({ type: 'serverLog' }));

// put the saved chat back
for (const entry of (vscode.getState() || {}).entries || []) {
  entries.push(entry);
  if (entry.kind === 'user') renderTyped(add('user', ''), entry.text);
  else if (entry.kind === 'answer') render(add('answer', ''), entry.text);
  else if (entry.kind === 'confirm') {
    if (!entry.result) entry.result = 'Cancelled';
    confirmCard(entry.card, entry);
  } else if (entry.kind === 'note') showNote(entry.text);
  else add(entry.kind, entry.text);
}
log.scrollTop = log.scrollHeight;
vscode.postMessage({ type: 'open' });
