import io
import unittest
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone

from api.report import build_live_workbook, build_workbook


class FinancialReportTests(unittest.TestCase):
    def setUp(self):
        self.fx = []
        for pair, start, end in [
            ("USD/KES", 129.5, 130.0),
            ("GBP/KES", 169.0, 170.0),
            ("EUR/KES", 141.0, 142.0),
        ]:
            self.fx.extend([
                {"observation_date": date(2026, 11, 24), "instrument": pair, "rate": start,
                 "source": "Central Bank of Kenya", "source_url": "https://www.centralbank.go.ke/new-rates/"},
                {"observation_date": date(2026, 11, 25), "instrument": pair, "rate": end,
                 "source": "Central Bank of Kenya", "source_url": "https://www.centralbank.go.ke/new-rates/"},
            ])
        self.bills = []
        for tenor, rate in [(91, 0.087), (182, 0.088), (364, 0.090)]:
            self.bills.extend([
                {"auction_date": date(2026, 11, 23), "tenor_days": tenor, "accepted_rate": rate,
                 "price": None, "amount_offered": 10000000000, "amount_accepted": 9000000000,
                 "issue_number": f"2709/{tenor}", "source": "Central Bank of Kenya",
                 "source_url": "https://www.centralbank.go.ke/"},
                {"auction_date": date(2026, 11, 16), "tenor_days": tenor, "accepted_rate": rate - 0.001,
                 "price": None, "amount_offered": 10000000000, "amount_accepted": 8000000000,
                 "issue_number": f"2708/{tenor}", "source": "Central Bank of Kenya",
                 "source_url": "https://www.centralbank.go.ke/"},
            ])
        self.refresh = {
            "source": "CBK scheduled refresh",
            "status": "success",
            "completed_at": datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc),
            "started_at": datetime(2026, 11, 26, 11, 59, tzinfo=timezone.utc),
            "fx_rows_upserted": 3,
            "bill_rows_upserted": 3,
            "details": {},
        }

    def test_report_is_a_valid_xlsx_with_distinct_sheets_and_charts(self):
        output = build_workbook(self.fx, self.bills, self.refresh)
        self.assertTrue(output.startswith(b"PK"))
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertIsNone(archive.testzip())
            workbook_xml = archive.read("xl/workbook.xml").decode("utf-8")
            self.assertIn("Executive Summary", workbook_xml)
            self.assertIn("FX History", workbook_xml)
            self.assertIn("Treasury Bills", workbook_xml)
            self.assertIn("Methodology", workbook_xml)
            self.assertIn("Key Findings", workbook_xml)
            self.assertIn("FX Analytics", workbook_xml)
            self.assertIn("Treasury Analysis", workbook_xml)
            self.assertIn("Data Dictionary", workbook_xml)
            self.assertIn("Start Here", workbook_xml)
            self.assertIn("Power BI Data", workbook_xml)
            self.assertIn("Portfolio Model", workbook_xml)
            self.assertIn("Portfolio Dashboard", workbook_xml)
            self.assertIn("Portfolio Holdings", workbook_xml)
            self.assertIn("Portfolio Correlations", workbook_xml)
            self.assertIn("Bond Model", workbook_xml)
            self.assertIn("Options &amp; Greeks", workbook_xml)
            self.assertIn("Risk &amp; Stress", workbook_xml)
            self.assertIn("FX Backtesting", workbook_xml)
            self.assertIn("FX Basket Model", workbook_xml)
            self.assertIn("Power BI Guide", workbook_xml)
            self.assertIn("Design References", workbook_xml)
            self.assertIn("Live Chart Data", workbook_xml)
            shared_strings = archive.read("xl/sharedStrings.xml").decode("utf-8")
            core_properties = archive.read("docProps/core.xml").decode("utf-8")
            self.assertIn("KENYA FINANCIAL ANALYTICS", shared_strings)
            self.assertIn("Market Research Report", core_properties)
            self.assertIn("FOREIGN-EXCHANGE PERFORMANCE", shared_strings)
            self.assertIn("TREASURY-BILL AUCTION", shared_strings)
            self.assertIn("KEY FINDINGS", shared_strings)
            self.assertIn("DATA DICTIONARY", shared_strings)
            self.assertIn("at least 20 daily changes", shared_strings)
            chart_files = [name for name in archive.namelist() if name.startswith("xl/charts/chart") and name.endswith(".xml")]
            self.assertGreaterEqual(len(chart_files), 7)
            styles_xml = archive.read("xl/styles.xml").decode("utf-8")
            self.assertIn("087F8C", styles_xml)
            self.assertIn("356BB3", styles_xml)
            self.assertIn("D5A43B", styles_xml)
            self.assertIn("numFmt", styles_xml)

    def test_live_workbook_has_macro_query_table_and_refresh_button(self):
        from pyopenvba import ExcelFile, PowerQueryWorkbook

        output = build_live_workbook(self.fx, self.bills, self.refresh)
        self.assertTrue(output.startswith(b"PK"))
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertIsNone(archive.testzip())
            names = archive.namelist()
            self.assertIn("xl/vbaProject.bin", names)
            self.assertIn("xl/connections.xml", names)
            self.assertIn("xl/drawings/vmlDrawing1.vml", names)
            button_xml = archive.read("xl/drawings/vmlDrawing1.vml").decode("utf-8")
            self.assertIn("REFRESH LIVE MARKET DATA", button_xml)
            self.assertIn("RefreshLiveMarketData", button_xml)
            self.assertIn("macroEnabled.main+xml", archive.read("[Content_Types].xml").decode("utf-8"))

        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market-report.xlsm"
            path.write_bytes(output)
            with ExcelFile(path) as excel_file:
                self.assertIn("KFARefresh", excel_file.module_names())
                self.assertIn("Public Sub RefreshLiveMarketData()", excel_file.get_module("KFARefresh"))
            with PowerQueryWorkbook(path) as query_book:
                query = query_book.query("KFA_MarketObservations")
                self.assertEqual(query.target_name, "MarketObservations")
                self.assertFalse(query.refresh.on_open)
                self.assertFalse(query.refresh.background)
                self.assertTrue(query.refresh.in_refresh_all)

    def test_workbook_opens_on_live_feed_notice_and_contains_powerbi_table(self):
        output = build_workbook(self.fx, self.bills, self.refresh)
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            workbook_root = ET.fromstring(archive.read("xl/workbook.xml"))
            main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            sheets = workbook_root.findall(f"{main_ns}sheets/{main_ns}sheet")
            self.assertEqual(sheets[0].attrib.get("name"), "Start Here")
            shared_strings = archive.read("xl/sharedStrings.xml").decode("utf-8")
            self.assertIn("LIVE MARKET FEEDS REQUIRE AN INTERNET CONNECTION", shared_strings)
            self.assertIn("Internet / API status", shared_strings)
            self.assertIn("Ctrl+Alt+F9", shared_strings)
            worksheet_xml = "\\n".join(
                archive.read(name).decode("utf-8")
                for name in archive.namelist()
                if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
            )
            self.assertIn("WEBSERVICE", worksheet_xml)
            self.assertIn("/api/status", worksheet_xml)
            start_sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            status_cell = next(
                cell for cell in start_sheet.findall(f"{main_ns}sheetData/{main_ns}row/{main_ns}c")
                if cell.attrib.get("r") == "C3"
            )
            status_formula = status_cell.find(f"{main_ns}f")
            self.assertIsNotNone(status_formula)
            self.assertIn("WEBSERVICE", status_formula.text or "")
            self.assertNotIn("C14", [cell.attrib.get("r") for cell in start_sheet.iter(f"{main_ns}c")])
            self.assertIn("Microsoft Financial Sample Excel Workbook for Power BI", shared_strings)
            table_files = [name for name in archive.namelist() if name.startswith("xl/tables/table") and name.endswith(".xml")]
            self.assertGreaterEqual(len(table_files), 1)
            table_xml = "\n".join(archive.read(name).decode("utf-8") for name in table_files)
            self.assertIn('name="MarketObservations"', table_xml)
            self.assertIn('name="PortfolioPositions"', table_xml)
            worksheet_xml = "\n".join(archive.read(name).decode("utf-8") for name in archive.namelist() if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"))
            self.assertIn("MarketObservations", worksheet_xml)
            self.assertIn("E15*A15*(A15+1)", worksheet_xml)
            self.assertIn("Portfolio Holdings", shared_strings)
            self.assertIn("AGGREGATE", worksheet_xml)
            self.assertNotIn("#REF!", worksheet_xml)

    def test_powerquery_and_powerpoint_guidance_are_included(self):
        output = build_workbook(self.fx, self.bills, self.refresh)
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            shared_strings = archive.read("xl/sharedStrings.xml").decode("utf-8")
            self.assertIn("Power Query", shared_strings)
            self.assertIn("Refresh data when opening the file", shared_strings)
            self.assertIn("DOWNLOAD READY POWERPOINT PRESENTATION", shared_strings)
            self.assertIn("Download the PowerPoint presentation (.pptx)", shared_strings)

    def test_report_includes_all_historical_rows_in_history_sheets(self):
        output = build_workbook(self.fx, self.bills, self.refresh)
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            shared_strings = archive.read("xl/sharedStrings.xml").decode("utf-8")
            workbook_root = ET.fromstring(archive.read("xl/workbook.xml"))
            rels_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            office_rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
            package_rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
            bill_sheet = next(
                sheet for sheet in workbook_root.findall(f"{main_ns}sheets/{main_ns}sheet")
                if sheet.attrib.get("name") == "Treasury Bills"
            )
            relationship_id = bill_sheet.attrib[f"{office_rel_ns}id"]
            relationship = next(
                rel for rel in rels_root.findall(f"{package_rel_ns}Relationship")
                if rel.attrib.get("Id") == relationship_id
            )
            bill_target = relationship.attrib["Target"].lstrip("/")
            bill_path = bill_target if bill_target.startswith("xl/") else f"xl/{bill_target}"
            bills_xml = archive.read(bill_path).decode("utf-8")
            self.assertIn("USD/KES", shared_strings)
            self.assertIn("GBP/KES", shared_strings)
            self.assertIn("EUR/KES", shared_strings)
            self.assertIn("2709/91", shared_strings)
            self.assertIn("2709/182", shared_strings)
            self.assertIn("2709/364", shared_strings)
            self.assertGreater(bills_xml.count("<row"), 6)


if __name__ == "__main__":
    unittest.main()
