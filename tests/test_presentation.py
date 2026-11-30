import io
import unittest
import zipfile
from datetime import date

from pptx import Presentation
from pptx.util import Inches

from api.presentation import build_presentation


class PowerPointPresentationTests(unittest.TestCase):
    def setUp(self):
        self.fx = []
        for pair, first, latest in [
            ("USD/KES", 128.0, 129.5),
            ("GBP/KES", 168.0, 170.0),
            ("EUR/KES", 140.0, 142.0),
        ]:
            self.fx.extend([
                {"observation_date": date(2026, 11, 24), "instrument": pair, "rate": first,
                 "source": "Central Bank of Kenya", "source_url": "https://www.centralbank.go.ke/"},
                {"observation_date": date(2026, 11, 25), "instrument": pair, "rate": latest,
                 "source": "Central Bank of Kenya", "source_url": "https://www.centralbank.go.ke/"},
            ])
        self.bills = [
            {"auction_date": date(2026, 11, 23), "tenor_days": tenor, "accepted_rate": rate,
             "price": None, "amount_offered": 1000000, "amount_accepted": 900000,
             "issue_number": f"2709/{tenor}", "source": "Central Bank of Kenya",
             "source_url": "https://www.centralbank.go.ke/"}
            for tenor, rate in [(91, 0.087), (182, 0.088), (364, 0.090)]
        ]

    def test_presentation_is_a_valid_customer_ready_pptx(self):
        output = build_presentation(self.fx, self.bills, {"status": "success"})
        self.assertTrue(output.startswith(b"PK"))
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertIsNone(archive.testzip())
            slide_files = [name for name in archive.namelist()
                           if name.startswith("ppt/slides/slide") and name.endswith(".xml")]
            self.assertEqual(len(slide_files), 6)
            combined = "\\n".join(archive.read(name).decode("utf-8") for name in slide_files)
            for phrase in ("Market Briefing", "Executive market snapshot",
                           "Foreign-exchange trend", "Treasury-bill auction yields",
                           "Central Bank of Kenya", "Sources, methodology"):
                self.assertIn(phrase, combined)
            chart_files = [name for name in archive.namelist()
                           if name.startswith("ppt/charts/chart") and name.endswith(".xml")]
            self.assertGreaterEqual(len(chart_files), 1)

    def test_presentation_can_be_reopened_by_powerpoint_library(self):
        output = build_presentation(self.fx, self.bills, {"status": "success"})
        prs = Presentation(io.BytesIO(output))
        self.assertEqual(len(prs.slides), 6)
        self.assertEqual(prs.slide_width, Inches(13.333))


if __name__ == "__main__":
    unittest.main()
