"""Documents larger than the context (doc_fit): which passages are sent, and what is left alone."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import doc_fit  # noqa: E402


def body(marker="[Pagina {n}]", pages=40, secret_page=31):
    out = []
    for n in range(1, pages + 1):
        text = f"This page number {n} talks about routine matters of the project. " * 20
        if n == secret_page:
            text += "\nThe calibration constant of the gripper is 4471."
        out.append(marker.format(n=n) + "\n" + text if marker else text)
    return ("\n\n" if marker else "\f").join(out)   # pdftotext: a form feed between pages


def web(question, *documents):
    blocks = [f'Attached document "{name}" (3 pages):\n\n{text}' for name, text in documents]
    return "\n\n---\n\n".join(blocks) + "\n\n---\n\n" + question


class SplitDocuments(unittest.TestCase):
    def test_the_chat_pages_shape_keeps_rules_inside_a_document(self):
        text = web("What is it?", ("a.pdf", "one\n\n---\n\ntwo"), ("b.txt", "three"))
        documents, question = doc_fit.split_documents(text)
        self.assertEqual(documents, [("a.pdf", "one\n\n---\n\ntwo"), ("b.txt", "three")])
        self.assertEqual(question, "What is it?")

    def test_coli_chats_shape(self):
        documents, question = doc_fit.split_documents("[file a.txt]\nhello\n[end of a.txt]\n\nWhat is it?")
        self.assertEqual(documents, [("a.txt", "hello")])
        self.assertEqual(question, "What is it?")

    def test_a_message_that_only_quotes_the_header_is_not_a_document(self):
        text = 'The page writes\nAttached document "x":\n\nahead of the text, why?'
        self.assertEqual(doc_fit.split_documents(text), ([], text))


class Passages(unittest.TestCase):
    def test_the_page_with_the_answer_is_sent_with_its_number(self):
        for marker in ("[Pagina {n}]", ""):
            text = body(marker)
            found, sent, total = doc_fit.passages([("m.pdf", text)], "What is the calibration constant?", 6000)
            self.assertIn("4471", found)
            self.assertIn('[Document "m.pdf", page 31]', found)
            self.assertLess(sent, total)
            self.assertLessEqual(len(found), 6000)

    def test_a_named_page_is_sent(self):
        found, _, _ = doc_fit.passages([("m.pdf", body())], "summarize page 17", 5000)
        self.assertIn("page 17]", found)

    def test_a_general_question_samples_the_whole_document(self):
        found, sent, _ = doc_fit.passages([("m.pdf", body())], "riassumi", 12000)
        self.assertIn("page 1]", found)
        self.assertGreater(sent, 3)
        self.assertTrue(any(f"page {n}]" in found for n in range(20, 41)))

    def test_text_without_spaces_is_still_searched(self):
        text = "\n".join(["今天天气很好，我们去公园散步。" * 20] * 30 + ["夹爪的校准常数是4471。"])
        found, _, _ = doc_fit.passages([("z.txt", text)], "校准常数是多少", 1500)
        self.assertIn("4471", found)


class FitText(unittest.TestCase):
    def test_a_document_that_fits_goes_whole(self):
        block = "[file a.txt]\nshort\n[end of a.txt]"
        self.assertEqual(doc_fit.fit_text(block, "what?", 4096, 512), (block + "\n\nwhat?", None))

    def test_a_large_one_goes_as_passages(self):
        block = "[file m.pdf]\n" + body() + "\n[end of m.pdf]"
        text, sent = doc_fit.fit_text(block, "calibration constant of the gripper?", 4096, 512)
        self.assertIn("4471", text)
        self.assertTrue(text.endswith("calibration constant of the gripper?"))
        self.assertLess(len(text) * doc_fit.DEFAULT_RATIO, 4096 - 512)
        self.assertLess(sent["sent"], sent["total"])


if __name__ == "__main__":
    unittest.main()
