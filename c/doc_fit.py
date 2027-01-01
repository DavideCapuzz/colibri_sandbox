"""Documents larger than the context: send the passages about the question.

A client puts a document's whole text in a user message, in one of two shapes: the chat
page and the terminal interface write `Attached document "name" (N pages):`, `coli chat`
writes `[file name] ... [end of name]`. While the text fits, it is left alone. When it
does not, the gateway (on `context_compaction`) and `coli chat`'s private engine replace
it with the passages that match the question, picked again for every question, and say
how many parts of how many were sent.

Pure Python, no dependencies: the passages are ranked by the words they share with the
question (BM25), not by meaning.
"""
import math
import re

DOC_TOKENS = 6000        # most tokens of passages: more is minutes of reading on a slow machine
PIECE_CHARS = 1800       # a passage
DEFAULT_RATIO = 0.35     # tokens a character, before the server has measured a prompt

_FILE = re.compile(r"^\[file ([^\n]+)\]\n(.*?)\n\[end of \1\]", re.M | re.S)
_ATTACHED = re.compile(r'^(?:Attached document|Documento allegato) "([^\n]+?)"(?: \(\d+ [^\n()]+\))?:\n\n', re.M)
_BETWEEN = "\n\n---\n\n"
_PAGE = re.compile(r"^\[(?:Pagina|Page|Diapositiva|Slide) (\d+)[\]:]")
_ASKED_PAGE = re.compile(r"\b(?:page|pagina|slide|diapositiva|seite|p\.)\s*(\d+)", re.I)
_WORD = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_STOP = frozenset(
    "the and for are was with what which who how why when where does did can this that these those from "
    "about you your please tell all read file files document documents che chi come cosa dove quando "
    "quale sono del della dei delle per con non una uno nel nella questo questa".split())

INTRO = ("The attached documents are too large to send whole. Below are only {sent} of their {total} "
         "parts, picked for this question. You have not read the rest: say so if asked, or if the "
         "answer may be there.")


def split_documents(text):
    """([(name, body)], what the user wrote besides them); no documents: ([], text)."""
    found = _FILE.findall(text)
    if found:
        return [(name, body) for name, body in found], _FILE.sub("", text).strip()
    heads = list(_ATTACHED.finditer(text))
    # the first header opens the message (only a client's own "[...]" notice before it),
    # so a message that merely quotes the line is left as it is
    before = text[:heads[0].start()].strip() if heads else ""
    if not heads or (before and not (before.startswith("[") and before.endswith("]"))):
        return [], text
    documents, question = [], ""
    for i, head in enumerate(heads):
        if i + 1 < len(heads):
            body = text[head.end():heads[i + 1].start()]
            body = body[:-len(_BETWEEN)] if body.endswith(_BETWEEN) else body
        else:
            body = text[head.end():]
            if _BETWEEN in body:                      # the question follows the last one
                body, question = body.rsplit(_BETWEEN, 1)
        documents.append((head.group(1), body))
    return documents, "\n\n".join(p for p in (before, question.strip()) if p)


def pieces(body, size=PIECE_CHARS):
    """[(where, text)]: the body cut at lines, and at pages and slides when it marks them
    (the extractor's "[Pagina 3]" lines, or the form feeds pdftotext writes)."""
    paged = "\f" in body
    out, current, where, began = [], [], "page 1" if paged else "", ""
    length = 0

    def push():
        nonlocal length
        joined = "".join(current).strip()
        if joined:
            out.append((began, joined))
        current.clear()
        length = 0

    def add(line):
        nonlocal began, length
        while len(line) > size:
            push()
            out.append((where, line[:size]))
            line = line[size:]
        if length + len(line) > size:
            push()
        if not current:
            began = where
        current.append(line)
        length += len(line)

    for number, page in enumerate(body.split("\f"), 1):
        if paged:
            if length > size // 2:
                push()
            where = f"page {number}"
        for line in page.splitlines(keepends=True):
            mark = _PAGE.match(line)
            if mark:
                if length > size // 2:
                    push()
                kind = "slide" if line.startswith(("[Diapositiva", "[Slide")) else "page"
                where = f"{kind} {mark.group(1)}"
            add(line)
    push()
    return out


def words(text):
    out = []
    for word in _WORD.findall(text.lower()):
        if _CJK.search(word):                          # no spaces to split on: pairs of characters
            out += [word[i:i + 2] for i in range(max(1, len(word) - 1))]
        elif len(word) > 2 or word.isdigit():
            out.append(word)
    return out


def passages(documents, question, room):
    """(the passages of `documents` for `question` in at most `room` characters,
    how many parts were picked, how many there are)."""
    size = max(300, min(PIECE_CHARS, room // 4))
    parts = [(d, where, text) for d, (_, body) in enumerate(documents)
             for where, text in pieces(body, size)]
    if not parts:
        return "", 0, 0
    counts = [words(text) for _, _, text in parts]
    average = sum(map(len, counts)) / len(counts) or 1
    asked = [w for w in dict.fromkeys(words(question)) if w not in _STOP]
    score = [0.0] * len(parts)
    for word in asked:
        hits = [(i, c.count(word)) for i, c in enumerate(counts)]
        hits = [(i, n) for i, n in hits if n]
        if not hits:
            continue
        idf = math.log(1 + (len(parts) - len(hits) + 0.5) / (len(hits) + 0.5))
        for i, n in hits:
            score[i] += idf * n * 2.5 / (n + 1.5 * (0.25 + 0.75 * len(counts[i]) / average))

    picked, used = set(), 0

    def header(i):
        d, where, _ = parts[i]
        return f'[Document "{documents[d][0]}"' + (f", {where}" if where else "") + "]\n"

    def take(i):
        nonlocal used
        cost = len(header(i)) + len(parts[i][2]) + 2
        if i not in picked and used + cost <= room:
            picked.add(i)
            used += cost

    pages = set(_ASKED_PAGE.findall(question))
    for i, (_, where, _) in enumerate(parts):           # the pages the question names
        if where and where.split()[-1] in pages:
            take(i)
    for d in range(len(documents)):                     # how each document begins
        first = next((i for i, part in enumerate(parts) if part[0] == d), None)
        if first is not None and used < room // 3:
            take(first)
    for i in sorted((i for i in range(len(parts)) if score[i] > 0), key=lambda i: -score[i]):
        take(i)
    if used < room * 0.7:                               # a general question: samples from all over
        step = max(1, math.ceil(len(parts) * (size + 80) / room))
        for i in list(range(0, len(parts), step)) + list(range(len(parts))):
            take(i)
    if not picked:
        return header(0) + parts[0][2][:max(0, room - len(header(0)))], 1, len(parts)
    return "\n\n".join(header(i) + parts[i][2] for i in sorted(picked)), len(picked), len(parts)


def _text_of(message):
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p["text"] for p in content if isinstance(p, dict)
                       and p.get("type") in ("text", "input_text") and isinstance(p.get("text"), str))
    return ""


def _with_text(message, text):
    content = message.get("content")
    if isinstance(content, list):
        others = [p for p in content if not (isinstance(p, dict) and p.get("type") in ("text", "input_text"))]
        return dict(message, content=[{"type": "text", "text": text}] + others)
    return dict(message, content=text)


class Documents:
    """The documents a conversation carries in its user messages.

    `stripped` is the conversation with each one replaced by its name; `place` writes the
    passages for the latest question into the last user message of a view of it. Earlier
    turns keep the same short text from one question to the next, so the engine's saved
    state stays good up to the turn before."""

    def __init__(self, conversation):
        self.stripped, self.documents, self.questions = [], [], []
        seen = set()
        self.chars = 0
        for message in conversation:
            if not isinstance(message, dict) or message.get("role") != "user":
                self.stripped.append(message)
                continue
            documents, question = split_documents(_text_of(message))
            self.questions.append(question)
            if documents:
                for name, body in documents:
                    self.chars += len(body)
                    if (name, body) not in seen:
                        seen.add((name, body))
                        self.documents.append((name, body))
                names = ", ".join(f'"{name}"' for name, _ in documents)
                message = _with_text(message, f"(Attached: {names})\n\n{question}".rstrip())
            self.stripped.append(message)

    def __bool__(self):
        return bool(self.documents)

    def place(self, view, room):
        """(view with the passages in its last user message, what was sent)."""
        for i in range(len(view) - 1, -1, -1):
            if view[i].get("role") == "user":
                break
        else:
            return view, None
        question = self.questions[-1] if self.questions else ""
        # "and the second one?" is about the question before it too
        found, sent, total = passages(self.documents, " ".join(self.questions[-2:]), room)
        names = [name for name, _ in self.documents]
        listed = ", ".join(f'"{name}"' for name in names)
        own = question if question else f"Read the attached documents ({listed}) and say what they are about."
        text = f"{INTRO.format(sent=sent, total=total)}\n\n{found}{_BETWEEN}{own}"
        view = list(view)
        view[i] = _with_text(view[i], text)
        return view, {"names": names, "sent": sent, "total": total}


def room_chars(limit, ratio, other_tokens, answer_tokens):
    """The characters of passages a context of `limit` tokens has room for."""
    free = limit - min(answer_tokens, limit // 4) - other_tokens - 200
    tokens = max(150, min(DOC_TOKENS, int(free * 0.7)))
    return int(tokens / ratio)


def fit_text(documents_text, message, limit, answer_tokens, ratio=DEFAULT_RATIO):
    """For a client that talks to an engine directly: the one message to send, whole when it
    fits, else with the passages; and what was sent (None when whole)."""
    whole = documents_text + "\n\n" + message
    if len(whole) * ratio + min(answer_tokens, limit // 4) + 200 <= limit:
        return whole, None
    documents = Documents([{"role": "user", "content": whole}])
    if not documents:
        return whole, None
    room = room_chars(limit, ratio, int(len(message) * ratio), answer_tokens)
    view, report = documents.place(documents.stripped, room)
    return view[0]["content"], report
