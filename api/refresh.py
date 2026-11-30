import io
import json
import os
import re
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from urllib.parse import urljoin

import psycopg
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from psycopg.rows import dict_row

CBK_FOREX_URL = "https://www.centralbank.go.ke/new-rates/"
CBK_VISUALIZATION_URL = "https://www.centralbank.go.ke/visualization/"
CBK_TBILLS_URL = "https://www.centralbank.go.ke/bills-bonds/treasury-bills/"
SOURCE = "Central Bank of Kenya"
HEADERS = {
    "User-Agent": "KenyaFinancialAnalytics/2.0 (market-data research; contact via project repository)",
    "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
}


def get(url, accept=None, cache_bust=False):
    headers = dict(HEADERS)
    headers["Cache-Control"] = "no-cache, no-store, max-age=0"
    headers["Pragma"] = "no-cache"
    if accept:
        headers["Accept"] = accept

    request_url = url
    if cache_bust:
        separator = "&" if "?" in url else "?"
        request_url = f"{url}{separator}_kfa_refresh={int(datetime.now(timezone.utc).timestamp())}"

    response = requests.get(
        request_url,
        headers=headers,
        timeout=(4, 8),
        allow_redirects=True,
    )
    response.raise_for_status()
    return response


def parse_date(value):
    value = str(value or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d-%b-%y", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def parse_rate(value):
    try:
        number = float(str(value).replace(",", "").replace("%", "").strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _latest_complete_fx_rows(observations):
    if not observations:
        return []

    latest_date = max(row["date"] for row in observations)
    latest_rows = {
        row["instrument"]: row
        for row in observations
        if row["date"] == latest_date
    }
    required = {"USD/KES", "GBP/KES", "EUR/KES"}
    if set(latest_rows) != required:
        return []
    return list(latest_rows.values())


def parse_fx_table(soup, source_url):
    currency_map = {
        "US DOLLAR": "USD/KES",
        "STG POUND": "GBP/KES",
        "STERLING POUND": "GBP/KES",
        "EURO": "EUR/KES",
    }
    observations = []

    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            cells = [
                cell.get_text(" ", strip=True)
                for cell in tr.find_all(["th", "td"])
            ]
            if len(cells) < 3:
                continue

            date = parse_date(cells[0])
            currency = re.sub(r"\s+", " ", cells[1].upper()).strip()
            instrument = currency_map.get(currency)
            rate = parse_rate(cells[2])
            if date and instrument and rate and 80 < rate < 250:
                observations.append({
                    "date": date.isoformat(),
                    "instrument": instrument,
                    "rate": rate,
                    "source": SOURCE,
                    "source_url": source_url,
                })

    return _latest_complete_fx_rows(observations)


def parse_fx_summary(text, source_url):
    section_match = re.search(
        r"Daily\s+KES\s+Exchange\s+Rates(.*?)(?:Key\s+Rates|QuickLinks|Auction\s+Results)",
        text,
        re.I | re.S,
    )
    section = section_match.group(1) if section_match else text

    posted = re.search(
        r"Posted\s+On\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})",
        section,
        re.I,
    )
    if not posted:
        return []

    observation_date = parse_date(posted.group(1))
    if not observation_date:
        return []

    patterns = {
        "USD/KES": r"\bUS\s+DOLLAR\s*(?:\|\s*|:\s*|\s+)([0-9][0-9,]*(?:\.[0-9]+)?)",
        "GBP/KES": r"\bSTG\s+POUND\s*(?:\|\s*|:\s*|\s+)([0-9][0-9,]*(?:\.[0-9]+)?)",
        "EUR/KES": r"\bEURO\s*(?:\|\s*|:\s*|\s+)([0-9][0-9,]*(?:\.[0-9]+)?)",
    }

    rows = []
    for instrument, pattern in patterns.items():
        match = re.search(pattern, section, re.I)
        if not match:
            return []
        rate = parse_rate(match.group(1))
        if not rate or not 80 < rate < 250:
            return []
        rows.append({
            "date": observation_date.isoformat(),
            "instrument": instrument,
            "rate": rate,
            "source": SOURCE,
            "source_url": source_url,
        })

    return rows


def ensure_fx_is_fresh(rows, today=None):
    if not rows:
        raise RuntimeError("CBK did not return a complete USD, GBP and EUR rate set.")

    latest_date = max(datetime.strptime(row["date"], "%Y-%m-%d").date() for row in rows)
    current_date = today or datetime.now(timezone.utc).date()
    age_days = (current_date - latest_date).days

    if age_days < 0:
        raise RuntimeError(
            f"CBK FX observation date {latest_date.isoformat()} is in the future."
        )
    # A Friday publication can remain the latest official observation on Monday.
    # Beyond four calendar days, fail closed instead of reporting a stale import as success.
    if age_days > 4:
        raise RuntimeError(
            "Latest CBK FX observation is stale: "
            f"{latest_date.isoformat()} ({age_days} days old)."
        )

    required = {"USD/KES", "GBP/KES", "EUR/KES"}
    latest_rows = {
        row["instrument"]: row
        for row in rows
        if row["date"] == latest_date.isoformat()
    }
    if set(latest_rows) != required:
        raise RuntimeError(
            "The latest CBK FX date does not contain all three required currency pairs."
        )

    return sorted(latest_rows.values(), key=lambda row: row["instrument"])


def fetch_fx():
    candidates = []
    errors = []

    # Prefer the detailed dated table for its four-decimal precision. If it
    # has not yet published today's rates, compare it with CBK's daily summary.
    sources = (
        (CBK_FOREX_URL, "table"),
        (CBK_VISUALIZATION_URL, "summary"),
    )
    today = datetime.now(timezone.utc).date().isoformat()

    for url, source_type in sources:
        try:
            response = get(url, cache_bust=True)
            soup = BeautifulSoup(response.text, "html.parser")

            if source_type == "table":
                rows = parse_fx_table(soup, url)
                if rows:
                    candidates.append((rows[0]["date"], 2, rows))
                    # The detailed table is the best source when it has today's rates.
                    if rows[0]["date"] == today:
                        break
            else:
                rows = parse_fx_summary(soup.get_text("\n", strip=True), url)
                if rows:
                    candidates.append((rows[0]["date"], 1, rows))
        except Exception as exc:
            errors.append(f"{url}: {str(exc)[:120]}")

    if not candidates:
        detail = "; ".join(errors) if errors else "No complete dated observations were found."
        raise RuntimeError("CBK FX sources could not provide current rates. " + detail)

    # Select the newest official publication; for a tied date, prefer the
    # detailed four-decimal table over the rounded summary widget.
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected_rows = candidates[0][2]
    return ensure_fx_is_fresh(selected_rows)

def extract_auction_date(text):
    for pattern in (
        r"DATED\s+(\d{1,2})[-/](\d{1,2})[-/](\d{4})",
        r"DATED\s+(\d{1,2})\s+(\d{1,2})\s+(\d{4})",
    ):
        match = re.search(pattern, text, re.I)
        if match:
            day, month, year = match.groups()
            try:
                return datetime(int(year), int(month), int(day)).date()
            except ValueError:
                pass
    return None


def extract_issue_numbers(text):
    match = re.search(
        r"ISSUES?\s+(\d{3,4}/091).*?(\d{3,4}/182).*?(\d{3,4}/364)",
        text, re.I
    )
    if not match:
        return {91: None, 182: None, 364: None}
    return {91: match.group(1), 182: match.group(2), 364: match.group(3)}


def extract_weighted_rates(text):
    clean = re.sub(r"\s+", " ", text.replace("\xa0", " "))
    marker = re.search(r"Market\s+Weighted\s+Average\s+Interest\s+Rate", clean, re.I)
    if not marker:
        return {}
    section = clean[marker.start():marker.start() + 700]
    values = re.findall(r"(\d{1,2}\.\d{3,6})\s*%", section)
    if len(values) < 3:
        return {}
    parsed = [float(value) / 100.0 for value in values[:3]]
    if any(not 0 <= rate <= 0.30 for rate in parsed):
        return {}
    return {91: parsed[0], 182: parsed[1], 364: parsed[2]}


def fetch_tbill_results():
    page = get(CBK_TBILLS_URL)
    soup = BeautifulSoup(page.text, "html.parser")
    urls = []
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        label = anchor.get_text(" ", strip=True).lower()
        url = urljoin(CBK_TBILLS_URL, href)
        lower = url.lower()
        if ("centralbank.go.ke" in lower and ".pdf" in lower
                and ("result" in lower or "result" in label)):
            urls.append(url)
    # Newest results are normally listed first on the official CBK page.
    urls = list(dict.fromkeys(urls))[:2]
    if not urls:
        raise RuntimeError("No official CBK Treasury bill auction-result PDFs were found.")

    records = {}
    failures = []
    for url in urls:
        try:
            response = get(url, "application/pdf,*/*;q=0.8")
            content = response.content
            if len(content) > 25 * 1024 * 1024 or not content.startswith(b"%PDF"):
                raise RuntimeError("Link did not return a valid, reasonably sized PDF.")
            reader = PdfReader(io.BytesIO(content))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
            if not text.strip():
                raise RuntimeError("PDF text could not be extracted.")
            auction_date = extract_auction_date(text)
            rates = extract_weighted_rates(text)
            if not auction_date or len(rates) != 3:
                raise RuntimeError("Auction date or all three weighted average rates were not present.")
            issues = extract_issue_numbers(text)
            for tenor, rate in rates.items():
                key = (auction_date.isoformat(), tenor)
                records[key] = {
                    "date": auction_date.isoformat(),
                    "tenor_days": tenor,
                    "rate": rate,
                    "price": 100.0 / (1.0 + rate * tenor / 365.0),
                    "issue_number": issues.get(tenor),
                    "source": SOURCE,
                    "source_url": url,
                }
        except Exception as exc:
            failures.append({"url": url, "error": str(exc)[:150]})
    if not records:
        raise RuntimeError("No usable Treasury bill auction data could be extracted from the latest CBK PDFs.")
    return list(records.values()), failures


def write_observations(fx, bills, fx_error=None, bill_error=None):
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    if not fx and not bills:
        with psycopg.connect(database_url, connect_timeout=8, row_factory=dict_row) as conn:
            conn.execute(
                """
                INSERT INTO data_refresh_runs
                    (source, status, completed_at, fx_rows_upserted, bill_rows_upserted, details)
                VALUES (%s, 'failed', now(), 0, 0, %s)
                """,
                (SOURCE, json.dumps({"fx_error": fx_error, "treasury_bill_error": bill_error})),
            )
        return {"fx_rows": 0, "bill_rows": 0, "status": "failed"}
    with psycopg.connect(database_url, connect_timeout=8, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            for row in fx:
                cur.execute(
                    """
                    INSERT INTO fx_observations
                        (observation_date, instrument, rate, source, source_url)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (observation_date, instrument) DO UPDATE SET
                        rate = EXCLUDED.rate,
                        source = EXCLUDED.source,
                        source_url = EXCLUDED.source_url,
                        imported_at = now()
                    """,
                    (row["date"], row["instrument"], row["rate"], row["source"], row["source_url"]),
                )
            for row in bills:
                cur.execute(
                    """
                    INSERT INTO treasury_bill_observations
                        (auction_date, tenor_days, accepted_rate, price, issue_number, source, source_url)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (auction_date, tenor_days) DO UPDATE SET
                        accepted_rate = EXCLUDED.accepted_rate,
                        price = EXCLUDED.price,
                        issue_number = EXCLUDED.issue_number,
                        source = EXCLUDED.source,
                        source_url = EXCLUDED.source_url,
                        imported_at = now()
                    """,
                    (row["date"], row["tenor_days"], row["rate"], row.get("price"),
                     row.get("issue_number"), row["source"], row["source_url"]),
                )
            status = "success" if fx and bills else "partial"
            details = {
                "fx_error": fx_error,
                "treasury_bill_error": bill_error,
                "fx_latest_date": max((row["date"] for row in fx), default=None),
                "bill_latest_date": max((row["date"] for row in bills), default=None),
            }
            cur.execute(
                """
                INSERT INTO data_refresh_runs
                    (source, status, completed_at, fx_rows_upserted, bill_rows_upserted, details)
                VALUES (%s, %s, now(), %s, %s, %s)
                """,
                (SOURCE, status, len(fx), len(bills), json.dumps(details)),
            )
    return {"fx_rows": len(fx), "bill_rows": len(bills), "status": status}


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] != "/api/refresh":
            self.send_error(404)
            return
        expected = os.environ.get("CRON_SECRET")
        supplied = self.headers.get("Authorization", "")
        if not expected or supplied != "Bearer " + expected:
            self.send_error(401)
            return
        fx, bills = [], []
        fx_error, bill_error = None, None
        try:
            fx = fetch_fx()
        except Exception as exc:
            fx_error = str(exc)[:200]
        try:
            bills, bill_failures = fetch_tbill_results()
            if bill_failures:
                bill_error = "Some CBK PDFs could not be processed: " + str(len(bill_failures))
        except Exception as exc:
            bill_error = str(exc)[:200]
        try:
            result = write_observations(fx, bills, fx_error, bill_error)
            status = 200 if result["status"] == "success" else 503 if result["status"] == "failed" else 207
            payload = {"ok": result["status"] == "success", **result,
                       "fx_error": fx_error, "treasury_bill_error": bill_error}
        except Exception as exc:
            status = 500
            payload = {"ok": False, "error": str(exc)[:200]}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)
