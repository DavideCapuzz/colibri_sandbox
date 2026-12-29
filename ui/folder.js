/* Work on a folder from the chat page. While a folder is open, the composer sends to a
   `coli chat --json` session in it (ask_bridge.py): the model reads and changes its files and
   runs commands, asking first. It takes what it needs of the page from window.colibri.
   Only a server on this machine offers it. */
(async () => {
  "use strict";
  const {$, ta, send, thread, app, url, md, tr, esc, fit, setView, newConv, renderThread, busy} = window.colibri;
  let token;
  try {
    const found = await fetch(url("/ask/open"), {headers: {"X-Colibri-UI": "1"}});
    if (!found.ok) return;
    token = (await found.json()).token;
  } catch (e) { return; }
  if (!/^[\w-]+$/.test(token || "")) return;

  let id = null, generation = 0, answer = null, shown = null, busyHere = false;
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  async function api(action, body) {
    const response = await fetch(url("/ask/" + action), {method: "POST",
      headers: {"Content-Type": "application/json", "X-Colibri-UI": "1", "X-Ask-Token": token},
      body: JSON.stringify(body || {})});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || response.status);
    return data;
  }

  const style = el("style", "", `
#folderBar{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;padding:6px 10px;width:calc(100% - 32px);max-width:928px;margin:0 auto 6px;border:1px solid var(--line-soft);border-radius:12px;background:var(--surface-2);font-size:13px}
#folderBar[hidden]{display:none}#folderBar code{overflow-wrap:anywhere;font-weight:600}#folderBar select,#folderBar button,#folderPick button,#folderPick select,.fcard button{font:inherit;color:inherit;background:transparent;border:1px solid var(--line-soft);border-radius:8px;padding:3px 10px;cursor:pointer}
.fnote{color:var(--ink-soft);font:12px ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.fcard{border:1px solid var(--line-soft);border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:8px}
.fcard pre{max-height:18rem;overflow:auto;margin:0;font-size:12px}.fcard div:last-child{display:flex;gap:8px;align-items:center}
#folderPick{width:min(36rem,92vw);background:var(--surface-2);color:var(--ink);border:1px solid var(--line-soft);border-radius:12px}
#folderPick ul{list-style:none;padding:0;max-height:45vh;overflow:auto}#folderPick li button{width:100%;text-align:left;border:0}`);
  document.head.append(style);

  const bar = el("div");
  bar.id = "folderBar";
  bar.hidden = true;
  bar.innerHTML = `<span>📁 <code></code></span>
<select aria-label="Mode"><option value="all">everything</option><option value="code">code</option>
<option value="html">documents and web pages</option><option value="read">read only</option></select>
<label><input type="checkbox" data-f="auto"> Auto (do not ask)</label>
<label><input type="checkbox" data-f="continuous"> Until done</label>
<label><input type="checkbox" data-f="web"> Internet</label>
<button type="button" data-f="index" title="Summarise every file, for /research">Index</button>
<button type="button" data-f="stop">Stop</button>
<button type="button" data-f="close">Close folder</button>
<span class="fnote" data-f="state"></span>`;
  $("#cwrap").before(bar);
  const part = (name) => bar.querySelector(`[data-f=${name}]`);

  const picker = el("dialog");
  picker.id = "folderPick";
  picker.innerHTML = `<p><select aria-label="Start from"></select> <code></code></p><ul></ul>
<p><button type="button" data-f="use">Use this folder</button> <button type="button" data-f="cancel">Cancel</button></p>`;
  document.body.append(picker);
  const roots = picker.querySelector("select"), list = picker.querySelector("ul");
  const use = picker.querySelector("[data-f=use]");

  function put(node) {
    const scroller = $("#stage"), bottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    thread.append(node);
    app.dataset.chat = "on";
    if (bottom) scroller.scrollTop = scroller.scrollHeight;
    return node;
  }
  const note = (text) => put(el("div", "fnote", text));
  function card(m) {
    const box = el("div", "fcard"), buttons = el("div"), session = id;
    box.append(el("strong", "", m.title));
    if (m.warning) box.append(el("div", "", "WARNING: " + m.warning));
    box.append(el("pre", "", m.detail), buttons);
    for (const [label, ok] of [["Approve", true], ["Reject", false]]) {
      const button = el("button", "", label);
      button.type = "button";
      button.onclick = () => {
        buttons.textContent = ok ? "Approved" : "Rejected";
        api("send", {id: session, message: {type: "confirm", id: m.id, ok}}).catch((e) => note(e.message));
      };
      buttons.append(button);
    }
    put(box);
  }
  function show(m) {
    if (m.type === "delta") {
      if (!answer) { answer = put(el("div", "msg-asst")); answer.raw = ""; }
      answer.raw += m.text;
      answer.innerHTML = md(answer.raw, []);       /* md() escapes the text */
      $("#stage").scrollTop = $("#stage").scrollHeight;
      return;
    }
    answer = null;
    if (m.type === "ready") part("state").textContent = m.files + " files · context " + m.ctx;
    else if (m.type === "note") note(m.text);
    else if (m.type === "error") note(m.message);
    else if (m.type === "confirm") card(m);
    else if (m.type === "done") busyHere = false;
    else if (m.type === "closed") note("The session ended. Open the folder again.");
  }
  async function listen(mine, session) {
    let after = 0;
    while (mine === generation) {
      try {
        const data = await api("events", {id: session, after});
        if (mine !== generation) return;
        after = data.next;
        data.events.forEach(show);
        if (data.events.some((e) => e.type === "closed")) return;
      } catch (e) {
        if (mine === generation) note(e.message);
        return;
      }
    }
  }
  function leave() {
    if (!id) return;
    generation++;
    api("close", {id}).catch(() => {});
    id = null; answer = null; busyHere = false;
    bar.hidden = true;
  }
  async function open(chosen, path) {
    if (busy()) return;
    leave();
    setView("chat");
    newConv();                  /* the folder's messages are not saved with the chats */
    const made = await api("new", chosen);
    id = made.id;
    try { localStorage.setItem("colibri.folder", JSON.stringify(chosen)); } catch (e) { /* private window */ }
    bar.querySelector("code").textContent = path;
    part("state").textContent = "opening…";
    bar.hidden = false;
    note("Folder: " + path + " — ask, or give a task. !command runs one; /index, /research, /find, /undo also work.");
    listen(++generation, id);
    ta.focus();
  }
  function say(text, plain) {
    if (!id || !text) return;
    put(el("div", "msg-user", text));
    answer = null;
    busyHere = true;
    api("send", {id, message: {type: "user", text, mode: bar.querySelector("select").value,
      auto: part("auto").checked, web: part("web").checked,
      continuous: !plain && part("continuous").checked}}).catch((e) => note(e.message));
  }
  function sendFromComposer(event) {
    if (!id) return;                               /* no folder: the page's own chat */
    event.preventDefault();
    event.stopImmediatePropagation();
    const text = ta.value.trim();
    if (!text) return;
    if (busyHere) { window.alert("Wait for the answer, or press Stop."); return; }
    ta.value = "";
    fit();
    say(text, /^[!\/]/.test(text));
  }
  document.addEventListener("keydown", (e) => {
    if (e.target === ta && e.key === "Enter" && !e.shiftKey && !e.isComposing) sendFromComposer(e);
  }, true);
  document.addEventListener("click", (e) => {
    if (send.contains(e.target)) sendFromComposer(e);
    else if (e.target.closest("#newChat, #convList")) leave();
  }, true);
  part("stop").onclick = () => id && api("send", {id, message: {type: "stop"}}).catch((e) => note(e.message));
  part("index").onclick = () => say("/index", true);
  part("close").onclick = () => { leave(); renderThread(); };
  addEventListener("pagehide", () => {
    if (id) fetch(url("/ask/close"), {method: "POST", keepalive: true,
      headers: {"Content-Type": "application/json", "X-Colibri-UI": "1", "X-Ask-Token": token}, body: JSON.stringify({id})});
  });

  async function browse(folder, sub) {
    const data = await api("browse", {folder, sub});
    shown = {folder, sub: data.sub, path: data.path};
    picker.querySelector("code").textContent = data.path;
    use.disabled = !data.usable;
    use.title = data.usable ? "" : "Open one of the folders inside it";
    list.textContent = "";
    const row = (label, to) => {
      const item = el("li"), button = el("button", "", label);
      button.type = "button";
      button.onclick = () => browse(folder, to).catch((e) => note(e.message));
      item.append(button);
      list.append(item);
    };
    if (data.sub) row("⬆  up", data.sub.split("/").slice(0, -1).join("/"));
    for (const name of data.dirs) row("📁 " + name, data.sub ? data.sub + "/" + name : name);
  }
  async function choose() {
    const data = await api("folders");
    roots.textContent = "";
    data.folders.forEach((folder, number) => roots.add(new Option(folder, number)));
    roots.hidden = data.folders.length < 2;
    let last = null;
    try { last = JSON.parse(localStorage.getItem("colibri.folder")); } catch (e) { /* none */ }
    picker.showModal();
    try { await browse(last ? last.folder : 0, last ? last.sub : ""); } catch (e) { await browse(0, ""); }
  }
  roots.onchange = () => browse(Number(roots.value), "").catch((e) => note(e.message));
  picker.querySelector("[data-f=cancel]").onclick = () => picker.close();
  use.onclick = () => {
    picker.close();
    open({folder: shown.folder, sub: shown.sub}, shown.path).catch((e) => note(e.message));
  };

  const start = () => choose().catch((e) => note(e.message));
  const rail = el("button", "railbtn");
  rail.id = "folderBtn";
  rail.title = tr("Apri una cartella");
  rail.innerHTML = '<svg class="ic"><use href="#i-folder"/></svg>';
  $(".railbtn[data-view=chat]").after(rail);
  rail.onclick = start;
  $("#plusPop").insertAdjacentHTML("beforeend", '<button data-k="folder"><svg class="ic ic--sm"><use href="#i-folder"/></svg>' +
    esc(tr("Apri una cartella")) + "<small>" + esc(tr("Indicizza e lavora sui file")) + "</small></button>");
  $("#plusPop [data-k=folder]").onclick = start;
})();
