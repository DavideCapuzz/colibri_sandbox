// Starts and stops `coli serve` for the panel. It only ever stops a server it started itself.
'use strict';
const cp = require('child_process');
const http = require('http');

// The address coli serve should listen on, from the URL the assistant uses. Only this computer.
function local(url) {
  try {
    const u = new URL(url);
    const host = u.hostname.replace(/^\[|\]$/g, '');
    if (u.protocol !== 'http:' || !['127.0.0.1', 'localhost', '::1'].includes(host)) return null;
    return { host: host === 'localhost' ? '127.0.0.1' : host, port: Number(u.port || 80) };
  } catch (e) { return null; }
}

// Whether something answers like a Colibri server (a 401, for a key we lack, counts).
function answers(url) {
  return new Promise((resolve) => {
    const request = http.get(url.replace(/\/+$/, '').replace(/\/chat\/completions$/, '') + '/models', { timeout: 2000 }, (response) => {
      response.resume();
      resolve(response.statusCode === 200 || response.statusCode === 401);
    });
    request.on('timeout', () => request.destroy());
    request.on('error', () => resolve(false));
  });
}

class ColiServer {
  constructor(log, changed, platform = process.platform) {
    this.log = log;             // (text) => void, the server's output
    this.changed = changed;     // (state, detail) => void: 'starting', 'running', 'stopped'
    this.platform = platform;
    this.child = null;
    this.state = 'stopped';
  }

  set(state, detail) {
    this.state = state;
    this.changed(state, detail || '');
  }

  // Resolves true once it answers, false if it ended or was stopped first.
  async start({ python, coli, model, ctx, gpu, url }) {
    if (this.child) return this.state === 'running';
    const address = local(url);
    if (!address) throw new Error('colibri.url is not an address on this computer, so there is nothing to start here.');
    if (await answers(url)) throw new Error('A server is already running at that address.');
    if (this.child) return false;
    const args = [coli, 'serve', '--model', model, '--ctx', String(ctx), '--gpu', gpu, '--host', address.host, '--port', String(address.port)];
    this.log(`$ ${python} ${args.join(' ')}\n`);
    // its own process group, so that stopping it also stops the engine it starts
    const child = cp.spawn(python, args, { detached: this.platform !== 'win32', windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    this.child = child;
    this.stopWith = { python, coli, port: address.port };
    let tail = '';
    for (const stream of [child.stdout, child.stderr]) {
      stream.setEncoding('utf8');
      stream.on('data', (data) => { tail = (tail + data).slice(-600); this.log(data); });
    }
    const gone = (why) => {
      if (this.child !== child) return;
      this.child = null;
      this.set('stopped', why);
    };
    child.on('error', (e) => gone(`Could not run ${python}: ${e.message}`));
    child.on('exit', (code) => gone(this.state === 'stopping' ? '' : `The server ended (code ${code}). ${tail.trim().split('\n').slice(-3).join(' ')}`));
    this.set('starting');
    while (this.child === child && this.state === 'starting') {   // loading a model takes a while
      if (await answers(url)) {
        if (this.child !== child) break;
        this.set('running');
        return true;
      }
      await new Promise((done) => setTimeout(done, 1000));
    }
    return false;
  }

  signal(child, name) {
    try {
      if (this.platform === 'win32') cp.spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true });
      else process.kill(-child.pid, name);
    } catch (e) { /* already gone */ }
  }

  stop() {
    const child = this.child;
    if (!child) return;
    this.set('stopping');
    if (this.platform === 'win32') {
      // `coli stop` lets the server finish cleanly; end the process tree only if it does not
      const { python, coli, port } = this.stopWith;
      cp.spawn(python, [coli, 'stop', '--port', String(port)], { windowsHide: true, stdio: 'ignore' }).on('error', () => this.signal(child));
    } else this.signal(child, 'SIGTERM');
    setTimeout(() => { if (this.child === child) this.signal(child, 'SIGKILL'); }, 20000).unref();
  }

  // When VS Code closes there is no time to wait.
  dispose() {
    if (this.child) this.signal(this.child, 'SIGTERM');
    this.child = null;
  }
}

module.exports = { ColiServer, answers, local };
