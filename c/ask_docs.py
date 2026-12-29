"""coli chat's documents: read PDF, Word, Excel and PowerPoint files, and create Excel,
PowerPoint and HTML files from a short plain-text outline.

The model writes only the outline; the code here builds the file, so a small model cannot
produce a broken one. Excel needs openpyxl, PowerPoint python-pptx, reading PDF pypdf
(c/requirements-docs.txt); plain HTML needs nothing, its figures see ask_figures.py."""
import html
import importlib
import io
import os
import re

from ask_common import ToolError, tool
from ask_figures import extract_figures, put_figures

READABLE = (".pdf", ".docx", ".pptx", ".xlsx")
CREATABLE = (".xlsx", ".pptx", ".html")
MAX_INPUT = 1_000_000_000
MAX_TEXT = 200_000_000    # tens of thousands of pages: the index reads a document whole

DOC_TOOLS = [
    tool("create_document", "Create an .xlsx, .pptx or .html file from an outline. xlsx: '## Sheet name', "
         "then one row per line with cells split by |; the first row is the header; =SUM(B2:B5) works. "
         "pptx: '# Deck title', then '## Slide title' and '- point' lines. html: Markdown, styled for you; "
         "use this for any page or report. html draws fenced blocks: ```chart {\"type\":\"bar|line|pie\",\"title\":\"\",\"labels\":[],"
         "\"values\":[]} ; ```diagram with lines A -> B: label ; ```image {\"file\":\"x.pdf\",\"page\":2}.",
         ["path", "content"], path={"type": "string"}, content={"type": "string"}),
]


def need(module, package):
    try:
        return importlib.import_module(module)
    except ImportError:
        raise ToolError(f"this needs the {package} package. The user installs it once with: "
                        f"pip install {package}")


# ---- reading -----------------------------------------------------------------------------

def extract(path):
    """The text of a document, one line per paragraph or row."""
    if os.path.getsize(path) > MAX_INPUT:
        raise ToolError("the document is too large to read")
    kind = os.path.splitext(path)[1].lower()
    try:
        lines = {".pdf": read_pdf, ".docx": read_docx, ".pptx": read_pptx, ".xlsx": read_xlsx}[kind](path)
        out, size = [], 0
        for line in lines:
            out.append(line)
            size += len(line) + 1
            if size > MAX_TEXT:
                out.append("(the rest of the document was not read)")
                break
    except ToolError:
        raise
    except Exception as error:      # a damaged or locked file: whatever the library raises
        raise ToolError(f"cannot read this {kind} file: {error}")
    text = "\n".join(out)
    if not text.strip():
        raise ToolError("no text in this document (a scanned PDF has only pictures)")
    return text


def read_pdf(path):
    pypdf = need("pypdf", "pypdf")
    for number, page in enumerate(pypdf.PdfReader(path).pages, 1):
        yield f"--- page {number} ---"
        yield from (page.extract_text() or "").splitlines()


def read_docx(path):
    import xml.etree.ElementTree as ET
    import zipfile
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as archive:
        if archive.getinfo("word/document.xml").file_size > MAX_INPUT:
            raise ToolError("the document is too large to read")
        root = ET.fromstring(archive.read("word/document.xml"))
    for paragraph in root.iter(w + "p"):
        yield "".join(node.text or "" for node in paragraph.iter(w + "t"))


def read_pptx(path):
    pptx = need("pptx", "python-pptx")
    for number, slide in enumerate(pptx.Presentation(path).slides, 1):
        yield f"--- slide {number} ---"
        for shape in slide.shapes:
            if shape.has_text_frame:
                yield from (p.text for p in shape.text_frame.paragraphs if p.text)
            elif getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    yield " | ".join(cell.text for cell in row.cells)


def read_xlsx(path):
    openpyxl = need("openpyxl", "openpyxl")
    book = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        for sheet in book.worksheets:
            yield f"## {sheet.title}"
            for row in sheet.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    yield " | ".join("" if v is None else str(v) for v in row).rstrip(" |")
    finally:
        book.close()


# ---- creating ----------------------------------------------------------------------------

def sections(content):
    """(title, lines) for each '## ' block; (deck title, lines before the first block)."""
    title, head, blocks = "", [], []
    for line in str(content).replace("\r\n", "\n").split("\n"):
        if line.startswith("## "):
            blocks.append((line[3:].strip(), []))
        elif line.startswith("# ") and not blocks and not title:
            title = line[2:].strip()
        else:
            (blocks[-1][1] if blocks else head).append(line)
    return title, head, blocks


def clean(text):
    """Without the control characters XML files cannot hold."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def cell_value(text):
    text = text.strip()
    if text.startswith("="):
        # nothing that reaches out of the workbook when it is opened
        if re.search(r"(?i)hyperlink|webservice|importdata|dde|\||!'?\[|\[.*\]", text):
            return "'" + text
        return text
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", text):
        return int(text)
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})\.\d{1,10}", text):
        return float(text)
    return text or None


def build_xlsx(content):
    openpyxl = need("openpyxl", "openpyxl")
    from openpyxl.styles import Alignment, Font, PatternFill
    title, head, blocks = sections(content)
    if not blocks:
        blocks = [(title or "Sheet1", head)]
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, lines in blocks:
        rows = []
        for line in lines:
            line = clean(line).strip()
            if not line or re.fullmatch(r"\|?[\s:|-]+\|?", line):       # a Markdown table's rule
                continue
            rows.append([cell_value(c) for c in line.strip("|").split("|")])
        sheet = book.create_sheet(re.sub(r"[\[\]:*?/\\]", " ", name)[:31].strip() or "Sheet")
        for row in rows:
            sheet.append(row)
        if rows:
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F4E5F")
                cell.alignment = Alignment(vertical="center")
            sheet.freeze_panes = "A2"
            for column in sheet.columns:
                width = max(len(str(c.value)) if c.value is not None else 0 for c in column)
                sheet.column_dimensions[column[0].column_letter].width = min(60, max(10, width + 2))
    if not any(s.max_row > 1 or s["A1"].value is not None for s in book.worksheets):
        raise ToolError("the outline has no rows")
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


BULLETS_PER_SLIDE = 7


def build_pptx(content):
    pptx = need("pptx", "python-pptx")
    from pptx.util import Inches, Pt
    title, head, blocks = sections(content)
    if not blocks and not title:
        raise ToolError("the outline needs a '# Title' or '## Slide title' lines")
    deck = pptx.Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    def place(shape, left, top, width, height):
        shape.left, shape.top, shape.width, shape.height = (Inches(v) for v in (left, top, width, height))

    if title:
        slide = deck.slides.add_slide(deck.slide_layouts[0])
        place(slide.shapes.title, 1, 2.2, 11.33, 1.8)
        slide.shapes.title.text = clean(title)
        place(slide.placeholders[1], 1, 4.3, 11.33, 1.4)
        slide.placeholders[1].text = clean(" ".join(l.strip() for l in head if l.strip()))
    for name, lines in blocks:
        points = []
        for line in lines:
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip())
            text = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", line).replace("**", "").strip()
            points.append((1 if indent >= 2 else 0, clean(text)))
        for start in range(0, max(1, len(points)), BULLETS_PER_SLIDE):
            part = points[start:start + BULLETS_PER_SLIDE]
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            place(slide.shapes.title, 0.7, 0.4, 11.93, 1.2)
            slide.shapes.title.text = clean(name) + (" (continued)" if start else "")
            body = slide.placeholders[1]
            place(body, 0.7, 1.8, 11.93, 5.1)
            body.text_frame.word_wrap = True
            long = sum(len(t) for _, t in part) > 450
            for number, (level, text) in enumerate(part):
                paragraph = body.text_frame.paragraphs[0] if number == 0 else body.text_frame.add_paragraph()
                paragraph.text, paragraph.level = text, level
                paragraph.font.size = Pt(18 if long else 24 - 4 * level)
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def inline(text):
    """Markdown's `code`, **bold**, *italic* and links, on escaped text. No raw HTML passes."""
    codes = []

    def keep(match):
        codes.append(f"<code>{match.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`]+)`", keep, html.escape(clean(text), quote=True))

    def link(match):
        label, url = match.group(1), match.group(2)
        if re.match(r"(?i)(?!https?:|mailto:)[a-z][a-z0-9+.-]*:", url):
            return label
        return f'<a href="{url}">{label}</a>'

    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?!\s)([^*]+?)\*", r"<em>\1</em>", text)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m.group(1))], text)


STYLE = """
:root{--bg:#f3f5f8;--paper:#fff;--ink:#1f2933;--soft:#5f6c7b;--line:#e3e8ee;--accent:#2563eb;--tint:#eef4ff;--code:#f6f8fa}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.7 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:52rem;margin:2.5rem auto;padding:2.5rem 3rem;background:var(--paper);border:1px solid var(--line);
border-radius:14px;box-shadow:0 10px 30px rgba(15,23,42,.07)}
h1,h2,h3{line-height:1.25;letter-spacing:-.01em}
h1{font-size:2.1rem;margin:0 0 1.5rem;padding-bottom:.8rem;border-bottom:4px solid var(--accent)}
h2{font-size:1.4rem;margin:2.4rem 0 .8rem;padding-left:.7rem;border-left:4px solid var(--accent)}
h3{font-size:1.12rem;margin:1.6rem 0 .5rem}
a{color:var(--accent);text-underline-offset:3px}
li{margin:.3rem 0}li::marker{color:var(--accent)}
table{border-collapse:collapse;width:100%;margin:1.2rem 0}
th,td{border-bottom:1px solid var(--line);padding:.6rem .9rem;text-align:left}
th{background:var(--tint);font-weight:600}tr:nth-child(even) td{background:var(--code)}
pre{background:var(--code);border:1px solid var(--line);border-radius:10px;padding:1rem;overflow-x:auto;font-size:.875rem}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:var(--code);padding:.1em .35em;border-radius:5px}
pre code{padding:0;background:none}
blockquote{margin:1.2rem 0;padding:.6rem 1.2rem;background:var(--tint);border-left:4px solid var(--accent);border-radius:0 8px 8px 0;color:var(--soft)}
hr{border:0;border-top:1px solid var(--line);margin:2rem 0}img{max-width:100%}
figure{margin:1.6rem 0;text-align:center}figure img{background:#fff;border-radius:10px;border:1px solid var(--line)}
figcaption{color:var(--soft);font-size:.9rem;margin-top:.4rem}
@media(prefers-color-scheme:dark){:root{--bg:#0f141a;--paper:#171e27;--ink:#e5eaf0;--soft:#9aa7b6;--line:#2a3441;--accent:#6ea8fe;--tint:#1d2a40;--code:#11171f}}
@media(max-width:640px){main{margin:0;padding:1.5rem 1.1rem;border:0;border-radius:0}table{display:block;overflow-x:auto}}
@media print{body{background:#fff}main{box-shadow:none;border:0;margin:0;max-width:none}}
"""


def library_markdown(content):
    """(html, extra css) from markdown-it-py, with Pygments colouring code when it is there;
    None without the library. Raw HTML in the text is shown, not used."""
    try:
        from markdown_it import MarkdownIt
    except ImportError:
        return None
    css = ""
    try:
        from pygments import highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import get_lexer_by_name
        from pygments.util import ClassNotFound
    except ImportError:
        colour = None
    else:
        light = HtmlFormatter(style="friendly", nowrap=True)

        def colour(code, language, attrs):
            try:
                return highlight(code, get_lexer_by_name(language), light) if language else ""
            except ClassNotFound:
                return ""

        def rules(formatter):                   # the colours only, not Pygments' own boxes
            return "\n".join(r for r in formatter.get_style_defs("pre code").splitlines()
                             if r.startswith("pre code ."))

        css = "\n" + rules(light) + "\n@media(prefers-color-scheme:dark){\n" \
            + rules(HtmlFormatter(style="monokai")) + "\n}\n"
    renderer = MarkdownIt("commonmark", {"html": False, "highlight": colour}).enable(["table", "strikethrough"])
    return renderer.render(clean(str(content))).rstrip(), css


def markdown(content):
    out, lists, paragraph, rows, code = [], [], [], [], None

    def close_paragraph():
        if paragraph:
            out.append(f"<p>{inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    def close_lists(depth=0):
        while len(lists) > depth:
            out.append(f"</li></{lists.pop()}>")

    def close_table():
        if rows:
            out.append("<table>")
            for number, cells in enumerate(rows):
                tag = "th" if number == 0 else "td"
                out.append("<tr>" + "".join(f"<{tag}>{inline(c.strip())}</{tag}>" for c in cells) + "</tr>")
            out.append("</table>")
            rows.clear()

    def close():
        close_paragraph()
        close_lists()
        close_table()

    for line in str(content).replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if code is not None:
            if stripped.startswith("```"):
                out.append(f"<pre><code>{html.escape(clean(chr(10).join(code)))}</code></pre>")
                code = None
            else:
                code.append(line)
            continue
        heading = re.match(r"(#{1,6})\s+(.*)", stripped)
        item = re.match(r"(\s*)([-*+]|\d+\.)\s+(.*)", line)
        if stripped.startswith("```"):
            close()
            code = []
        elif stripped.startswith("|"):
            close_paragraph()
            close_lists()
            if not re.fullmatch(r"[\s:|-]+", stripped):
                rows.append(stripped.strip("|").split("|"))
        elif not stripped:
            close()
        elif heading:
            close()
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
        elif re.fullmatch(r"-{3,}|\*{3,}", stripped):
            close()
            out.append("<hr>")
        elif item:
            close_paragraph()
            close_table()
            depth = min(len(item.group(1)) // 2 + 1, len(lists) + 1)
            kind = "ol" if item.group(2)[0].isdigit() else "ul"
            if depth > len(lists):
                out.append(f"<{kind}><li>")
                lists.append(kind)
            else:
                close_lists(depth)
                out.append("</li><li>")
            out.append(inline(item.group(3)))
        elif stripped.startswith(">"):
            close()
            out.append(f"<blockquote>{inline(stripped.lstrip('> '))}</blockquote>")
        else:
            close_lists()
            close_table()
            paragraph.append(stripped)
    if code is not None:
        out.append(f"<pre><code>{html.escape(clean(chr(10).join(code)))}</code></pre>")
    close()
    return "\n".join(out)


def page(title, body, extra="", guard=True):
    """A whole styled page around body. guard: opened from disk it loads and runs nothing."""
    policy = ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
              'style-src \'unsafe-inline\'; img-src data:">\n') if guard else ""
    return ('<!doctype html>\n<html>\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n' + policy +
            f"<title>{title}</title>\n<style>{STYLE}{extra}</style>\n</head>\n<body>\n<main>\n{body}\n</main>\n</body>\n</html>\n")


def build_html(content, template="", resolve=None):
    content, figures = extract_figures(content, resolve)
    heading = re.search(r"(?m)^#\s+(.+)$", str(content))
    title = html.escape(clean(heading.group(1).strip())) if heading else "Document"
    body, extra = library_markdown(content) or (markdown(content), "")
    body = put_figures(body, figures)
    if "{{content}}" in template:            # the folder's own page design
        return template.replace("{{title}}", title).replace("{{content}}", body).encode("utf-8")
    return page(title, body, extra).encode("utf-8")


def styled(content):
    """HTML the model wrote itself, given the stylesheet when it brings none; Markdown saved
    as .html becomes a page."""
    if re.search(r"(?i)<style|\sstyle\s*=|rel\s*=\s*[\"']?stylesheet", content):
        return content
    if not re.search(r"<[a-zA-Z!]", content):
        return build_html(content).decode("utf-8")
    sheet = f"<style>{STYLE}</style>\n"
    for tag in (r"(?i)</head>", r"(?i)<body[^>]*>"):
        found = re.search(tag, content)
        if found:
            at = found.start() if "/" in tag else found.start()
            return content[:at] + sheet + content[at:]
    if re.search(r"(?i)<html|<!doctype", content):
        return content + sheet
    heading = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", content)
    title = re.sub(r"<[^>]+>", "", heading.group(1)).strip() if heading else "Document"
    return page(title, content, guard=False)       # it may need its own script


def build(path, content, template="", resolve=None):
    kind = os.path.splitext(path)[1].lower()
    if kind not in CREATABLE:
        raise ToolError("create_document makes .xlsx, .pptx and .html files; use write_file for others")
    if kind == ".html":
        return build_html(content, template, resolve)
    return {".xlsx": build_xlsx, ".pptx": build_pptx}[kind](content)
