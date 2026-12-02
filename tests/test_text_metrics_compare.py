"""text-metrics.py --compare-to: the Phase 6.5 keyword and structure preservation check,
run in code instead of by the humanizer counting by hand."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

spec = importlib.util.spec_from_file_location("cf_text_metrics_compare", SCRIPTS_DIR / "text-metrics.py")
tm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tm)

KW = "invoice reminders"

ARTICLE = """# Invoice reminders that get you paid

Invoice reminders are the cheapest way to shorten the time between sending an invoice and seeing the money. This guide shows when to send them and what to say.

## What are invoice reminders?

An invoice reminder is a short message that tells a client a payment is due or late, with the invoice attached.

## When to send invoice reminders

1. Three days before the due date.
2. On the due date.
3. Seven days after it.

## Reminder tone by stage

| Stage | Tone |
|---|---|
| Before due | Friendly |
| Overdue | Firm |

## Conclusion

Set up invoice reminders once and they keep working every month.
"""

SCORECARD = """
---

## SEO/GEO OPTIMIZATION SCORECARD

Primary keyword: invoice reminders. Secondary: payment reminder email, overdue invoice.

| Check | Result |
|---|---|
| invoice reminders in title | yes |
| invoice reminders in H2 | 2 |

## META TAGS (Copy-Paste Ready)

Meta title: Invoice reminders that get you paid
"""


def preservation(before: str, after: str) -> dict:
    return tm.compare(tm.analyze(tm.article_body(before), keyword=KW), tm.analyze(tm.article_body(after), keyword=KW))


class TestCompare(unittest.TestCase):
    def test_same_article_loses_nothing(self):
        p = preservation(ARTICLE, ARTICLE)
        self.assertTrue(p["ok"], p["lost"])

    def test_scorecard_after_the_article_is_not_counted(self):
        p = preservation(ARTICLE + SCORECARD, ARTICLE)
        self.assertTrue(p["ok"], p["lost"])
        self.assertEqual(p["checks"]["structure:tables"], {"before": 1, "after": 1, "ok": True})

    def test_table_turned_into_prose(self):
        after = ARTICLE.replace("| Stage | Tone |\n|---|---|\n| Before due | Friendly |\n| Overdue | Firm |\n",
                                "Be friendly before the due date and firm once it has passed.\n")
        p = preservation(ARTICLE, after)
        self.assertFalse(p["ok"])
        self.assertEqual([k for k, v in p["checks"].items() if not v["ok"]], ["structure:tables"])

    def test_keyword_dropped_from_the_title(self):
        p = preservation(ARTICLE, ARTICLE.replace("# Invoice reminders that get you paid", "# Get paid on time"))
        self.assertFalse(p["ok"])
        self.assertIn("placement:in_title", [k for k, v in p["checks"].items() if not v["ok"]])

    def test_keyword_count_falls_by_more_than_two(self):
        after = ARTICLE.replace("When to send invoice reminders", "When to send them") \
                       .replace("Set up invoice reminders once", "Set them up once") \
                       .replace("Invoice reminders are", "They are")
        lost_before = tm.analyze(ARTICLE, keyword=KW)["keyword_count"] - tm.analyze(after, keyword=KW)["keyword_count"]
        self.assertGreater(lost_before, 2)
        p = preservation(ARTICLE, after)
        self.assertIn("keyword_count", [k for k, v in p["checks"].items() if not v["ok"]])

    def test_numbered_list_made_bullets(self):
        after = ARTICLE.replace("1. Three", "- Three").replace("2. On", "- On").replace("3. Seven", "- Seven")
        p = preservation(ARTICLE, after)
        self.assertEqual([k for k, v in p["checks"].items() if not v["ok"]], ["structure:numbered_lists"])
        self.assertEqual(p["bullet_lists"]["after"], p["bullet_lists"]["before"] + 1)

    def test_cli_reports_preservation(self):
        with tempfile.TemporaryDirectory() as d:
            before, after = Path(d, "phase-6-seo.md"), Path(d, "phase-6.5-humanized.md")
            before.write_text(ARTICLE + SCORECARD, encoding="utf-8")
            after.write_text(ARTICLE.replace("# Invoice reminders that get you paid", "# Get paid on time"), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(SCRIPTS_DIR / "text-metrics.py"), "--file", str(after),
                                   "--keyword", KW, "--compare-to", str(before)],
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertFalse(out["preservation"]["ok"])
        self.assertTrue(any("in_title" in item for item in out["preservation"]["lost"]))

    def test_missing_earlier_draft_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            after = Path(d, "a.md")
            after.write_text(ARTICLE, encoding="utf-8")
            proc = subprocess.run([sys.executable, str(SCRIPTS_DIR / "text-metrics.py"), "--file", str(after),
                                   "--compare-to", str(Path(d, "missing.md"))],
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("file not found", proc.stdout)


if __name__ == "__main__":
    unittest.main()
