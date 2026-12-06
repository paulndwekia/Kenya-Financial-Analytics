import unittest
from datetime import date

from cbk_auto_update import parse_current_daily_fx_page


class CurrentCbkDailyFxTests(unittest.TestCase):
    def test_parses_latest_complete_currency_set_from_new_rates_table(self):
        html = """<!doctype html><html><body><table>
        <thead><tr><th>Date</th><th>Currency</th><th>EXCHANGE RATE</th></tr></thead>
        <tbody>
        <tr><td>03/12/2026</td><td>US DOLLAR</td><td>130.1600</td></tr>
        <tr><td>03/12/2026</td><td>STG POUND</td><td>169.4700</td></tr>
        <tr><td>03/12/2026</td><td>EURO</td><td>141.3000</td></tr>
        <tr><td>04/12/2026</td><td>US DOLLAR</td><td>130.2000</td></tr>
        <tr><td>04/12/2026</td><td>STG POUND</td><td>168.5800</td></tr>
        <tr><td>04/12/2026</td><td>EURO</td><td>140.7300</td></tr>
        </tbody></table></body></html>"""

        rows = parse_current_daily_fx_page(
            html, "https://www.centralbank.go.ke/new-rates/", as_of=date(2026, 12, 6)
        )

        self.assertEqual({row["date"] for row in rows}, {"2026-12-04"})
        self.assertEqual(
            {row["instrument"] for row in rows},
            {"USD/KES", "GBP/KES", "EUR/KES"},
        )
        values = {row["instrument"]: row["value"] for row in rows}
        self.assertEqual(values, {
            "USD/KES": 130.2,
            "GBP/KES": 168.58,
            "EUR/KES": 140.73,
        })

    def test_parses_cbk_current_daily_summary_when_table_rows_are_client_rendered(self):
        html = """<!doctype html><html><body>
        <h2>Daily KES Exchange Rates</h2>
        <p>US DOLLAR | 130.20</p>
        <p>STG POUND | 168.58</p>
        <p>EURO | 140.73</p>
        <p>More...</p>
        <p>Posted On: 04-12-2026</p>
        <h2>Key Rates</h2>
        </body></html>"""

        rows = parse_current_daily_fx_page(
            html, "https://www.centralbank.go.ke/new-rates/", as_of=date(2026, 12, 6)
        )

        self.assertEqual({row["date"] for row in rows}, {"2026-12-04"})
        self.assertEqual(
            {row["instrument"]: row["value"] for row in rows},
            {"USD/KES": 130.2, "GBP/KES": 168.58, "EUR/KES": 140.73},
        )

    def test_rejects_future_published_fx_summary(self):
        html = """<html><body>
        Daily KES Exchange Rates
        US DOLLAR | 130.20 STG POUND | 168.58 EURO | 140.73 More...
        Posted On: 07-12-2026 Key Rates
        </body></html>"""
        with self.assertRaisesRegex(RuntimeError, "future-dated"):
            parse_current_daily_fx_page(
                html, "https://www.centralbank.go.ke/new-rates/", as_of=date(2026, 12, 6)
            )

    def test_parses_official_cbk_rates_widget_with_published_date(self):
        html = """<!doctype html><html><body>
        <h2>Exchange Rates</h2>
        <div>Daily KES Exchange Rates</div>
        <div>US DOLLAR</div><div>130.2</div>
        <div>STERLING POUND</div><div>168.58</div>
        <div>EURO</div><div>140.73</div>
        <a>View More Exchange Rates</a><span>04 December 2026</span>
        <h2>Key Rates</h2>
        <div>CBR 8.75 % 07 Oct 2026</div>
        </body></html>"""
        rows = parse_current_daily_fx_page(
            html,
            "https://centralbank.go.ke/statistics/treasury-bond-results/",
            as_of=date(2026, 12, 6),
        )
        self.assertEqual({row["date"] for row in rows}, {"2026-12-04"})
        self.assertEqual(
            {row["instrument"]: row["value"] for row in rows},
            {"USD/KES": 130.2, "GBP/KES": 168.58, "EUR/KES": 140.73},
        )

    def test_rejects_off_domain_source_url(self):
        with self.assertRaisesRegex(RuntimeError, "official HTTPS CBK domain"):
            parse_current_daily_fx_page(
                "<html><table></table></html>",
                "https://example.com/new-rates/",
            )

    def test_rejects_incomplete_latest_currency_set(self):
        html = """<table>
        <tr><th>Date</th><th>Currency</th><th>EXCHANGE RATE</th></tr>
        <tr><td>04/12/2026</td><td>US DOLLAR</td><td>130.2000</td></tr>
        <tr><td>04/12/2026</td><td>EURO</td><td>140.7300</td></tr>
        </table>"""
        with self.assertRaisesRegex(RuntimeError, "complete dated"):
            parse_current_daily_fx_page(
                html, "https://www.centralbank.go.ke/new-rates/"
            )


if __name__ == "__main__":
    unittest.main()
