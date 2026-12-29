// Colibri Chat: a chat view over `coli chat --json`. The assistant (tools, project map,
// confirmations) is the same one the terminal runs; this file only shows it in VS Code.
'use strict';
const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const path = require('path');
const { KeepAwake } = require('./keepawake');
const { ColiServer, answers } = require('./server');

class Chat {
  constructor(context) {
    this.context = context;
    this.view = null;
    this.child = null;
    this.busy = false;
    this.edits = new Map();   // confirm id -> {path, before, after}
    this.external = false;    // a server we did not start
    this.output = vscode.window.createOutputChannel('Colibri server');
    this.server = new ColiServer((text) => this.output.append(text), (state, detail) => {
      this.showServer();
      if (state === 'stopped' && detail) this.post({ type: 'error', message: detail });
    });
    this.awake = new KeepAwake(() => this.post({ type: 'note', text: 'Could not keep the computer awake: no sleep inhibitor works here.' }));
  }

  resolveWebviewView(view) {
    this.view = view;
    view.webview.options = { enableScripts: true, localResourceRoots: [vscode.Uri.joinPath(this.context.extensionUri, 'media')] };
    view.webview.html = this.html(view.webview);
    view.webview.onDidReceiveMessage((m) => this.fromPanel(m));
    view.onDidDispose(() => { this.view = null; this.stopProcess(); });
  }

  post(message) {
    if (this.view) this.view.webview.postMessage(message);
  }

  fromPanel(message) {
    if (message.type === 'open') this.open();
    else if (message.type === 'startServer') this.startServer();
    else if (message.type === 'stopServer') this.stopServer();
    else if (message.type === 'serverLog') this.output.show(true);
    else if (message.type === 'keepAwake') this.setKeepAwake(message.on === true);
    else if (message.type === 'ask') this.ask(message.text, message.withFile, message.web === true, message.auto === true, message.continuous === true, message.mode);
    else if (message.type === 'mode') vscode.workspace.getConfiguration('colibri').update('mode', message.mode, vscode.ConfigurationTarget.Global);
    else if (message.type === 'stop') this.send({ type: 'stop' });
    else if (message.type === 'confirm') this.send({ type: 'confirm', id: message.id, ok: message.ok === true });
    else if (message.type === 'diff') this.showDiff(message.id);
  }

  async open() {
    this.showOpenFile();
    this.showSettings();
    const config = vscode.workspace.getConfiguration('colibri');
    this.external = this.server.state === 'stopped' && await answers(config.get('url'));
    this.showServer();
    if (this.external || this.server.state === 'running') this.start();
    else if (this.server.state === 'stopped') {
      if (config.get('autoStartServer') === true) this.startServer();
      else this.post({ type: 'note', transient: true, text: 'No server is running. Press Start server.' });
    }
  }

  showServer() {
    const state = this.server.state === 'stopped' && this.external ? 'external' : this.server.state;
    this.post({ type: 'server', state });
  }

  async modelPath() {
    const config = vscode.workspace.getConfiguration('colibri');
    let model = config.get('modelPath');
    if (model && fs.existsSync(model)) return model;
    const picked = await vscode.window.showOpenDialog({ canSelectMany: false, canSelectFiles: false, canSelectFolders: true, openLabel: 'Use this model', title: 'Select the model folder' });
    if (!picked) return null;
    model = picked[0].fsPath;
    await config.update('modelPath', model, vscode.ConfigurationTarget.Global);
    return model;
  }

  async startServer() {
    if (this.startingServer || this.server.state !== 'stopped') return;
    if (!vscode.workspace.isTrusted) return this.post({ type: 'error', message: 'Trust this folder first.' });
    this.startingServer = true;
    try {
      const coli = await this.coliPath();
      const model = coli && await this.modelPath();
      if (!coli || !model) return;
      const config = vscode.workspace.getConfiguration('colibri');
      this.external = false;
      const ready = await this.server.start({ python: this.python(), coli, model, ctx: config.get('ctx') || 8192, gpu: config.get('gpu') || 'auto', url: config.get('url') });
      if (ready) { this.stopProcess(); await this.start(); }
    } catch (e) {
      this.external = await answers(vscode.workspace.getConfiguration('colibri').get('url'));
      this.showServer();
      this.post({ type: 'error', message: e.message });
    } finally {
      this.startingServer = false;
    }
  }

  stopServer() {
    if (this.server.state === 'stopped') {
      return this.post({ type: 'note', transient: true, text: 'This server was not started here: stop it where you started it.' });
    }
    this.stopProcess();
    this.post({ type: 'done' });
    this.server.stop();
  }

  python() {
    return vscode.workspace.getConfiguration('colibri').get('python') || (process.platform === 'win32' ? 'python' : 'python3');
  }

  // Where the assistant keeps the conversation, so it outlives a window reload.
  sessionFile() {
    const storage = this.context.storageUri || this.context.globalStorageUri;
    return storage ? path.join(storage.fsPath, 'conversation.json') : '';
  }

  keepAwakeWanted() {
    return vscode.workspace.getConfiguration('colibri').get('keepAwake') === true;
  }

  showSettings() {
    this.post({ type: 'settings', keepAwake: this.keepAwakeWanted(), mode: vscode.workspace.getConfiguration('colibri').get('mode') || 'all' });
  }

  async setKeepAwake(on) {
    await vscode.workspace.getConfiguration('colibri').update('keepAwake', on, vscode.ConfigurationTarget.Global);
    this.applyKeepAwake();
  }

  applyKeepAwake() {
    if (this.busy && this.keepAwakeWanted()) this.awake.hold();
    else this.awake.release();
  }

  async coliPath() {
    const config = vscode.workspace.getConfiguration('colibri');
    let coli = config.get('coliPath');
    if (coli && fs.existsSync(coli)) return coli;
    const picked = await vscode.window.showOpenDialog({ canSelectMany: false, openLabel: 'Use this file', title: 'Select the c/coli file in your Colibri folder' });
    if (!picked) return null;
    coli = picked[0].fsPath;
    await config.update('coliPath', coli, vscode.ConfigurationTarget.Global);
    return coli;
  }

  async start() {
    if (this.child || this.starting) return;
    const folder = vscode.workspace.workspaceFolders && vscode.workspace.workspaceFolders[0];
    if (!folder) return this.post({ type: 'error', message: 'Open a folder first (File > Open Folder).' });
    if (!vscode.workspace.isTrusted) return this.post({ type: 'error', message: 'Trust this folder first.' });
    this.starting = true;
    try {
      const coli = await this.coliPath();
      if (!coli) return this.post({ type: 'error', message: 'Select the c/coli file, then use "Colibri: Reconnect".' });
      const config = vscode.workspace.getConfiguration('colibri');
      const python = this.python();
      const args = [coli, 'chat', '--json', '--dir', folder.uri.fsPath, '--url', config.get('url')];
      if (config.get('maxTokens')) args.push('--max-tokens', String(config.get('maxTokens')));
      if (config.get('suggestFiles') === false) args.push('--no-suggest');
      args.push('--max-steps', String(config.get('maxSteps') || 40));
      const session = this.sessionFile();
      if (session) args.push('--session', session);
      const child = cp.spawn(python, args, { cwd: folder.uri.fsPath });
      this.child = child;
      let pending = '';
      let errors = '';
      child.stdout.setEncoding('utf8');
      child.stderr.setEncoding('utf8');
      child.stdout.on('data', (data) => {
        pending += data;
        const lines = pending.split('\n');
        pending = lines.pop();
        for (const line of lines) {
          try {
            if (this.child !== child) continue;
            const event = JSON.parse(line);
            if (event.type === 'error') child.reported = true;
            this.fromAssistant(event);
          } catch (e) { errors += line + '\n'; }
        }
      });
      child.stderr.on('data', (data) => { errors = (errors + data).slice(-2000); });
      child.stdin.on('error', () => {});
      child.on('error', (e) => this.ended(child, `Could not run ${python}: ${e.message}`));
      child.on('close', (code) => this.ended(child, code && !child.reported ? `The assistant stopped (code ${code}). ${errors.trim()}` : ''));
    } finally {
      this.starting = false;
    }
  }

  ended(child, message) {
    if (this.child !== child) return;
    this.child = null;
    this.busy = false;
    this.applyKeepAwake();
    this.edits.clear();
    if (message) this.post({ type: 'error', message });
    this.post({ type: 'done' });
  }

  stopProcess() {
    const child = this.child;
    this.child = null;
    this.busy = false;
    this.applyKeepAwake();
    this.edits.clear();
    if (child) { child.stdin.end(); child.kill(); }
  }

  send(message) {
    if (this.child) this.child.stdin.write(JSON.stringify(message) + '\n');
  }

  fromAssistant(event) {
    if (event.type === 'done') { this.busy = false; this.applyKeepAwake(); this.edits.clear(); }
    if (event.type === 'confirm' && event.kind === 'edit') {
      this.edits.set(event.id, { path: event.path, before: event.before, after: event.after });
      this.showDiff(event.id);
      // the file's text stays here; the panel only needs the diff
      const { before, after, ...rest } = event;
      return this.post(rest);
    }
    this.post(event);
  }

  // The file open in the editor, relative to the project, or '' if it is not part of it.
  openFile() {
    const editor = vscode.window.activeTextEditor || this.lastEditor;
    const folder = vscode.workspace.workspaceFolders && vscode.workspace.workspaceFolders[0];
    if (!folder || !editor || editor.document.uri.scheme !== 'file') return '';
    const relative = path.relative(folder.uri.fsPath, editor.document.uri.fsPath);
    if (relative.startsWith('..') || path.isAbsolute(relative)) return '';
    return relative.split(path.sep).join('/');
  }

  showOpenFile() {
    this.post({ type: 'openFile', name: this.openFile() });
  }

  // Sent after the request, and only when the box is ticked. A small model takes anything
  // attached for the subject, so say that it may not be.
  editorContext() {
    const name = this.openFile();
    if (!name) return '';
    const editor = vscode.window.activeTextEditor || this.lastEditor;
    let text = `\n\n(For reference only, ignore it unless my request is about it: my editor shows ${name}`;
    const selection = editor.selection;
    if (!selection.isEmpty) {
      let selected = editor.document.getText(selection);
      if (selected.length > 3000) selected = selected.slice(0, 3000) + '\n[cut]';
      text += `, with lines ${selection.start.line + 1}-${selection.end.line + 1} selected:\n${selected}\n`;
    }
    return text + ')';
  }

  async ask(text, withFile, web, auto, continuous, mode) {
    text = String(text || '').trim();
    if (!text || this.busy) return;
    if (!this.child) await this.start();
    if (!this.child) return this.post({ type: 'done' });
    this.busy = true;
    this.applyKeepAwake();
    if (vscode.workspace.getConfiguration('colibri').get('saveBeforeAsking')) await vscode.workspace.saveAll(false);
    // "!command" is run as typed
    this.send({ type: 'user', web, auto, continuous, mode, text: withFile && !continuous && !/^(!|\/(review|each|continuous|digest|remember|find|mode|research|md|summary) |\/(undo|memory|forget|index|reindex|status)$)/.test(text) ? text + this.editorContext() : text });
  }

  async showDiff(id) {
    const edit = this.edits.get(id);
    if (!edit) return;
    const name = path.basename(edit.path);
    const uri = (side) => vscode.Uri.from({ scheme: 'colibri-diff', path: `/${id}/${side}/${name}` });
    this.documents.set(uri('before').toString(), edit.before);
    this.documents.set(uri('after').toString(), edit.after);
    await vscode.commands.executeCommand('vscode.diff', uri('before'), uri('after'), `${name}: proposed change`, { preview: true });
  }

  newChat() {
    if (this.busy) return vscode.window.showInformationMessage('Stop the current answer first.');
    if (this.child) this.send({ type: 'reset' });
    else if (this.sessionFile()) fs.rmSync(this.sessionFile(), { force: true });
    this.post({ type: 'clear' });
  }

  restart() {
    this.stopProcess();
    this.post({ type: 'done' });
    this.start();
  }

  html(webview) {
    const uri = (file) => webview.asWebviewUri(vscode.Uri.joinPath(this.context.extensionUri, 'media', file));
    const nonce = require('crypto').randomBytes(16).toString('hex');
    return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}';">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="${uri('panel.css')}"></head><body>
<div id="server"><span id="serverState">Server</span><button type="button" id="serverButton" hidden></button><button type="button" id="serverLog" hidden>Log</button></div>
<div id="status"></div>
<div id="log" aria-live="polite"></div>
<div id="live" hidden><span class="spinner"></span><span id="liveText"></span><small id="elapsed"></small></div>
<form id="form">
  <div id="composer">
    <textarea id="input" rows="2" placeholder="Ask about your project…"></textarea>
    <div id="bar">
      <select id="mode" aria-label="Mode" title="What the assistant is for: fewer tools help a small model">
        <option value="all">Everything</option>
        <option value="code">Code</option>
        <option value="html">Documents and web pages</option>
        <option value="read">Read only</option>
      </select>
      <button type="button" id="stop" hidden>Stop</button>
      <button type="submit" id="send">Send</button>
    </div>
  </div>
  <div id="options">
    <label class="chip" title="Send the file open in the editor with your request"><input type="checkbox" id="withFile"><span id="fileName">Include open file</span></label>
    <label class="chip" title="Let the model search the internet. You approve each search and page."><input type="checkbox" id="web"><span>Internet</span></label>
    <label class="chip risky" title="Change files and run commands without asking. /undo takes file changes back."><input type="checkbox" id="auto"><span>Auto: don't ask</span></label>
    <label class="chip risky" title="Work round after round, without asking, until the request is done"><input type="checkbox" id="continuous"><span>Work until done</span></label>
    <label class="chip" title="Do not let the computer suspend by itself while a request runs"><input type="checkbox" id="keepAwake"><span>Keep PC awake</span></label>
  </div>
  <div id="hint">Enter sends · Shift+Enter new line · !command runs it yourself</div>
</form>
<script nonce="${nonce}" src="${uri('panel.js')}"></script></body></html>`;
  }
}

function activate(context) {
  const chat = new Chat(context);
  chat.documents = new Map();
  context.subscriptions.push(
    vscode.workspace.registerTextDocumentContentProvider('colibri-diff', {
      provideTextDocumentContent: (uri) => chat.documents.get(uri.toString()) || '',
    }),
    vscode.window.registerWebviewViewProvider('colibri.chat', chat, { webviewOptions: { retainContextWhenHidden: true } }),
    vscode.window.onDidChangeActiveTextEditor((editor) => { if (editor && editor.document.uri.scheme === 'file') { chat.lastEditor = editor; chat.showOpenFile(); } }),
    vscode.workspace.onDidChangeConfiguration((e) => { if (e.affectsConfiguration('colibri.keepAwake')) { chat.applyKeepAwake(); chat.showSettings(); } }),
    vscode.commands.registerCommand('colibri.newChat', () => chat.newChat()),
    vscode.commands.registerCommand('colibri.startServer', () => chat.startServer()),
    vscode.commands.registerCommand('colibri.stopServer', () => chat.stopServer()),
    vscode.commands.registerCommand('colibri.restart', () => chat.restart()),
    vscode.commands.registerCommand('colibri.askSelection', async () => {
      chat.lastEditor = vscode.window.activeTextEditor;
      await vscode.commands.executeCommand('colibri.chat.focus');
      chat.showOpenFile();
      chat.post({ type: 'prefill', text: 'Explain the selected code.' });
    }),
    { dispose: () => { chat.stopProcess(); chat.server.dispose(); } },
    chat.output,
  );
  chat.lastEditor = vscode.window.activeTextEditor;
}

module.exports = { activate, deactivate() {} };
