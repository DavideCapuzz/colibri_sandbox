"""coli chat's project graph: what each file of the folder is about, its names, which files
use which, and which of them a request is likely about. Built without the model and saved
in the user's cache directory, so only files that changed are read again."""
import hashlib
import json
import math
import os
import re
import subprocess

MAP_CHARS = 6000          # about 1,800 tokens
MAX_FILES = 4000
HINT_FILES = 5
INDEX_VERSION = 3
FILE_WORDS = 1500         # different words of a file kept for searching
PHRASE_FILES = 60         # likeliest files read again to look for a copied sentence

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
             "target", ".next", ".cache", ".idea", ".pytest_cache"}

SYMBOLS = {
    ".py": r"^(?:async\s+def|def|class)\s+([A-Za-z_]\w*)",
    ".js": r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)",
    ".ts": r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)",
    ".c": r"^(?!(?:if|for|while|switch|return)\b)[A-Za-z_][\w \t\*]*?\b([A-Za-z_]\w*)\s*\([^;]*$",
    ".go": r"^(?:func\s+(?:\([^)]*\)\s*)?|type\s+)([A-Za-z_]\w*)",
    ".rs": r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait)\s+([A-Za-z_]\w*)",
    ".java": r"^\s*(?:public\s+|final\s+|abstract\s+)*(?:class|interface|enum|record)\s+([A-Za-z_]\w*)",
    ".sh": r"^(?:function\s+)?([A-Za-z_]\w*)\s*\(\)",
    ".md": r"^#{1,3}\s+(.+?)\s*$",
    ".toml": r"^\[\[?([^\]\n]+)\]",
    ".yml": r"^([A-Za-z_][\w.-]*):",
    ".mk": r"^([A-Za-z_][\w.-]*)[ \t]*:(?![=:])",
    ".html": r"<(?:title|h1)[^>]*>([^<\n]+)<",
}
for _a, _b in ((".jsx", ".js"), (".mjs", ".js"), (".tsx", ".ts"), (".h", ".c"), (".cpp", ".c"),
               (".hpp", ".c"), (".cc", ".c"), (".bash", ".sh"), (".yaml", ".yml"), (".htm", ".html")):
    SYMBOLS[_a] = SYMBOLS[_b]

# Words of a request that say nothing about which file it is about (English and Italian).
STOPWORDS = frozenset("""a an and are as at be but by can could do does file files folder for from
check code improve need needed work working thing things problem way see look
have here how i if in into is it its make me my of on or our please project should show so that
the their them then there these this to use used using want was we what when where which who why
will with would you your add change fix code run new get set all any not no yes more
al alla anche che chi ci come con cosa da dal del della di dove e gli ha hai il in la le lo ma mi
nel nella non per piu quale questo questa se si sono su sul un una uno voglio puoi fare fai""".split())


def inside(root, name):
    """Whether root/name, links followed, is still under root (root is a real path)."""
    full = os.path.realpath(os.path.join(root, name))
    return os.path.isfile(full) and full.startswith(root.rstrip(os.sep) + os.sep)


def list_files(root):
    """Files under root: what git tracks or would add, else a walk. A link that leads
    outside the folder is left out."""
    root = os.path.realpath(root)
    try:
        out = subprocess.run(["git", "-C", root, "-c", "core.fsmonitor=false", "ls-files", "-z", "--cached", "--others",
                              "--exclude-standard"], capture_output=True, timeout=20)
        if out.returncode == 0:
            names = sorted({n for n in out.stdout.decode("utf-8", "replace").split("\0") if n})
            return [n for n in names if inside(root, n)][:MAX_FILES]
    except (OSError, subprocess.TimeoutExpired):
        pass
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            relative = os.path.relpath(os.path.join(base, name), root).replace(os.sep, "/")
            if not inside(root, relative):
                continue
            found.append(relative)
            if len(found) >= MAX_FILES:
                return found
    return found


def read_source(root, name):
    """A file's text for the map and the graph; None for a large or binary one."""
    path = os.path.join(root, name)
    try:
        if os.path.getsize(path) > 400_000:
            return None
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    return None if b"\0" in data[:2000] else data.decode("utf-8", "replace")


def kind_of(name):
    base = os.path.basename(name)
    if base in ("Makefile", "makefile", "GNUmakefile"):
        return ".mk"
    return os.path.splitext(base)[1].lower()


def summarise(kind, text):
    """What a file says it is, in one line: its docstring, heading or first comment."""
    head = text[:3000].lstrip("\ufeff")
    if kind == ".json":
        match = re.search(r'"description"\s*:\s*"([^"\n]{8,})"', head)
        return match.group(1)[:100] if match else ""
    if kind == ".py":
        match = re.match(r"""(?:[ \t]*(?:#[^\n]*)?\n)*[ \t]*[rRbBuU]?(?:\"\"\"|''\')\s*([^\n]*)""", head)
        if match:
            return match.group(1).rstrip("\"' ")[:100]
    if kind in (".html", ".htm"):
        match = re.search(r"<title[^>]*>([^<\n]+)<", head)
        return match.group(1).strip()[:100] if match else ""
    for line in head.splitlines()[:30]:
        line = line.strip()
        if not line or line.startswith(("#!", "<!", "#include", "#pragma", "#ifndef", "#define", "---",
                                        "[!", "![", "<")):
            continue
        if kind == ".md":
            words = line.lstrip("#> ").strip()
        else:
            match = re.match(r"(?://+|/\*+|#+|--|;+|\*)\s*(.*)", line)
            if not match:
                if re.match(r"""(?:['"]use strict|import\b|from\b|package\b)""", line):
                    continue
                return ""                        # code starts: no header comment
            words = match.group(1).replace("*/", "").strip()
        if len(words) < 8 or re.match(r"(?i)(copyright|spdx|license|-\*-|eslint|shellcheck|coding[:=])", words):
            continue
        return words[:100]
    return ""


def words(text):
    """The words of a name or a request: getUserName and get_user_name give get, user, name."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    found = []
    for word in re.findall(r"[^\W_]+", text.lower()):
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if len(word) > 1 and word not in STOPWORDS:
            found.append(word)
    return found


def phrases_of(request):
    """Runs of three or more consecutive words of a request, longest first."""
    tokens = re.findall(r"[^\W_]+", request.lower())[:60]
    found = []
    for size in range(min(8, len(tokens)), 2, -1):
        for start in range(len(tokens) - size + 1):
            run = tokens[start:start + size]
            # mostly little words ("how do I") says nothing about a file
            if sum(t not in STOPWORDS and len(t) > 2 for t in run) >= 2:
                found.append(" ".join(run))
    return found[:120]


def cache_file(root):
    base = os.environ.get("XDG_CACHE_HOME") or (os.environ.get("LOCALAPPDATA") if os.name == "nt" else None) \
        or os.path.join(os.path.expanduser("~"), ".cache")
    digest = hashlib.sha256(root.encode("utf-8", "surrogateescape")).hexdigest()[:16]
    return os.path.join(base, "colibri", "ask", digest + ".json")


class Graph:
    """The project as a graph: what each file is about, its top-level names, and which files
    import which. Found by pattern matching (imports: Python, JavaScript/TypeScript, C), so
    some links are missed. Saved, so that only files that changed are read again."""

    def __init__(self, root):
        self.root = root
        self.files = list_files(root)
        known = set(self.files)
        listing = hashlib.sha256("\0".join(self.files).encode("utf-8", "surrogateescape")).hexdigest()
        saved = self.load(cache_file(root))
        # a new or removed file can change what an import points to
        old = saved.get("entries", {}) if saved.get("listing") == listing else {}
        entries, self.parsed = {}, 0
        for name in self.files:
            try:
                stat = os.stat(os.path.join(root, name))
            except OSError:
                continue
            signature = [stat.st_mtime_ns, stat.st_size]
            entry = old.get(name)
            if not entry or entry.get("signature") != signature:
                entry = self.parse(name, known)
                entry["signature"] = signature
                self.parsed += 1
            entries[name] = entry
        if self.parsed or len(entries) != len(old):
            self.save(cache_file(root), {"version": INDEX_VERSION, "listing": listing, "entries": entries})
        text = {n: e for n, e in entries.items() if "lines" in e}
        self.lines = {n: e["lines"] for n, e in text.items()}
        self.symbols = {n: e["symbols"] for n, e in text.items()}
        self.imports = {n: e["imports"] for n, e in text.items()}
        self.summaries = {n: e["summary"] for n, e in text.items() if e["summary"]}
        self.contents = {n: e["words"] for n, e in text.items()}
        self.users = {}
        for name, targets in self.imports.items():
            for target in targets:
                self.users.setdefault(target, []).append(name)

    def parse(self, name, known):
        text = read_source(self.root, name)
        if text is None:
            return {}
        kind = kind_of(name)
        found = {}
        if kind in SYMBOLS:
            for match in re.finditer(SYMBOLS[kind], text, re.MULTILINE):
                found.setdefault(match.group(1).strip()[:60], text.count("\n", 0, match.start(1)) + 1)
                if len(found) >= 200:
                    break
        return {"lines": text.count("\n"), "symbols": found, "summary": summarise(kind, text),
                "imports": sorted(set(self.resolve(name, kind, text, known)) - {name}),
                "words": " ".join(list(dict.fromkeys(words(text)))[:FILE_WORDS])}

    @staticmethod
    def load(path):
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            return saved if saved.get("version") == INDEX_VERSION else {}
        except (OSError, ValueError, AttributeError):
            return {}

    @staticmethod
    def save(path, data):
        """Best effort: without a cache the folder is read again next time."""
        temporary = f"{path}.{os.getpid()}"
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            with open(temporary, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(temporary, path)
        except (OSError, ValueError):
            pass

    def relevant(self, request, limit=HINT_FILES, strong=False):
        """The files whose path, names or description match the words of a request, best
        first. A word that few files have counts for more than a common one."""
        wanted = set(words(request))
        if not wanted:
            return []
        fields = {}
        for name in self.files:
            content = set(self.contents.get(name, "").split())
            fields[name] = ((set(words(name)), 4), (set(words(" ".join(self.symbols.get(name, ())))), 2),
                            (set(words(self.summaries.get(name, ""))), 2),
                            # the whole text: a long file has every word, so each counts for less
                            (content, 1.0 / (1 + len(content) / 500)))
        weight = {}
        for word in wanted:
            count = sum(any(word in found for found, _ in parts) for parts in fields.values())
            if count:
                weight[word] = math.log(1 + len(fields) / count)
        asked = request.lower()
        scores = []
        for name, parts in fields.items():
            score = sum(weight[w] * max((points for found, points in parts if w in found), default=0)
                        for w in weight)
            base = os.path.basename(name).lower()
            stem = os.path.splitext(base)[0]
            # named outright: the file name, or a stem that is plainly one (start-here, ask_user)
            if any(re.search(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-])", asked)
                   for n in (base, stem) if "." in n or "-" in n or "_" in n):
                score += 100
            if score:
                scores.append((-score, name.count("/"), name))
        scores.sort()
        # a strong match: named, two words in the path, names or description, or a copied sentence
        sure = {name for name, parts in fields.items()
                if sum(any(w in found for found, points in parts[:3]) for w in weight) >= 2}
        sure.update(name for score, _, name in scores if score <= -100)
        # or a function or class of it is named as written
        named = {t for t in re.findall(r"[A-Za-z_]\w{3,}", request) if t.lower() not in STOPWORDS}
        for word in named:          # a name that many files define points nowhere
            files = [name for name, symbols in self.symbols.items() if word in symbols]
            if len(files) <= 2:
                sure.update(files)
        # an error message or a sentence copied from a file: look for it in the likeliest ones
        phrases = phrases_of(request)
        if phrases and scores:
            found = {}
            for _, _, name in scores[:PHRASE_FILES]:
                text = " ".join(re.findall(r"[^\W_]+", (read_source(self.root, name) or "").lower()))
                longest = next((p for p in phrases if f" {p} " in f" {text} "), None)
                if longest:
                    found[name] = longest
            # a sentence that only a few files contain says much more than a common one
            best, shared = -scores[0][0], {p: list(found.values()).count(p) for p in found.values()}
            for at, (score, depth, name) in enumerate(scores[:PHRASE_FILES]):
                if name in found:
                    bonus = best * len(found[name].split()) / 4 / shared[found[name]]
                    scores[at] = (score - bonus, depth, name)
                    sure.add(name)
            scores.sort()
        if strong:
            # documents and tests only when the request is about them
            about = re.search(r"(?i)\b(docs?|documentation|readme|tests?)\b|\.md\b", request)
            scores = [s for s in scores if s[2] in sure and (about or s[0] <= -100 or not
                      re.search(r"(^|/)(docs?|tests?)/|\.md$|(^|/)test_", s[2]))]
        # drop the long tail of weak matches
        return [name for score, _, name in scores[:limit] if score <= scores[0][0] * 0.4]

    def describe(self, name, request=""):
        wanted = set(words(request))
        symbols = self.symbols.get(name, {})
        chosen = sorted(symbols.items(), key=lambda item: (not wanted & set(words(item[0])), item[1]))[:5]
        line = name
        if name in self.lines:
            line += f" ({self.lines[name]} lines)"
        if name in self.summaries:
            line += f" - {self.summaries[name][:80]}"
        if chosen:
            line += "; " + ", ".join(f"{s}:{n}" for s, n in chosen)
        return line

    @staticmethod
    def resolve(name, kind, text, known):
        here = os.path.dirname(name)

        def first(*candidates):
            for candidate in candidates:
                candidate = os.path.normpath(candidate).replace(os.sep, "/")
                if candidate in known:
                    yield candidate
                    return

        if kind == ".py":
            for match in re.finditer(r"^[ \t]*(?:from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+([\w \t,]+|\()|"
                                     r"import[ \t]+([\w.]+(?:[ \t]*,[ \t]*[\w.]+)*))", text, re.MULTILINE):
                if match.group(3):
                    modules = [m.strip() for m in match.group(3).split(",")]
                else:
                    module = match.group(1)
                    names = [n.split()[0] for n in match.group(2).split(",") if n.strip(" \t(")]
                    modules = [module] + [f"{module.rstrip('.')}.{n}" if module.strip(".") else module + n
                                          for n in names]
                for module in modules:
                    dots = len(module) - len(module.lstrip("."))
                    path = module.lstrip(".").replace(".", "/")
                    if not path:
                        continue
                    base = here
                    for _ in range(dots - 1):
                        base = os.path.dirname(base)
                    for root in ([base] if dots else [here, ""]):
                        hit = list(first(os.path.join(root, path + ".py"),
                                         os.path.join(root, path, "__init__.py")))
                        if hit:
                            yield from hit
                            break
        elif kind in (".js", ".jsx", ".mjs", ".ts", ".tsx"):
            for match in re.finditer(r"""(?:\bfrom\s*|\brequire\s*\(\s*|\bimport\s*\(?\s*)['"](\.[^'"]*)['"]""", text):
                target = os.path.join(here, match.group(1))
                yield from first(target, *[target + e for e in (".ts", ".tsx", ".js", ".jsx", ".mjs")],
                                 os.path.join(target, "index.ts"), os.path.join(target, "index.js"))
        elif kind in (".c", ".h", ".cpp", ".hpp", ".cc"):
            for match in re.finditer(r'^[ \t]*#[ \t]*include[ \t]*"([^"]+)"', text, re.MULTILINE):
                yield from first(os.path.join(here, match.group(1)), match.group(1))

    def map(self, budget=MAP_CHARS):
        """The most used files first, with their names; the rest by folder."""
        if not self.files:
            return "(the folder is empty)"
        order = sorted(self.files, key=lambda n: (-len(self.users.get(n, ())), n.count("/"), n))
        entries, used = [], 0
        for name in order:
            line = name
            if name in self.lines:
                line += f" ({self.lines[name]} lines)"
            names = list(self.symbols.get(name, ()))
            if names:
                line += ": " + ", ".join(names[:8]) + (", ..." if len(names) > 8 else "")
            if name in self.summaries:
                line += f" - {self.summaries[name][:60]}"
            if self.users.get(name):
                line += f" [used by {len(self.users[name])}]"
            if used + len(line) + 1 > budget * 3 // 4:
                break
            entries.append(line)
            used += len(line) + 1
        rest = order[len(entries):]
        if rest:
            folders = {}
            for name in rest:
                folders.setdefault(os.path.dirname(name) or ".", []).append(os.path.basename(name))
            entries.append("More files:")
            for folder, names in sorted(folders.items()):
                line = f"{folder}/ ({len(names)}): " + ", ".join(names[:6]) + (", ..." if len(names) > 6 else "")
                if used + len(line) + 1 > budget:
                    entries.append("(more folders not listed: use search)")
                    break
                entries.append(line)
                used += len(line) + 1
        return "\n".join(entries)

    def lookup(self, query):
        """A file: its names, what it imports and who imports it. A name: where it is
        defined and where it appears."""
        query = query.strip()
        matches = [f for f in self.files if f == query] or [f for f in self.files if f.endswith("/" + query)]
        if matches:
            out = []
            for name in matches[:3]:
                symbols = ", ".join(f"{s}:{n}" for s, n in list(self.symbols.get(name, {}).items())[:60])
                out.append(f"{name}\n  about: {self.summaries.get(name, '-')}\n  defines (name:line): {symbols or '-'}\n"
                           f"  imports: {', '.join(self.imports.get(name, [])[:30]) or '-'}\n"
                           f"  used by: {', '.join(self.users.get(name, [])[:30]) or '-'}")
            return "\n".join(out)
        defined = [f"{f}:{symbols[query]}" for f, symbols in self.symbols.items() if query in symbols]
        word = re.compile(r"(?<![\w$])" + re.escape(query) + r"(?![\w$])")
        used = []
        for name in self.files:
            text = read_source(self.root, name)
            if text is None or query not in text:
                continue
            numbers = [n for n, line in enumerate(text.splitlines(), 1)
                       if word.search(line) and f"{name}:{n}" not in defined]
            if numbers:
                used.append(f"{name}: lines {', '.join(map(str, numbers[:8]))}")
        if not defined and not used:
            near = self.relevant(query)
            return (f"{query} is not a file or a name in this folder."
                    + ("\nFiles about those words:\n  " + "\n  ".join(self.describe(n, query) for n in near)
                       if near else ""))
        return (f"defined in: {', '.join(defined[:20]) or '-'}\nappears in:\n  "
                + ("\n  ".join(used[:20]) or "-"))
