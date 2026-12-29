# Document and code tools

`coli_docs.py` reads PDF, Word, Excel, PowerPoint, C, C++, Python, JavaScript, HTML, CSS,
Markdown and text, and writes `.md .txt .html .docx .xlsx .pptx .pdf`.

```sh
pip3 install --user --break-system-packages openpyxl python-pptx python-docx pypdf markdown-it-py pygments weasyprint

python3 tools/coli_docs.py map ~/project                      # functions, headings, sheets
python3 tools/coli_docs.py context ~/project "how is X read?" # the passages that matter
python3 tools/coli_docs.py ask ~/project "how is X read?"     # needs `coli serve`
python3 tools/coli_docs.py convert report.pdf report.docx
python3 tools/coli_docs.py convert notes.md notes.pdf
```

`--tokens` sets how much material the model reads (6000 by default). More is slower.

Optional: `ocrmypdf` reads scanned PDFs, LibreOffice reads old `.doc` files.

A converted file keeps the text, headings, lists and tables, not the original layout.

## invoices.py

An example pipeline: supplier, number, date and total of every PDF in a folder, into
`invoices.xlsx` in the current folder. Needs `coli serve`: `python3 tools/invoices.py FOLDER`.
