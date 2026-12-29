# Colibri Chat

A chat view in VS Code for a model served by Colibri. It runs `coli chat --json` in your
project folder: the same assistant as in the terminal.

1. Install: `code --install-extension colibri-ask-0.13.0.vsix`
2. Open your project folder and click the Colibri icon in the side bar.
3. Press **Start server**, then pick your `c/coli` file and your model folder when asked.
   A server you started yourself in a terminal is used as it is.

The server started here stops with **Stop server** and when the window closes or reloads.
Its output is under **Log**. Settings: `colibri.ctx`, `colibri.gpu`, `colibri.autoStartServer`.

The chat and what the model remembers of it are kept across window reloads. **Colibri: New
chat** clears both.

Every command and file change waits for **Run** / **Apply**. Open files are saved before each
request (setting `colibri.saveBeforeAsking`).

The switches under the input turn options on for your requests. While one runs, a line above the
input says what it is doing and for how long; the steps it took fold into one line that opens on a
click. Code blocks in answers have a **Copy** button.

**Auto: don't ask** (off by default, and off again after a reload) lets the model change
files and run commands without Run / Apply. It still does not run commands that delete, move or
overwrite files, use `sudo`, push, talk to another computer or reach outside the folder, and
internet search still waits for **Allow**. `/undo` takes back the file changes of the last
request, not what a command did. This is a safety net, not a sandbox: commit your work first.

**Work until done** sends your request as a goal: the model works round after
round without asking (as in auto mode) until it says it is finished, three rounds pass with
nothing changed, or 20 rounds are up. **Stop** ends it.

`/each *.py add docstrings` does one instruction on every matching file, one at a time.

**Excel, PowerPoint, HTML and PDF.** Ask for an `.xlsx`, `.pptx` or `.html` file, or name a
PDF with `@file.pdf`. Install the packages once, in the Python the panel uses:
`pip install -r c/requirements-docs.txt` (on Ubuntu add `--user --break-system-packages`).

**Large files and long chats.** `/digest file question` reads a file of any size part by part.
Old conversation is compressed into short notes (`/memory` shows them). `/remember text` keeps a
note about the project for every later chat; `/forget` clears those.

**Mode** (beside Send) gives the model only what a job needs: *everything*, *code*,
*documents and web pages* (read sources, write `.html`) or *read only*. A `COLIBRI.md` file in the
folder is told to the model as the project's rules; a `colibri-template.html` with `{{title}}` and
`{{content}}` is used as the design of the pages it creates. `/find text` searches files and PDFs
without the model.

**Folder index.** `/index` reads every PDF, Word, Office, text and code file and has the model
summarise each part; `/research question` then answers from the best parts, with file and page.
Indexing a large folder takes hours: **Stop** and `/index` again carry on. `/status` shows how far
it is.

**Reading the folder.** When the panel opens (or you choose a folder on the web page), every
file is read into a search index, without the model. Each question then carries the passages
that match it. `COLI_ASK_AUTO_INDEX=0` turns the reading off, `COLI_ASK_PASSAGES=0` the passages.
`/index` also has the model summarise everything, which takes much longer.

**PDFs and Office files.** Every one that is read is indexed for search, saved as `name.md`
and summarised into `name.summary.md`, once. Files of more than 20 parts are only summarised
when you say `/summary FILE`. A long file named with `@` reaches the model as its summary and the
passages about your question. `/research QUESTION` searches all files and follows links between
them. `COLI_ASK_AUTO_PARTS` changes the 20; `0` turns automatic summaries off.

**Project graph.** The assistant indexes the folder (what each file is about, its names, which
files use which) without using the model, saves it in your cache directory, and names the
files that match a request beside it (`colibri.suggestFiles`).

**Keep PC awake** stops the computer suspending by itself during a request.
Nothing runs while a computer is suspended, and a request still waits for Run / Apply.

**Internet** (off by default) lets the model search and read pages. Each search and
page waits for **Allow**, because it leaves your computer.

`@path` gives the model that file. `/review <commit>` reads every commit after it, one at a
time, and saves a report.

Pasted code is put in a ``` block; Shift+Enter starts a new line.

Build the package: `npx @vscode/vsce package` in this folder.
