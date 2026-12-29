// Stops the computer from suspending on its own while a request runs. Each helper holds its
// lock only while `cat` (or PowerShell) is reading from us, so it is released when we close
// the pipe, and also if VS Code dies. It cannot keep anything running through a suspend you
// start yourself.
'use strict';
const cp = require('child_process');

function commands(platform) {
  if (platform === 'darwin') return [['caffeinate', ['-i', '-s', 'cat']]];
  if (platform === 'win32') {
    const script = '$m = \'[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);\';'
      + '$k = Add-Type -MemberDefinition $m -Name Power -Namespace Colibri -PassThru;'
      + '[void]$k::SetThreadExecutionState([uint32]\'0x80000001\');'   // continuous + system required
      + '[void][Console]::In.ReadToEnd()';
    return [['powershell.exe', ['-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')]]];
  }
  // GNOME (Ubuntu) watches its own inhibitors, other desktops logind's: hold both
  return [
    ['gnome-session-inhibit', ['--app-id', 'colibri-ask', '--reason', 'Colibri is answering', '--inhibit', 'suspend:idle', 'cat']],
    ['systemd-inhibit', ['--what=sleep:idle', '--who=Colibri Chat', '--why=Colibri is answering', 'cat']],
  ];
}

class KeepAwake {
  constructor(failed, platform = process.platform) {
    this.failed = failed;       // called when no helper could take a lock
    this.platform = platform;
    this.children = [];
  }

  hold() {
    if (this.children.length) return;
    const list = commands(this.platform);
    let lost = 0;
    this.children = list.map(([program, args]) => {
      const child = cp.spawn(program, args, { stdio: ['pipe', 'ignore', 'ignore'], windowsHide: true });
      let gone = false;
      const end = () => {
        // still wanted, yet the helper ended: it did not get or keep the lock
        if (gone || !this.children.includes(child)) return;
        gone = true;
        if (++lost === list.length) { this.children = []; this.failed(); }
      };
      child.on('error', end);
      child.on('exit', end);
      child.stdin.on('error', () => {});
      return child;
    });
  }

  release() {
    const children = this.children;
    this.children = [];
    for (const child of children) child.stdin.end();
  }
}

module.exports = { KeepAwake, commands };
