import unittest
from datetime import date

from bs4 import BeautifulSoup

from api.refresh import ensure_fx_is_fresh, parse_fx_summary, parse_fx_table


class CbkFxParserTests(unittest.TestCase):
    def test_dated_table_selects_newest_complete_currency_set(self):
        html = """
        <table>
          <tr><th>Date</th><th>Currency</th><th>Exchange Rate</th></tr>
          <tr><td>25/11/2026</td><td>US DOLLAR</td><td>130.0200</td></tr>
          <tr><td>25/11/2026</td><td>STG POUND</td><td>170.3100</td></tr>
          <tr><td>25/11/2026</td><td>EURO</td><td>142.5600</td></tr>
          <tr><td>27/11/2026</td><td>US DOLLAR</td><td>130.1400</td></tr>
          <tr><td>27/11/2026</td><td>STG POUND</td><td>170.8200</td></tr>
          <tr><td>27/11/2026</td><td>EURO</td><td>142.8900</td></tr>
        </table>
        """
        rows = parse_fx_table(
            BeautifulSoup(html, "html.parser"),
            "https://www.centralbank.go.ke/new-rates/",
        )
        self.assertEqual({row["date"] for row in rows}, {"2026-11-27"})
        self.assertEqual({row["instrument"] for row in rows}, {
            "USD/KES", "GBP/KES", "EUR/KES"
        })

    def test_daily_summary_uses_its_explicit_posted_date(self):
        text = """
        Daily KES Exchange Rates
        US DOLLAR | 130.11
        STG POUND | 170.69
        EURO | 142.46
        More...
        Posted On: 30-11-2026
        Key Rates
        """
        rows = parse_fx_summary(
            text,
            "https://www.centralbank.go.ke/visualization/",
        )
        values = {row["instrument"]: row["rate"] for row in rows}
        self.assertEqual({row["date"] for row in rows}, {"2026-11-30"})
        self.assertEqual(values, {
            "USD/KES": 130.11,
            "GBP/KES": 170.69,
            "EUR/KES": 142.46,
        })

    def test_summary_without_posted_date_is_not_accepted(self):
        rows = parse_fx_summary(
            "Daily KES Exchange Rates\nUS DOLLAR | 130.11\n"
            "STG POUND | 170.69\nEURO | 142.46",
            "https://www.centralbank.go.ke/visualization/",
        )
        self.assertEqual(rows, [])

    def test_stale_rates_fail_closed(self):
        rows = [
            {"date": "2026-11-25", "instrument": "USD/KES"},
            {"date": "2026-11-25", "instrument": "GBP/KES"},
            {"date": "2026-11-25", "instrument": "EUR/KES"},
        ]
        with self.assertRaisesRegex(RuntimeError, "stale"):
            ensure_fx_is_fresh(rows, today=date(2026, 11, 30))


if __name__ == "__main__":
    unittest.main()
