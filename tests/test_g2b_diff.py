import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import g2b_diff as app


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BEFORE = EXAMPLES / "before.json"
AFTER = EXAMPLES / "after.csv"


class TestDiff(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, content, name="notice.json", encoding="utf-8"):
        path = self.root / name
        path.write_text(content, encoding=encoding)
        return path

    def test_example(self):
        html = app.report(app.load(BEFORE), app.load(AFTER),
                          [EXAMPLES / "before.txt", EXAMPLES / "after.txt"])
        for value in ("변경 5건 · 한쪽 누락 1건", "+2,000,000원", "이후 누락",
                      "000 → 001", "-메모리 16GB", "+메모리 32GB"):
            self.assertIn(value, html)

    def test_csv_encodings(self):
        for codec in ("utf-8-sig", "cp949"):
            path = self.write('입찰 공고 번호,규격\nDEMO-002,"장비, 1대"', "notice.csv", codec)
            self.assertEqual(app.load(path)["규격"], "장비, 1대")

    def test_item_wrapper(self):
        item = {"bidNtceNo": "demo", "bidNtceOrd": 0, "bdgtAmt": 0}
        for wrapped in ([item], {"response": {"body": {"items": {"item": [item]}}}}):
            notice = app.load(self.write(json.dumps(wrapped)))
            self.assertEqual(notice, {"공고번호": "DEMO", "차수": "000", "배정예산": "0원"})

    def test_ambiguous(self):
        for content in ('[]', '[{},{}]', '{"response":{"header":{"resultCode":"30"},"body":{}}}',
                        '{"공고명":"제목"}', '{"공고번호":"DEMO","차수":"002"}',
                        '{"공고번호":"DEMO-001","차수":2,"규격":"가"}',
                        '{"공고번호":"DEMO","공고번호":"ANOTHER","규격":"가"}',
                        '{"공고번호":"DEMO","공고명":"가","bidNtceNm":"나"}'):
            with self.subTest(content=content), self.assertRaises(ValueError):
                app.load(self.write(content))

    def test_bad_csv(self):
        for content in ("공고번호,규격\nDEMO,가\nDEMO,나", "공고번호,규격\nDEMO",
                        "공고번호,규격,규격\nDEMO,가,나", "공고번호,규격\nDEMO,가,나"):
            with self.assertRaises(ValueError):
                app.load(self.write(content, "test.csv"))

    def test_reject_wrong_notice_or_order(self):
        old = app.load(BEFORE)
        new = app.load(AFTER)
        for pair in ((old, {**new, "공고번호": "OTHER"}), (new, old), (new, new)):
            with self.assertRaises(ValueError):
                app.compare(*pair)

    def test_money(self):
        for value in ("1,000원", "1000.00", 1000, "1,000 원"):
            self.assertEqual(app.normalize("추정가격", value), "1,000원")
        for value in ("1,0원", "1.1", "만원", True):
            with self.assertRaises(ValueError):
                app.normalize("배정예산", value)

    def test_date(self):
        self.assertEqual(app.normalize("개찰일시", "2026-01-01 09:00"), "2026-01-01 09:00:00")

    def test_missing(self):
        a = {"공고번호": "X", "차수": "", "공고명": "제목", "규격": "가"}
        b = {"공고번호": "X", "차수": "", "공고명": "제목", "배정예산": "0원"}
        states = {label: state for label, _, _, state in app.compare(a, b)}
        self.assertEqual(states["공고명"], "동일")
        self.assertEqual(states["규격"], "이후 누락")
        self.assertEqual(states["배정예산"], "이전 누락")
        self.assertEqual(states["추정가격"], "자료 없음")

    def test_attachment(self):
        a = self.write("규격", "a.txt")
        self.assertIn("동일", app.attachment_diff([a, a]))
        for content in ("", "항목\n" * 5001):
            with self.assertRaises(ValueError):
                app.attachment_diff([a, self.write(content, "b.txt")])

    def test_escape(self):
        new = app.load(AFTER)
        new["공고명"] = "<script>alert(1)</script>"
        addition = self.write("<img src=x>", "a.txt")
        html = app.report(app.load(BEFORE), new, [EXAMPLES / "before.txt", addition])
        for forbidden in ("<script>", "<img "):
            self.assertNotIn(forbidden, html)
        self.assertIn("&lt;img src=x&gt;", html)
        self.assertIn("default-src 'none'", html)

    def test_cli(self):
        out = self.root / "result.html"
        argv = [str(BEFORE), str(AFTER), "-o", str(out)]
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app.main([str(AFTER), str(BEFORE), "-o", str(out)]), 2)
            self.assertFalse(out.exists())
            self.assertEqual(app.main(argv), 0)
            self.assertIn("변경 5건", out.read_text(encoding="utf-8"))
            out.write_text("보존", encoding="utf-8")
            self.assertEqual(app.main(argv), 2)
            self.assertEqual(out.read_text(encoding="utf-8"), "보존")


if __name__ == "__main__":
    unittest.main()
