import csv
import io
import unittest
from datetime import date, datetime, timezone

from api.powerbi import HEADERS, build_powerbi_csv


class PowerBIExportTests(unittest.TestCase):
    def test_export_is_a_normalized_csv_with_cbk_source_fields(self):
        payload = build_powerbi_csv(
            [{
                "observation_date": date(2026, 11, 25), "instrument": "USD/KES", "rate": 129.5,
                "source": "Central Bank of Kenya", "source_url": "https://www.centralbank.go.ke/",
                "imported_at": datetime(2026, 11, 25, 12, tzinfo=timezone.utc),
            }],
            [{
                "auction_date": date(2026, 11, 23), "tenor_days": 91, "accepted_rate": 0.087,
                "price": None, "amount_offered": 1000000, "amount_accepted": 900000,
                "issue_number": "2709/091", "source": "Central Bank of Kenya",
                "source_url": "https://www.centralbank.go.ke/", "imported_at": None,
            }],
        )
        rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))))
        self.assertEqual(list(rows[0].keys()), HEADERS)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["Series Type"], "Treasury bill")
        self.assertEqual(rows[0]["Instrument"], "TBILL-91D")
        self.assertEqual(rows[1]["Instrument"], "USD/KES")
        self.assertEqual(rows[1]["Published Source"], "Central Bank of Kenya")
        self.assertEqual(rows[1]["Imported At"], "2026-11-25T12:00:00+00:00")

    def test_export_prefixes_formula_like_text_fields(self):
        payload = build_powerbi_csv(
            [{
                "observation_date": date(2026, 11, 25), "instrument": "=1+1", "rate": 129.5,
                "source": "Central Bank of Kenya", "source_url": "https://example.test/",
            }],
            [],
        )
        rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))))
        self.assertEqual(rows[0]["Instrument"], "'=1+1")


if __name__ == "__main__":
    unittest.main()
