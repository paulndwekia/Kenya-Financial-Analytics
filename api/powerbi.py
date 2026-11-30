import csv
import io
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler

from api.report import as_date, load_report_data


HEADERS = [
    "Observation Date", "Series Type", "Instrument", "Tenor (Days)", "Value", "Unit",
    "Price per KES 100", "Amount Offered (KES)", "Amount Accepted (KES)", "Issue Number",
    "Published Source", "Source URL", "Imported At",
]


def _csv_text(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        return value
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _timestamp(value):
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def build_powerbi_csv(fx, bills):
    """Build a normalized, refreshable CSV for Power BI and Excel Power Query."""
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(HEADERS)

    rows = []
    for row in fx:
        rows.append([
            as_date(row["observation_date"]).isoformat(), "FX", row["instrument"], "",
            row["rate"], "KES per one unit of foreign currency", "", "", "", "",
            row.get("source"), row.get("source_url"), _timestamp(row.get("imported_at")),
        ])
    for row in bills:
        rows.append([
            as_date(row["auction_date"]).isoformat(), "Treasury bill", f"TBILL-{int(row['tenor_days'])}D",
            int(row["tenor_days"]), row["accepted_rate"], "Annual accepted yield (decimal)",
            row.get("price"), row.get("amount_offered"), row.get("amount_accepted"),
            row.get("issue_number"), row.get("source"), row.get("source_url"),
            _timestamp(row.get("imported_at")),
        ])

    rows.sort(key=lambda row: (row[0], row[1], row[2]))
    for row in rows:
        writer.writerow([_csv_text(value) for value in row])
    return output.getvalue().encode("utf-8-sig")


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] != "/api/powerbi":
            self.send_error(404)
            return
        try:
            fx, bills, _ = load_report_data()
            payload = build_powerbi_csv(fx, bills)
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="KFA_PowerBI_Market_Observations.csv"')
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)
        except Exception:
            self.send_error(503, "Market data export is temporarily unavailable.")
