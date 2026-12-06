from pathlib import Path
import sqlite3
import subprocess
import sys
import json
import re
import os
import math
from datetime import datetime, timedelta
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader


BASE = Path(__file__).resolve().parent

APP_DB = BASE / "kenya_financial_analytics.db"
CBK_DB = BASE / "kenya_market.db"

STATUS_FILE = BASE / "cbk_auto_update_status.json"
LOG_FILE = BASE / "cbk_auto_update.log"
DOWNLOAD_DIR = BASE / "cbk_fx_bulletins"

CBK_BULLETIN_INDEX = (
    "https://www.centralbank.go.ke/releases/weekly-bulletin/"
)

CBK_DAILY_RATES_URL = "https://centralbank.go.ke/statistics/treasury-bond-results/"

SOURCE = "Central Bank of Kenya"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 "
        "(Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 "
        "(KHTML, like Gecko) "
        "Chrome/142.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,"
        "application/xml;q=0.9,*/*;q=0.8"
    ),
}

DOWNLOAD_DIR.mkdir(
    exist_ok=True
)


# =========================================================
# LOGGING
# =========================================================

def log(message):

    timestamp = datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    line = f"[{timestamp}] {message}"

    print(line)

    with LOG_FILE.open(
        "a",
        encoding="utf-8"
    ) as f:

        f.write(line + "\n")


def save_status(
    status,
    details=None
):

    payload = {
        "status": status,
        "last_attempt": datetime.now().isoformat(
            timespec="seconds"
        ),
        "details": details or {}
    }

    STATUS_FILE.write_text(
        json.dumps(
            payload,
            indent=2
        ),
        encoding="utf-8"
    )


# =========================================================
# DOWNLOAD CBK BULLETIN INDEX
# =========================================================

def get_bulletin_index():

    response = requests.get(
        CBK_BULLETIN_INDEX,
        headers=HEADERS,
        timeout=60,
        allow_redirects=True
    )

    response.raise_for_status()

    if len(response.text) < 1000:

        raise RuntimeError(
            "CBK weekly bulletin page returned unusable HTML."
        )

    return response.text


# =========================================================
# DISCOVER BULLETIN PDF LINKS
# =========================================================

def parse_date_from_text(text):

    if not text:
        return None

    patterns = [
        r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})",

        r"(\d{1,2})[- ]"
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
        r"[- ,]+(\d{4})",

        r"(\d{1,2})"
        r"(?:-| )"
        r"(January|February|March|April|May|June|July|August|"
        r"September|October|November|December)"
        r"(?:-| |,)+"
        r"(\d{4})"
    ]

    for pattern in patterns:

        match = re.search(
            pattern,
            text,
            flags=re.IGNORECASE
        )

        if not match:
            continue

        groups = match.groups()

        try:

            if len(groups) == 3:

                a, b, c = groups

                if str(b).isdigit():

                    return datetime(
                        int(c),
                        int(b),
                        int(a)
                    )

                month = datetime.strptime(
                    str(b)[:3],
                    "%b"
                ).month

                return datetime(
                    int(c),
                    month,
                    int(a)
                )

        except Exception:
            pass

    return None


def discover_bulletins():

    html = get_bulletin_index()

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    found = []

    for anchor in soup.find_all(
        "a",
        href=True
    ):

        href = anchor.get(
            "href",
            ""
        ).strip()

        label = anchor.get_text(
            " ",
            strip=True
        )

        href_lower = href.lower()

        if ".pdf" not in href_lower:

            continue

        url = requests.compat.urljoin(
            CBK_BULLETIN_INDEX,
            href
        )

        combined = (
            f"{label} {href}"
        )

        date = parse_date_from_text(
            combined
        )

        found.append({
            "date": date,
            "url": url,
            "label": label
        })

    # Remove duplicates.
    unique = {}

    for item in found:

        unique[item["url"]] = item

    found = list(
        unique.values()
    )

    # Sort dated bulletins first.
    found.sort(
        key=lambda x: (
            x["date"] is not None,
            x["date"] or datetime.min
        ),
        reverse=True
    )

    return found


# =========================================================
# DOWNLOAD BULLETIN
# =========================================================

def download_bulletin(
    item,
    index
):

    response = requests.get(
        item["url"],
        headers={
            **HEADERS,
            "Accept": "application/pdf,*/*"
        },
        timeout=60,
        allow_redirects=True
    )

    response.raise_for_status()

    content = response.content

    if not content.startswith(
        b"%PDF"
    ):

        raise RuntimeError(
            "CBK link did not return a PDF."
        )

    filename = (
        f"weekly_bulletin_"
        f"{item['date'].strftime('%Y%m%d') if item['date'] else index}.pdf"
    )

    path = (
        DOWNLOAD_DIR
        /
        filename
    )

    path.write_bytes(
        content
    )

    return path


# =========================================================
# EXTRACT TEXT
# =========================================================

def extract_pdf_text(path):

    reader = PdfReader(
        str(path)
    )

    pages = []

    for page in reader.pages:

        text = page.extract_text()

        if text:

            pages.append(
                text
            )

    return "\n".join(
        pages
    )


# =========================================================
# EXTRACT TABLE 1 FX OBSERVATIONS
# =========================================================

def extract_fx_rows(text):

    text = text.replace(
        "\xa0",
        " "
    )

    text = text.replace(
        "\r",
        "\n"
    )

    # -----------------------------------------------------
    # Match rows such as:
    #
    # 28-Aug-26 129.46 175.83 150.75
    #
    # The summary rows such as "Sep 4-10" do not match.
    # -----------------------------------------------------

    pattern = re.compile(
        r"(?P<date>"
        r"\d{1,2}-"
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
        r"-\d{2}"
        r")"
        r"\s+"
        r"(?P<usd>\d{2,3}\.\d+)"
        r"\s+"
        r"(?P<gbp>\d{2,3}\.\d+)"
        r"\s+"
        r"(?P<eur>\d{2,3}\.\d+)",
        flags=re.IGNORECASE
    )

    rows = []

    for match in pattern.finditer(
        text
    ):

        raw_date = match.group(
            "date"
        )

        try:
            parsed = datetime.strptime(raw_date, "%d-%b-%y")
        except ValueError:
            continue

        usd = float(
            match.group("usd")
        )

        gbp = float(
            match.group("gbp")
        )

        eur = float(
            match.group("eur")
        )

        # Conservative sanity checks.
        if not (
            80 < usd < 200
            and
            100 < gbp < 250
            and
            100 < eur < 200
        ):

            continue

        date_text = parsed.strftime(
            "%Y-%m-%d"
        )

        rows.extend([
            {
                "date": date_text,
                "instrument": "USD/KES",
                "value": usd,
                "source": SOURCE
            },
            {
                "date": date_text,
                "instrument": "GBP/KES",
                "value": gbp,
                "source": SOURCE
            },
            {
                "date": date_text,
                "instrument": "EUR/KES",
                "value": eur,
                "source": SOURCE
            }
        ])

    return rows


# =========================================================
# DATABASE
# =========================================================

def ensure_app_db():

    con = sqlite3.connect(
        APP_DB
    )

    con.execute("""
        CREATE TABLE IF NOT EXISTS market_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date TEXT,
            instrument TEXT,
            price REAL,
            yield REAL,
            volume REAL,
            source TEXT
        )
    """)

    columns = {
        row[1]
        for row in con.execute(
            "PRAGMA table_info(market_data)"
        ).fetchall()
    }

    if "date" not in columns:

        con.execute(
            "ALTER TABLE market_data ADD COLUMN date TEXT"
        )

    if "value" not in columns:

        con.execute(
            "ALTER TABLE market_data ADD COLUMN value REAL"
        )

    con.commit()

    con.close()


def save_fx_history(rows):
    """Upsert dated FX rows using only the Python standard library."""
    if not rows:
        return {"added": 0, "updated": 0}

    # Deduplicate deterministically, keeping the last value supplied for each
    # (date, instrument) pair just as the former dataframe implementation did.
    unique = {}
    for item in rows:
        date_value = str(item.get("date", "")).strip()[:10]
        try:
            parsed_date = datetime.strptime(date_value, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(f"Invalid CBK FX observation date: {date_value!r}") from exc

        instrument = str(item.get("instrument", "")).strip()
        if not instrument:
            raise ValueError("CBK FX row is missing its instrument.")
        try:
            value = float(item.get("value"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid CBK FX value for {instrument}.") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"CBK FX value for {instrument} must be finite and positive.")

        normalized_date = parsed_date.strftime("%Y-%m-%d")
        unique[(normalized_date, instrument)] = (normalized_date, instrument, value)

    ensure_app_db()
    con = sqlite3.connect(APP_DB)
    added = 0
    updated = 0

    try:
        for date_value, instrument, value in unique.values():
            existing = con.execute("""
                SELECT id
                FROM market_data
                WHERE trade_date = ?
                  AND instrument = ?
                  AND source = ?
                LIMIT 1
            """, (date_value, instrument, SOURCE)).fetchone()

            if existing:
                con.execute("""
                    UPDATE market_data
                    SET price = ?, date = ?, value = ?
                    WHERE id = ?
                """, (value, date_value, value, existing[0]))
                updated += 1
            else:
                con.execute("""
                    INSERT INTO market_data
                    (
                        trade_date, instrument, price, yield, volume,
                        source, date, value
                    )
                    VALUES (?, ?, ?, NULL, NULL, ?, ?, ?)
                """, (
                    date_value, instrument, value, SOURCE, date_value, value
                ))
                added += 1

        con.commit()
    finally:
        con.close()

    return {"added": added, "updated": updated}

# =========================================================
# GET LATEST N BULLETINS
# =========================================================

def parse_current_daily_fx_page(markup, source_url, *, as_of=None):
    """Parse CBK's current daily FX summary or its dated exchange-rate table."""
    parsed_url = urlparse(source_url)
    if parsed_url.scheme != "https" or parsed_url.hostname not in {"centralbank.go.ke", "www.centralbank.go.ke"}:
        raise RuntimeError("CBK New Rates resolved outside the official HTTPS CBK domain.")

    soup = BeautifulSoup(markup, "html.parser")
    currency_map = {
        "US DOLLAR": "USD/KES",
        "STG POUND": "GBP/KES",
        "STERLING POUND": "GBP/KES",
        "EURO": "EUR/KES",
    }
    observations = {}

    # First prefer the detailed, explicitly dated table where it is present in
    # server-rendered HTML.
    for table in soup.find_all("table"):
        for row in table.find_all("tr"):
            cells = [
                cell.get_text(" ", strip=True)
                for cell in row.find_all(["th", "td"])
            ]
            if len(cells) < 3:
                continue

            observed = parse_date_from_text(cells[0])
            currency = re.sub(r"\s+", " ", cells[1].upper()).strip()
            instrument = currency_map.get(currency)
            if observed is None or instrument is None:
                continue

            try:
                value = float(re.sub(r"[^0-9.\-]", "", cells[2]))
            except ValueError:
                continue

            limits = {
                "USD/KES": (80, 200),
                "GBP/KES": (100, 250),
                "EUR/KES": (100, 200),
            }
            low, high = limits[instrument]
            if not low < value < high:
                continue

            observation_date = observed.strftime("%Y-%m-%d")
            observations[(observation_date, instrument)] = {
                "date": observation_date,
                "instrument": instrument,
                "value": value,
                "source": SOURCE,
            }

    required = {"USD/KES", "GBP/KES", "EUR/KES"}
    latest = {}
    latest_date = None
    if observations:
        latest_date = max(key[0] for key in observations)
        latest = {
            instrument: row
            for (row_date, instrument), row in observations.items()
            if row_date == latest_date
        }

    # CBK's current New Rates page also publishes a small dated daily summary.
    # Use it when the DataTable rows are client-rendered and absent in HTML.
    if set(latest) != required:
        page_text = soup.get_text(" ", strip=True)
        section_match = re.search(
            r"Daily\s+KES\s+Exchange\s+Rates(.*?)(?:\bMore\b|\bKey\s+Rates\b|\bQuick\s*Links\b|\bAuction\s+Results\b)",
            page_text,
            re.IGNORECASE | re.DOTALL,
        )
        section = section_match.group(1) if section_match else page_text
        posted_match = re.search(
            r"Posted\s+On\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})",
            page_text,
            re.IGNORECASE,
        )
        if not posted_match:
            posted_match = re.search(
                r"View\s+More\s+Exchange\s+Rates\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})",
                page_text,
                re.IGNORECASE,
            )
        posted_date = parse_date_from_text(posted_match.group(1)) if posted_match else None

        summary_patterns = {
            "USD/KES": r"\bUS\s+DOLLAR\s*(?:\|\s*|:\s*|\s+)([0-9][0-9,]*(?:\.[0-9]+)?)",
            "GBP/KES": r"\b(?:STG|STERLING)\s+POUND\s*(?:\|\s*|:\s*|\s+)([0-9][0-9,]*(?:\.[0-9]+)?)",
            "EUR/KES": r"\bEURO\s*(?:\|\s*|:\s*|\s+)([0-9][0-9,]*(?:\.[0-9]+)?)",
        }
        summary = {}
        if posted_date:
            for instrument, pattern in summary_patterns.items():
                match = re.search(pattern, section, re.IGNORECASE)
                if not match:
                    summary = {}
                    break
                try:
                    value = float(match.group(1).replace(",", ""))
                except ValueError:
                    summary = {}
                    break
                low, high = {
                    "USD/KES": (80, 200),
                    "GBP/KES": (100, 250),
                    "EUR/KES": (100, 200),
                }[instrument]
                if not low < value < high:
                    summary = {}
                    break
                date_text = posted_date.strftime("%Y-%m-%d")
                summary[instrument] = {
                    "date": date_text,
                    "instrument": instrument,
                    "value": value,
                    "source": SOURCE,
                }
        if set(summary) == required:
            latest = summary
            latest_date = next(iter(summary.values()))["date"]

    if set(latest) != required or not latest_date:
        title = soup.title.get_text(" ", strip=True) if soup.title else "(no HTML title)"
        preview = re.sub(r"\s+", " ", page_text)[:700]
        raise RuntimeError(
            "CBK New Rates did not return a complete dated USD/KES, GBP/KES and EUR/KES set. "
            f"Page title: {title!r}; text preview: {preview!r}"
        )

    parsed_date = datetime.strptime(latest_date, "%Y-%m-%d").date()
    age_days = ((as_of or datetime.now().date()) - parsed_date).days
    if age_days < 0 or age_days > 4:
        raise RuntimeError(
            f"Latest CBK New Rates observation is stale or future-dated: "
            f"{latest_date} ({age_days} days old)."
        )

    return [latest[pair] for pair in ("USD/KES", "GBP/KES", "EUR/KES")]


def fetch_current_daily_fx_rows():
    failures = []
    # The dedicated New Rates page is preferred; the Visualization endpoint
    # is the official summary fallback used when the detailed table is loaded
    # client-side and is not present in the initial HTML response.
    for url in (
        CBK_DAILY_RATES_URL,
        "https://www.centralbank.go.ke/visualization/",
    ):
        try:
            response = requests.get(
                url,
                headers=HEADERS,
                timeout=60,
                allow_redirects=True,
            )
            response.raise_for_status()
            return parse_current_daily_fx_page(response.text, response.url)
        except Exception as error:
            failures.append(f"{url}: {type(error).__name__}: {error}")

    raise RuntimeError(
        "CBK daily FX endpoints could not provide a complete fresh currency set. "
        + " | ".join(failures)
    )


def update_fx_from_bulletins():
    # Use the current official daily rates page first. The old weekly-bulletin
    # index is retained only as a dated fallback for temporary page outages.
    try:
        rows = fetch_current_daily_fx_rows()
        result = save_fx_history(rows)
        log(f"CBK New Rates FX refresh succeeded: {len(rows)} latest currency observations.")
        return {
            "source": "CBK New Rates",
            "bulletins_processed": 0,
            "observations_seen": len(rows),
            "added": result["added"],
            "updated": result["updated"],
        }
    except Exception as primary_error:
        log(
            "CBK New Rates page unavailable or invalid; trying dated weekly bulletins: "
            f"{type(primary_error).__name__}: {primary_error}"
        )

    bulletins = discover_bulletins()
    if not bulletins:
        raise RuntimeError(
            "CBK New Rates failed and no CBK weekly bulletin PDFs were discovered."
        )

    # Overlap recent bulletins so a transient failed run does not create a gap.
    recent = bulletins[:4]
    log(f"CBK bulletins discovered: {len(bulletins)}; processing newest {len(recent)}.")

    rows = []
    processed = 0
    for index, item in enumerate(recent, start=1):
        try:
            label = item["label"] or item["url"]
            log(f"FX bulletin {index}: {label}")
            path = download_bulletin(item, index)
            pdf_text = extract_pdf_text(path)
            extracted = extract_fx_rows(pdf_text)
            log(f"  Extracted {len(extracted)} dated observations.")
            rows.extend(extracted)
            processed += 1
        except Exception as error:
            log(f"  Bulletin skipped: {error}")

    if not rows:
        raise RuntimeError("No daily FX observations were extracted from the recent CBK bulletins.")

    latest_date = max(row["date"] for row in rows)
    latest_rows = [row for row in rows if row["date"] == latest_date]
    required = {"USD/KES", "GBP/KES", "EUR/KES"}
    if {row["instrument"] for row in latest_rows} != required:
        raise RuntimeError(f"Latest CBK bulletin FX date {latest_date} is missing one or more required currency pairs.")

    parsed_date = datetime.strptime(latest_date, "%Y-%m-%d").date()
    age_days = (datetime.now().date() - parsed_date).days
    if age_days < 0 or age_days > 4:
        raise RuntimeError(f"Latest CBK bulletin FX observation is stale or future-dated: {latest_date} ({age_days} days old).")

    result = save_fx_history(rows)
    return {
        "source": "CBK weekly-bulletin fallback",
        "bulletins_processed": processed,
        "observations_seen": len(rows),
        "latest_observation_date": latest_date,
        "added": result["added"],
        "updated": result["updated"],
    }

# =========================================================
# EXISTING T-BILL IMPORTER
# =========================================================

def run_tbill_importer():

    script = BASE / "cbk_auto_importer.py"

    if not script.exists():

        log(
            "Treasury Bill importer not found."
        )

        return False

    log(
        "Running official CBK Treasury Bill importer..."
    )

    try:

        result = subprocess.run(
            [
                sys.executable,
                str(script)
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180
        )

        if result.returncode != 0:

            log(
                "Treasury Bill importer returned an error."
            )

            if result.stderr:

                log(
                    result.stderr[-3000:]
                )

            return False

        if result.stdout:

            for line in result.stdout.splitlines()[-20:]:

                if line.strip():

                    log(
                        "  " + line
                    )

        return True

    except Exception as error:

        log(
            f"Treasury Bill importer failed: {error}"
        )

        return False


# =========================================================
# SYNC TREASURY BILLS
# =========================================================

def sync_treasury_bills():

    if not CBK_DB.exists():

        log(
            "kenya_market.db not found."
        )

        return 0

    source = sqlite3.connect(
        CBK_DB
    )

    try:

        exists = source.execute("""
            SELECT COUNT(*)
            FROM sqlite_master
            WHERE type='table'
              AND name='treasury_bill_rates'
        """).fetchone()[0]

        if not exists:

            return 0

        rows = source.execute("""
            SELECT
                auction_date,
                tenor_days,
                rate
            FROM treasury_bill_rates
            WHERE tenor_days IN (91,182,364)
        """).fetchall()

    finally:

        source.close()

    if not rows:

        return 0

    con = sqlite3.connect(
        APP_DB
    )

    try:

        # Ensure table exists.
        con.execute("""
            CREATE TABLE IF NOT EXISTS treasury_bills (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                auction_date TEXT,
                tenor_days INTEGER,
                accepted_rate REAL,
                price REAL,
                amount_offered REAL,
                amount_accepted REAL,
                source TEXT
            )
        """)

        synced = 0

        for auction_date, tenor, rate in rows:

            if not auction_date or rate is None:
                continue

            rate = float(rate)

            if rate > 1:
                rate /= 100.0

            price = (
                100.0
                /
                (
                    1.0
                    +
                    rate * int(tenor) / 365.0
                )
            )

            existing = con.execute("""
                SELECT id
                FROM treasury_bills
                WHERE auction_date = ?
                  AND tenor_days = ?
                  AND source = ?
                LIMIT 1
            """, (
                auction_date,
                int(tenor),
                SOURCE
            )).fetchone()

            if existing:

                con.execute("""
                    UPDATE treasury_bills
                    SET
                        accepted_rate = ?,
                        price = ?
                    WHERE id = ?
                """, (
                    rate,
                    price,
                    existing[0]
                ))

            else:

                con.execute("""
                    INSERT INTO treasury_bills
                    (
                        auction_date,
                        tenor_days,
                        accepted_rate,
                        price,
                        source
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    auction_date,
                    int(tenor),
                    rate,
                    price,
                    SOURCE
                ))

            synced += 1

        con.commit()

    finally:

        con.close()

    return synced


def treasury_bill_feed_freshness():
    """Check the latest complete CBK auction date already stored in the importer DB."""
    if not CBK_DB.exists():
        return {"fresh": False, "latest_auction_date": None, "tenor_count": 0}

    source = sqlite3.connect(CBK_DB)
    try:
        exists = source.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='treasury_bill_rates'"
        ).fetchone()[0]
        if not exists:
            return {"fresh": False, "latest_auction_date": None, "tenor_count": 0}

        row = source.execute("""
            SELECT auction_date, COUNT(DISTINCT tenor_days)
            FROM treasury_bill_rates
            WHERE tenor_days IN (91, 182, 364)
              AND date(auction_date) <= date('now')
            GROUP BY auction_date
            ORDER BY auction_date DESC
            LIMIT 1
        """).fetchone()
    finally:
        source.close()

    if not row or not row[0]:
        return {"fresh": False, "latest_auction_date": None, "tenor_count": 0}

    latest_date = datetime.strptime(str(row[0])[:10], "%Y-%m-%d").date()
    age_days = (datetime.now().date() - latest_date).days
    tenor_count = int(row[1] or 0)
    return {
        "fresh": 0 <= age_days <= 14 and tenor_count == 3,
        "latest_auction_date": latest_date.isoformat(),
        "age_days": age_days,
        "tenor_count": tenor_count,
    }


# =========================================================
# MAIN
# =========================================================

def run():

    log("=" * 70)
    log("KENYA FINANCIAL ANALYTICS - CBK AUTOMATIC UPDATE")
    log("=" * 70)

    details = {}

    # -----------------------------------------------------
    # FX HISTORY
    # -----------------------------------------------------

    try:

        fx_result = update_fx_from_bulletins()

        details.update({
            "fx_source": "CBK Weekly Bulletins",
            **{
                f"fx_{key}": value
                for key, value in fx_result.items()
            }
        })

        log(
            f"FX update complete: "
            f"{fx_result}"
        )

        fx_ok = True

    except Exception as error:

        details["fx_error"] = str(error)

        log(
            f"FX update failed: {error}"
        )

        fx_ok = False

    # -----------------------------------------------------
    # TREASURY BILLS
    # -----------------------------------------------------

    tb_import_ok = run_tbill_importer()

    details[
        "tbill_importer"
    ] = tb_import_ok

    try:

        synced = sync_treasury_bills()

        details[
            "tbill_synced"
        ] = synced

        log(
            f"Treasury Bill synchronization: "
            f"{synced} records."
        )

        tbill_freshness = treasury_bill_feed_freshness()
        details["tbill_freshness"] = tbill_freshness
        tb_ok = bool(tbill_freshness["fresh"])
        if not tb_ok:
            log(
                "Treasury Bill feed is not current: "
                f"latest={tbill_freshness.get('latest_auction_date')}, "
                f"tenors={tbill_freshness.get('tenor_count')}, "
                f"age_days={tbill_freshness.get('age_days')}"
            )

    except Exception as error:

        details[
            "tbill_error"
        ] = str(error)

        log(
            f"Treasury Bill sync failed: {error}"
        )

        tb_ok = tb_import_ok

    # -----------------------------------------------------
    # FINAL STATUS
    # -----------------------------------------------------

    if fx_ok and tb_ok:
        final_status = "SUCCESS"
        log("AUTOMATIC CBK UPDATE FINISHED: FX and Treasury Bill feeds are current.")
    elif fx_ok or tb_ok:
        final_status = "PARTIAL"
        log("AUTOMATIC CBK UPDATE PARTIAL: one feed is current and at least one feed needs attention.")
    else:
        final_status = "FAILED"
        log("AUTOMATIC CBK UPDATE FAILED: no feed passed its freshness check.")

    save_status(final_status, details)
    return final_status == "SUCCESS"


if __name__ == "__main__":
    raise SystemExit(0 if run() else 1)
