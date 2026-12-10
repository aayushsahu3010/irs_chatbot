import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from disaster_app.answers import answer, fuse, validate_selection
from disaster_app.ingestion import Block, blocks, chunks, validate
from disaster_app.language import language, normalize, variants


class LanguageTests(unittest.TestCase):
    def test_three_modes_and_expansion(self):
        self.assertEqual(language("baadh se kaise bache"), "hinglish")
        self.assertEqual(language("Flood राहत"), "hi")
        self.assertEqual(language("baadh", "en"), "en")
        self.assertIn("flood", variants("baadh in २०२५")[1])
        self.assertEqual(normalize("  आदेश  १२३ "), "आदेश 123")


class IngestionTests(unittest.TestCase):
    def test_csv_keeps_unit_and_row(self):
        row = next(blocks("report.csv", b"District,Damage (hectares)\nRaipur,32\n"))
        self.assertEqual(row.kind, "table")
        self.assertIn("Damage (hectares): 32", row.text)

    def test_docx_heading_anchor(self):
        payload = io.BytesIO()
        with ZipFile(payload, "w") as document:
            document.writestr("word/document.xml", """
              <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                <w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
                  <w:r><w:t>Flood response</w:t></w:r></w:p>
                  <w:p><w:r><w:t>Review notices annually.</w:t></w:r></w:p>
                </w:body>
              </w:document>
            """)
        self.assertEqual(list(blocks("policy.docx", payload.getvalue()))[1].section,
                         "Flood response / block 2")

    def test_chunks_keep_page_and_validate_signature(self):
        items = list(chunks([Block("word " * 600, page=7)]))
        self.assertEqual([block.page for block in items], [7, 7, 7])
        with self.assertRaises(ValueError):
            validate("forged.pdf", b"not a PDF")

    def test_scanned_page_uses_ocr_adapter(self):
        from PIL import Image

        with Image.new("RGB", (64, 64), "white") as picture, io.BytesIO() as output:
            picture.save(output, format="PDF")
            with patch("disaster_app.ingestion.ocr_page", return_value="Reviewed synthetic page text.") as ocr:
                pages = list(blocks("scan.pdf", output.getvalue(), "configured-ocr"))
        self.assertEqual(pages, [Block("Reviewed synthetic page text.", page=1)])
        ocr.assert_called_once()

    def test_excel_preserves_sheet_and_unit(self):
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active.title = "Rainfall"
        workbook.active.append(["District", "Rain (mm)"])
        workbook.active.append(["Test district", 45])
        with io.BytesIO() as output:
            workbook.save(output)
            rows = list(blocks("rain.xlsx", output.getvalue()))
        workbook.close()
        self.assertEqual(rows, [Block("Row 2 | District: Test district | Rain (mm): 45",
                                      section="Rainfall", kind="table")])


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.doc = uuid4()
        self.row = {"id": 1, "document_id": self.doc, "version_id": uuid4(),
                    "original_text": "Raipur | 2025 | crop damage: 32 hectares.",
                    "kind": "table", "title": "Fixture", "authority": "Fixture authority",
                    "page": 2, "section": None, "published_on": None, "effective_on": None}
        self.store = Mock()
        self.store.settings.emergency_text = ""
        self.store.candidates.return_value = ([self.row], [self.row])
        self.provider = Mock()
        self.provider.embed.side_effect = lambda texts: [[0.0] * 1024 for _ in texts]

    def test_citation_validates_quote_and_scope(self):
        same = json.dumps({"evidence": [{"id": 1, "quote": self.row["original_text"]}]})
        fabricated = same.replace("32 hectares", "32 households")
        self.assertTrue(validate_selection(same, [self.row], [self.doc]))
        self.assertFalse(validate_selection(fabricated, [self.row], [self.doc]))
        self.assertFalse(validate_selection(same, [self.row], [uuid4()]))
        self.assertFalse(validate_selection(same, [], []))
        self.assertEqual(len(fuse([[self.row], [self.row]])), 1)
        self.provider.chat.return_value = same
        result = answer(self.store, self.provider, "What is the verified crop damage?", "en", None, [])
        self.assertIn("32 hectares", result["answer"])
        self.assertTrue(result["sources"][0]["url"].endswith("#page=2"))

    def test_emergency_and_live_alert_bypass_generation(self):
        for question in ("I am trapped", "Is there a current alert?"):
            result = answer(self.store, self.provider, question, "en", None, [])
            self.assertEqual(result["sources"], [])
        self.provider.embed.assert_not_called()
        self.provider.chat.assert_not_called()


class WebTests(unittest.TestCase):
    def test_route_authorization_and_errors(self):
        from disaster_app.web import create_app

        settings = SimpleNamespace(admin_token="example-test-only", max_upload=65536)
        client = create_app(settings, Mock(), Mock()).test_client()
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/api/admin/documents").status_code, 401)
        self.assertEqual(client.post("/api/chat", json={"question": "", "language": "en"}).status_code, 400)
        self.assertEqual(client.post("/api/feedback", json={"rating": True}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
