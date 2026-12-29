"""Charts, diagrams and pictures in coli chat's HTML pages.

The model writes a short fenced block; the code here draws it, so a small model never writes
drawing code. Charts need matplotlib, diagrams the Graphviz `dot` program, pictures taken
from a PDF pypdf and Pillow. Everything ends up inside the page: it opens offline."""
import base64
import html
import io
import json
import math
import os
import re
import shutil
import subprocess

from ask_common import ToolError

BLOCK = re.compile(r"(?ms)^[ \t]*```(chart|diagram|image)[ \t]*\n(.*?)^[ \t]*```[ \t]*$")
MARK = "COLIBRIFIGURE"
MAX_LABELS, MAX_SERIES, MAX_EDGES, MAX_FIGURES = 50, 8, 60, 20
MAX_PICTURE = 8_000_000
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp"}


def options(body, kind):
    try:
        spec = json.loads(body)
    except ValueError as error:
        raise ToolError(f"the {kind} block is not valid JSON ({error})")
    if not isinstance(spec, dict):
        raise ToolError(f"the {kind} block must be a JSON object")
    return spec


def figure(inner, caption):
    under = f"<figcaption>{html.escape(str(caption))}</figcaption>" if caption else ""
    return f"<figure>{inner}{under}</figure>"


def data_image(kind, data, alt):
    return (f'<img alt="{html.escape(str(alt))}" src="data:{kind};base64,'
            f'{base64.b64encode(data).decode("ascii")}">')


# -- charts --

def chart(body):
    spec = options(body, "chart")
    kind, title = str(spec.get("type", "bar")).lower(), str(spec.get("title", ""))
    if kind not in ("bar", "line", "pie"):
        raise ToolError("chart type must be bar, line or pie")
    labels = spec.get("labels")
    if not isinstance(labels, list) or not 0 < len(labels) <= MAX_LABELS:
        raise ToolError(f"chart needs 'labels', a list of 1 to {MAX_LABELS}")
    series = spec.get("series") or [{"name": "", "values": spec.get("values")}]
    if not isinstance(series, list) or len(series) > MAX_SERIES or (kind == "pie" and len(series) != 1):
        raise ToolError(f"chart takes up to {MAX_SERIES} series, a pie exactly one")
    for one in series:
        values = one.get("values") if isinstance(one, dict) else None
        if (not isinstance(values, list) or len(values) != len(labels) or not all(
                type(v) in (int, float) and math.isfinite(v) for v in values)):
            raise ToolError("each series needs 'values': one number for every label")
    if kind == "pie" and (min(series[0]["values"]) < 0 or not sum(series[0]["values"])):
        raise ToolError("a pie needs numbers that are not negative and not all zero")
    try:
        from matplotlib import rc_context
        from matplotlib.figure import Figure
    except ImportError:
        raise ToolError("charts need matplotlib: the user installs it once with pip install matplotlib")
    plain = lambda value: str(value)[:80].replace("$", r"\$")   # no maths markup from text
    names = [plain(v) for v in labels]
    with rc_context({"svg.fonttype": "path", "svg.hashsalt": title + body}):
        drawing = Figure(figsize=(8, 4.5), layout="constrained")
        axes = drawing.subplots()
        at = range(len(names))
        if kind == "pie":
            axes.pie(series[0]["values"], labels=names, autopct="%1.0f%%")
        else:
            width = 0.8 / len(series)
            for number, one in enumerate(series):
                label = plain(one.get("name", "")) or None
                if kind == "bar":
                    axes.bar([x - 0.4 + width * (number + 0.5) for x in at], one["values"], width, label=label)
                else:
                    axes.plot(list(at), one["values"], marker="o", label=label)
            long = sum(map(len, names)) > 60
            axes.set_xticks(list(at), names, rotation=30 if long else 0, ha="right" if long else "center")
            axes.grid(axis="y", alpha=0.3)
            axes.spines[["top", "right"]].set_visible(False)
            if any(one.get("name") for one in series):
                axes.legend()
            if spec.get("y"):
                axes.set_ylabel(plain(spec["y"]))
        if title:
            axes.set_title(plain(title))
        out = io.BytesIO()
        drawing.savefig(out, format="svg", metadata={"Date": None})
    return figure(data_image("image/svg+xml", out.getvalue(), title or "chart"), spec.get("caption"))


# -- diagrams --

def quoted(text):
    return '"' + str(text).strip()[:80].replace("\\", "\\\\").replace('"', '\\"') + '"'


def diagram(body):
    """Lines of 'A -> B' or 'A -> B: label'. The DOT is written here, so the text cannot ask
    Graphviz to read files or add links."""
    edges, direction = [], "LR"
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.lower() in ("top-down", "left-right"):
            direction = "TB" if line.lower() == "top-down" else "LR"
            continue
        arrow = line.split("->")
        if len(arrow) < 2:
            raise ToolError("each diagram line is 'A -> B' or 'A -> B: label'")
        last, _, label = arrow[-1].partition(":")
        nodes = [a.strip() for a in arrow[:-1]] + [last.strip()]
        if not all(nodes):
            raise ToolError("a diagram arrow has an empty end")
        for number in range(len(nodes) - 1):
            text = f" [label={quoted(label)}]" if label.strip() and number == len(nodes) - 2 else ""
            edges.append(f"{quoted(nodes[number])} -> {quoted(nodes[number + 1])}{text};")
    if not 0 < len(edges) <= MAX_EDGES:
        raise ToolError(f"a diagram takes 1 to {MAX_EDGES} arrows")
    dot = shutil.which("dot")
    if not dot:
        raise ToolError("diagrams need Graphviz: the user installs it once (Ubuntu: sudo apt install graphviz)")
    source = ("digraph{rankdir=" + direction + ";bgcolor=white;node[shape=box,style=\"rounded,filled\","
              "fillcolor=\"#eef4ff\",color=\"#2563eb\",fontname=\"Helvetica\"];"
              "edge[color=\"#5f6c7b\",fontname=\"Helvetica\",fontsize=11];" + "".join(edges) + "}")
    try:
        done = subprocess.run([dot, "-Tsvg"], input=source.encode("utf-8"), capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ToolError(f"Graphviz did not run: {error}")
    if done.returncode:
        raise ToolError("Graphviz: " + done.stderr.decode("utf-8", "replace")[:300])
    return figure(data_image("image/svg+xml", done.stdout, "diagram"), "")


# -- pictures --

def picture(body, resolve):
    """{"file": "a.png"} or {"file": "report.pdf", "page": 3, "number": 1}"""
    spec = options(body, "image")
    path = resolve(spec.get("file"))
    name = str(spec.get("file"))
    if not os.path.isfile(path):
        raise ToolError(f"there is no file {name}")
    kind = os.path.splitext(path)[1].lower()
    if kind in PICTURES:
        if os.path.getsize(path) > MAX_PICTURE:
            raise ToolError(f"{name} is too large to put in a page")
        with open(path, "rb") as f:
            data, mime = f.read(), PICTURES[kind]
    elif kind == ".pdf":
        data, mime = pdf_picture(path, spec.get("page", 1), spec.get("number", 1))
    else:
        raise ToolError("an image block takes a png, jpg, gif, webp or pdf file")
    return figure(data_image(mime, data, spec.get("caption") or name), spec.get("caption"))


def pdf_picture(path, page, number):
    try:
        from pypdf import PdfReader
        import PIL  # noqa: F401  pypdf needs it to hand pictures over
    except ImportError:
        raise ToolError("pictures from a PDF need: pip install pypdf Pillow")
    if type(page) is not int or type(number) is not int or page < 1 or number < 1:
        raise ToolError("'page' and 'number' are whole numbers from 1")
    try:
        found = PdfReader(path).pages[page - 1].images
        if number > len(found):
            raise ToolError(f"page {page} has {len(found)} stored pictures (drawn graphics do not count)")
        image = found[number - 1].image
        if image.mode not in ("RGB", "RGBA", "L"):
            image = image.convert("RGB")
        image.thumbnail((1600, 1600))
        out = io.BytesIO()
        image.save(out, format="PNG")
    except ToolError:
        raise
    except Exception as error:      # a damaged file, or a picture format it cannot decode
        raise ToolError(f"cannot take that picture: {error}")
    return out.getvalue(), "image/png"


def extract_figures(content, resolve):
    """The text with each block replaced by a mark, and the HTML for each mark."""
    made = []

    def draw(match):
        if len(made) == MAX_FIGURES:
            raise ToolError(f"a page takes up to {MAX_FIGURES} figures")
        kind, body = match.group(1), match.group(2)
        if kind == "image":
            if resolve is None:
                raise ToolError("pictures cannot be added here")
            made.append(picture(body, resolve))
        else:
            made.append({"chart": chart, "diagram": diagram}[kind](body))
        return f"\n{MARK}{len(made) - 1}X\n"

    return BLOCK.sub(draw, str(content).replace("\r\n", "\n")), made


def put_figures(body, made):
    for number, drawn in enumerate(made):
        mark = f"{MARK}{number}X"
        body = body.replace(f"<p>{mark}</p>", drawn).replace(mark, drawn)
    return body
