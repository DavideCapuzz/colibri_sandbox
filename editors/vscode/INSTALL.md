# Installing Colibri Chat in VS Code

Colibri Chat is a chat panel in VS Code for a model running on your own computer with Colibri.
It can read your project, edit files and run commands, and every change waits for your approval, unless you turn on auto mode.

This guide is for version **0.12.0**.

## What you need

| | |
|---|---|
| VS Code | 1.80 or newer |
| Python | 3.10 or newer |
| Node.js | 20 or newer, only to build the package |
| Colibri | this repository, with the engine built |
| A model | the model folder on your disk |

Check the versions:

```bash
code --version
python3 --version
node --version
```

## 1. Build the engine

From the repository root. These commands build the Ministral 3 engine.

```bash
make -C c ministral VK=1    # with GPU support (Vulkan)
make -C c ministral         # or CPU only
```

`./start-here.sh` can also do the setup for you. See `docs/ministral.md` for GPU details.

## 2. Build the extension package

```bash
cd editors/vscode
npx @vscode/vsce@3 package
```

This creates `colibri-ask-0.12.0.vsix` in the same folder. It needs a network connection the
first time, to download the packaging tool. Do not commit the `.vsix` file.

## 3. Install it

```bash
code --install-extension colibri-ask-0.12.0.vsix
```

Without the `code` command: in VS Code open the Command Palette (Ctrl+Shift+P, or Cmd+Shift+P
on macOS), run **Extensions: Install from VSIX...** and pick the file.

Then run **Developer: Reload Window**.

## 4. First start

1. Open your project folder (**File > Open Folder**) and trust it. The extension is disabled
   in untrusted folders.
2. Click the **Colibri** icon in the side bar.
3. Press **Start server**. The first time, choose:
   - the `c/coli` file in your Colibri folder
   - your model folder
4. Wait until the model has loaded, then type your request.

Both choices are saved, so you are asked only once. The server's output is under **Log**.

### Using a server from a terminal instead

```bash
python3 c/coli serve --model /path/to/model --gpu auto --ctx 8192
```

The panel uses a running server as it is. **Stop server** only stops a server that the panel
started; stop yours in its terminal.

## Using it

| Action | How |
|---|---|
| New line in the input | Shift+Enter |
| Give the model a file | `@path/to/file` |
| Ask about selected code | right-click > **Colibri: Ask about selection** |
| Review commits | `/review <commit>` |
| Approve a command or file change | **Run** / **Apply** |
| Start a new chat | **Colibri: New chat** |
| Let it decide alone | tick **Auto: do not ask me** |
| Take file changes back | `/undo` |
| A PDF as Markdown, or a short summary | `/md file.pdf`, `/summary file.pdf` |
| Summarise a folder for fast research | `/index`, then `/research question` |
| Choose what the assistant is for | the **Mode** menu |
| Search files and PDFs, without the model | `/find words` |
| Ask about a very large file | `/digest big.log why does it fail` |
| Keep a fact about the project | `/remember tests run with make test` |
| Let it work until done | tick **Continuous: work until done** |
| Same change on many files | `/each *.py add docstrings` |

- **Auto: do not ask me** changes files and runs commands without **Run** / **Apply**. It
  still refuses commands that delete, move or overwrite files, use `sudo`, push, talk to
  another computer or reach outside the folder. `/undo` takes back file changes only. It is
  not a sandbox: commit your work first.
- The chat is kept when the window reloads.
- The server started by the panel stops when the window closes or reloads.
- **Search the internet** is off by default. When on, each search and page waits for **Allow**.
- **Keep PC awake while working** stops automatic suspend during a request. Nothing runs while
  the computer is suspended.

## Excel, PowerPoint and PDF

HTML needs nothing more. For the others, install the packages once:

```bash
sudo apt install python3-pip                                              # Ubuntu, if pip3 is missing
pip3 install --user --break-system-packages openpyxl python-pptx pypdf     # Ubuntu
pip install -r c/requirements-docs.txt                                     # Windows, macOS, virtual environments
```

Then ask, for example: `read @report.pdf and make summary.html with the main points`.

## Windows

The same steps work, with `python` instead of `python3`. Commands the model runs use the
Windows command prompt. Building the engine needs MinGW: see `docs/ministral.md`.

## Settings

Open **Settings** and search for `colibri`.

| Setting | Default | Meaning |
|---|---|---|
| `colibri.coliPath` | empty | Path of `c/coli` |
| `colibri.modelPath` | empty | Model folder for **Start server** |
| `colibri.python` | empty | Python to use (`python3`, or `python` on Windows) |
| `colibri.url` | `http://127.0.0.1:8000/v1` | Address of the server |
| `colibri.ctx` | 8192 | Context size in tokens. Larger needs more memory |
| `colibri.gpu` | `auto` | `auto` or `none` |
| `colibri.autoStartServer` | off | Start the server when the panel opens |
| `colibri.maxTokens` | 0 | Tokens per step. 0: a quarter of the context |
| `colibri.maxSteps` | 40 | Most rounds of tool calls for one request |
| `colibri.suggestFiles` | on | Suggest files from the project graph |
| `colibri.saveBeforeAsking` | on | Save open files before each request |
| `colibri.keepAwake` | off | Same as **Keep PC awake while working** |

After changing `maxTokens`, `maxSteps` or `suggestFiles`, run **Colibri: Reconnect**. After
changing `ctx` or `gpu`, stop and start the server.

## Updating

```bash
git pull
make -C c ministral VK=1    # without VK=1 for CPU only
cd editors/vscode
npx @vscode/vsce@3 package
code --install-extension colibri-ask-*.vsix --force
```

Then run **Developer: Reload Window**. If several `.vsix` files are in the folder, delete the
old ones first.

## Problems

| What you see | What to do |
|---|---|
| `code: command not found` | Use **Extensions: Install from VSIX...**. On macOS you can also run **Shell Command: Install 'code' command in PATH** |
| No Colibri icon | Reload the window, and check that the folder is trusted |
| `Could not run python3` | Install Python 3.10+, or set `colibri.python` |
| `A server is already running at that address` | Use that server, or stop it: `python3 c/coli stop` |
| `The server ended (code ...)` | Open **Log**. Check that the engine is built and the model folder is right |
| Wrong `c/coli` or model picked | Change `colibri.coliPath` or `colibri.modelPath` in Settings |

## Uninstall

```bash
code --uninstall-extension colibri-local.colibri-ask
```
