# Ministral 3 on colibri

`c/ministral` runs [Ministral 3 3B Instruct](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-BF16)
(Apache-2.0), text only, on the CPU or a Vulkan GPU, on Linux, Windows and macOS. It reads the
Hugging Face folder as downloaded (BF16, F16 or F32, no conversion) or a
llama.cpp GGUF with the release's `tokenizer.json` beside it. It is a separate
engine from the one for Mistral-Large-4 ([mistral-large4.md](mistral-large4.md)).

## Download

About 7.7 GB:

```sh
hf download mistralai/Ministral-3-3B-Instruct-2512-BF16 \
   --exclude consolidated.safetensors --local-dir ~/Models/ministral3-3b
```

`coli setup` lists it as `ministral-3-3b` and does the same.

## 8B and 14B

The same engine reads them: the architecture is the 3B's with more and wider layers.
**Neither has been run on colibri with real weights.**

| Model | Layers, hidden | BF16 download | 4-bit GGUF (Q4_K_M) |
| --- | --- | --- | --- |
| 8B | 34, 4096 | about 17.6 GB | about 5.2 GB |
| 14B | 40, 5120 | about 28 GB | about 8.2 GB |

`coli setup` lists the BF16 releases as `ministral-3-8b` and `ministral-3-14b`. They
want about 20 and 31 GB of RAM. The repositories without `-BF16` in the name hold FP8
weights, which this engine refuses.

With less RAM, use a GGUF. Put it in a folder with the release's `config.json` and
`tokenizer.json`, and pass the folder (one GGUF per folder). A GGUF runs on the CPU only.

```sh
D=~/colibri-models/ministral3-8b
hf download unsloth/Ministral-3-8B-Instruct-2512-GGUF \
   Ministral-3-8B-Instruct-2512-Q4_K_M.gguf --local-dir $D
hf download mistralai/Ministral-3-8B-Instruct-2512-BF16 config.json tokenizer.json --local-dir $D
./c/coli chat --model $D
```

## Build and run

Linux (gcc) and macOS (`brew install libomp` first):

```sh
make -C c ministral
./c/coli chat --model ~/Models/ministral3-3b
./c/coli web --model ~/Models/ministral3-3b
./c/coli serve --model ~/Models/ministral3-3b
```

Windows, in the MSYS2 **UCRT64** shell (see [windows.md](windows.md)):

```sh
make -C c ministral.exe
python c/coli chat --model D:/Models/ministral3-3b
```

The engine also runs on its own: `c/ministral MODEL -p "..." -n 64`, or
`c/ministral MODEL --chat`.

## GPU

Vulkan (NVIDIA, AMD, Intel). Build with `VK=1`, then pass `--gpu auto`:

```sh
sudo apt install libvulkan-dev glslc          # Debian/Ubuntu: headers and shader compiler
make -C c ministral VK=1
./c/coli chat --model ~/Models/ministral3-3b --gpu auto
```

On Windows (UCRT64) install `mingw-w64-ucrt-x86_64-vulkan-headers` and
`mingw-w64-ucrt-x86_64-shaderc`, then `make -C c ministral.exe VK=1`.

The whole model goes on the device: 16-bit weights when they fit in free video
memory, otherwise each row is quantized to 8 bits at load (about 3.5 GB plus the
cache for the 3B, so a 6 GB card). `MINISTRAL_VK_BITS=16` or `8` decides it.
8-bit answers differ somewhat from 16-bit ones. A GGUF runs on the CPU and says so.

### A context larger than the card

When the weights and the cache of `--ctx` tokens do not fit, the first layers go
on the GPU and the others run on the CPU with their cache in RAM. The engine says
how it split them:

```
[ministral] GPU: N of 26 layers on the device, M on the CPU with X GB of cache in RAM
```

Every layer on the CPU makes generation slower. A split also stores the GPU
layers' cache as float16, which is slightly less precise than float32.
`MINISTRAL_GPU_LAYERS=N` puts at most N layers on the GPU (0: none).

## What it needs

The weights are memory-mapped, and every token reads all of them: keep about
10 GB of RAM free for the BF16 release, or it reads from disk at every token.
On the CPU the speed is set by memory bandwidth. A quantized GGUF is smaller
and reads less per token.

## Limits

No images, no CUDA or Metal backend. The context is 4096 tokens unless
`CTX` (or `--ctx`) says otherwise.

## Tests

`make -C c ministral-tiny-check` builds the engine and runs it on a generated tiny checkpoint and compares it with `transformers`'
answers; it needs no download and no PyTorch. `python3 tools/check_ministral.py`
is the wider comparison, and needs PyTorch and `transformers`.

## Tool calls and `coli chat --dir FOLDER`

The server accepts OpenAI `tools` for Ministral. `coli chat --dir FOLDER` uses them to work in a folder:

```bash
cd my-project
/path/to/colibri/c/coli chat --model ~/Models/ministral3-3b --gpu auto --dir .
```

One command: it starts the model itself (or uses a `coli serve` that is already running).
In a plain `coli chat`, `/folder PATH` does the same and `/exit` comes back, and
`!COMMAND` runs a command of your own.

It reads, searches and edits files under the folder and runs commands, each command and edit
only after you answer `y`. A command you approve can reach whatever your account can.
`!command` runs one yourself and shows the model its output. The prompt holds a short map of
the folder, and a `project_graph` tool follows imports and names (Python, JavaScript,
TypeScript and C, found by pattern matching, so some links are missed).

The graph also holds one line about what each file is for (docstring, heading or first
comment). It is built without the model, saved under the user's cache directory
(`XDG_CACHE_HOME`, else `~/.cache`; `%LOCALAPPDATA%` on Windows) and updated for the files
that changed. The files that match a request are named beside it, so the model can go
straight to them; `--no-suggest` turns that off.

`@path` in a request gives the model that file. `replace_lines` edits by line number.
`git_history` reads commits without asking. `coli chat --review REV` (or `/review REV`) goes
through every commit after REV one at a time and saves a report in the cache directory. One
request may take up to 40 rounds of tool calls (`--max-steps`), and `--session FILE` keeps
the conversation between runs.

With `--web` (or `/web` in the prompt) the model can also search the internet and read a page.
It is off by default, every search and page is shown and waits for `y`, and addresses on this
computer or the local network are refused. Searches go to DuckDuckGo, which needs no key but
may refuse automated requests; with `BRAVE_API_KEY` set they go to the Brave Search API.

### Auto mode

`coli chat --auto` (or `/auto` at the prompt) changes files and runs commands without asking.
It does not run commands that delete, move or overwrite files, use `sudo`, push, talk to another
computer or reach outside the folder. With `--web`, each search and page still asks. `/undo`
takes back the file changes of the last request, not what a command did. These checks catch
ordinary mistakes; they are not a sandbox, so commit your work first.

### Working alone, and on many files

`coli chat --continuous "goal"` works round after round, in auto mode, until the model ends with
FINISHED, three rounds change nothing, or `--rounds` (20) are used. `/undo` takes back all the
file changes of the run. `coli chat --each "*.py" "instruction"` does the instruction on each
matching file in a conversation of its own; add `--auto` to skip the approvals. A small model
drifts from vague goals: say exactly what to change.

### Long answers and long reads

A step may use a quarter of the context (`--max-tokens` sets another number). An answer cut there
is carried on, and a cut-off file change is asked for again in smaller pieces. Only about 6000
tokens of conversation are kept, however large `--ctx` is, because the server may have to read
all of it again (`COLI_ASK_HISTORY` sets another number).

### Larger than the context

- A file of any size: `/digest FILE QUESTION` (the model's `ask_file` tool does the same) reads
  it part by part, each part on its own, and keeps only what answers. Up to 60 parts. Every part
  is read by the model, so a big file takes long; the same question again comes from the cache.
  The conversation is read again afterwards.
- A long chat: what is dropped is compressed into notes of requests, calls, results and answers,
  made by the program without the model. `/memory` shows them. Details are lost.
- Facts to keep: `/remember TEXT` saves a note that every later chat in the folder starts with.

### A folder index for research

`coli chat --index --dir FOLDER` reads every PDF, Word, Excel, PowerPoint, text and code file,
cuts them into parts of about a page, and has the model summarise each part, each file and the
folder. Search works after the first, fast pass. The summaries take about a minute per part on a
laptop, so a large folder takes hours: stop with Ctrl+C whenever you like and run it again.
Only new and changed files are done again. On Linux,
`systemd-inhibit --what=sleep coli chat --index --dir FOLDER` keeps the computer awake.

Then `/research QUESTION` answers from the best matching parts, with file and page, and the
model has a `knowledge_search` tool. Scanned PDFs (pictures) are not read, nor old `.doc` files.
In a git folder, ignored files are left out. The index is in the user's cache, not in the folder.
It does not update by itself: run `--index` again after files change.

### Shorter copies of a document

This happens by itself for every PDF or Office file that is read (up to `COLI_ASK_AUTO_PARTS`
parts, 20 by default; `0` turns summaries off; `read` mode writes no files). The index also keeps
which parts share rare words, so a search follows links from one document to another.

`/md FILE` saves a PDF or office file's text as Markdown without the model. `/summary FILE` has
the model summarise each part and saves `NAME.summary.md`: far fewer tokens, with details lost.
A stopped summary carries on where it was.

### Modes

`--mode` (or the Mode menu in VS Code and in the web page) is `all`, `code`, `html` (read
sources and write pages) or `read` (nothing changes). Fewer tools leave more context and fewer
wrong choices. `COLIBRI.md` in the folder is told to the model as the project's rules;
`colibri-template.html`, with `{{title}}` and `{{content}}`, is the design of created pages.
`/find TEXT` searches files, PDFs too, without the model.

### Excel, PowerPoint, HTML and PDF

`coli chat --dir FOLDER` creates `.xlsx`, `.pptx` and `.html` files and reads PDF, Word, Excel and PowerPoint
files: `pip install -r c/requirements-docs.txt` (HTML needs nothing).

### Charts, diagrams and pictures in HTML pages

In an `.html` file, `create_document` draws three fenced blocks. The model writes the
description, the code draws it, and the result is stored inside the page.

```chart
{"type": "bar", "title": "Cost per month", "labels": ["Jan", "Feb"], "values": [120, 95]}
```
```diagram
Folder -> Parts: read
Parts -> Database: index
```
```image
{"file": "report.pdf", "page": 3}
```

Charts (bar, line, pie) need `matplotlib`, diagrams the Graphviz program
(`sudo apt install graphviz`), pictures from a PDF `pypdf` and `Pillow`. An image block
takes pictures stored in a PDF, not drawings, and the model cannot see them.

### Other services (MCP)

List servers in `~/.config/colibri/mcp.json` (or the file `COLIBRI_MCP_CONFIG` names).
A file in the project folder is never read.

```json
{"mcpServers": {
  "colibri": {"command": "python3", "args": ["/path/to/colibri/c/coli", "mcp"]},
  "github": {"url": "https://api.githubcopilot.com/mcp/",
             "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}}
}}
```

`/mcp` lists the tools. The model finds them with `mcp_tools` and runs them with
`mcp_call`, so many tools cost little context. Every call asks you first. In auto mode
only tools named in the server's `"allow": [...]` list run. Modes other than `all`
have no MCP.

### In the web page

`coli web` starts the model and the page. Press the Folder button, choose a folder, and use
the chat box as usual. See [ui/README.md](../ui/README.md#working-on-a-folder).
