import json, pathlib, re, sys, urllib.request
import openpyxl, pypdf

URL = "http://127.0.0.1:8000/v1"                      # coli serve
MODEL = json.load(urllib.request.urlopen(URL + "/models"))["data"][0]["id"]
FIELDS = ["supplier", "number", "date", "total"]

def ask(text):
    body = {"model": MODEL, "temperature": 0, "max_tokens": 200, "messages": [
        {"role": "system", "content": "Reply with one JSON object with the keys "
         + ", ".join(FIELDS) + ". Use null for what is not there. No other text."},
        {"role": "user", "content": text[:6000]}]}
    request = urllib.request.Request(URL + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=1800) as reply:
        return json.load(reply)["choices"][0]["message"]["content"]

book = openpyxl.Workbook()
book.active.append(["file", *FIELDS, "problem"])
for pdf in sorted(pathlib.Path(sys.argv[1]).glob("*.pdf")):
    print(pdf.name, flush=True)
    try:
        text = pypdf.PdfReader(pdf).pages[0].extract_text() or ""             # input
        if not text.strip():
            raise ValueError("no text: a scan, needs OCR")
        found = json.loads(re.search(r"\{.*\}", ask(text), re.S).group())     # model
        row = [str(found.get(k) or "") for k in FIELDS]
        missing = [k for k, v in zip(FIELDS, row) if v and v not in text]     # check
        problem = "not found in the PDF: " + ", ".join(missing) if missing else ""
    except Exception as error:
        row, problem = [""] * len(FIELDS), str(error)
    book.active.append([pdf.name, *row, problem])
    for cell in book.active[book.active.max_row]:
        cell.data_type = "s"                                                  # never a formula
    book.save("invoices.xlsx")                                                # output
