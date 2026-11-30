import io
import json
import math
import os
import tempfile
from datetime import date, datetime, time, timezone
from http.server import BaseHTTPRequestHandler

import psycopg
import xlsxwriter
from psycopg.rows import dict_row
from workbook_assets import POWER_QUERY_M, VBA_PROJECT


NAVY = "#102A43"
TEAL = "#087F8C"
BLUE = "#356BB3"
GOLD = "#D5A43B"
RED = "#C45151"
GREEN = "#16835D"
INK = "#243B53"
MUTED = "#627D98"
PALE = "#F3F6F9"
PALE_BLUE = "#EAF1F8"
PALE_TEAL = "#E7F3F3"
PALE_GOLD = "#FBF5E8"
WHITE = "#FFFFFF"


def sample_std(values):
    if len(values) < 2:
        return 0.0
    avg = sum(values) / len(values)
    return (sum((x - avg) ** 2 for x in values) / (len(values) - 1)) ** 0.5


def max_drawdown(levels):
    peak = None
    worst = 0.0
    for value in levels:
        peak = value if peak is None else max(peak, value)
        if peak:
            worst = min(worst, value / peak - 1)
    return worst


def median(values):
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def historical_tail_metrics(daily_changes):
    """Nearest-rank 5th percentile and average worst 5% of observed daily quote changes.

    These are available only with at least 20 observations. They describe the
    FX quote sample, not portfolio VaR or an investor's expected loss.
    """
    if len(daily_changes) < 20:
        return None, None
    ordered = sorted(float(value) for value in daily_changes)
    tail_count = max(1, math.ceil(len(ordered) * 0.05))
    tail = ordered[:tail_count]
    return ordered[tail_count - 1], sum(tail) / len(tail)


def as_date(value):
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def load_report_data():
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    with psycopg.connect(database_url, connect_timeout=8, row_factory=dict_row) as conn:
        fx = conn.execute(
            """
            WITH ranked_fx AS (
                SELECT observation_date, instrument, rate, source, source_url, imported_at,
                       ROW_NUMBER() OVER (
                           PARTITION BY instrument
                           ORDER BY observation_date DESC
                       ) AS row_number
                FROM fx_observations
                WHERE instrument IN ('USD/KES', 'GBP/KES', 'EUR/KES')
            )
            SELECT observation_date, instrument, rate, source, source_url, imported_at
            FROM ranked_fx
            WHERE row_number <= 2000
            ORDER BY observation_date, instrument
            """
        ).fetchall()
        bills = conn.execute(
            """
            WITH ranked_bills AS (
                SELECT auction_date, tenor_days, accepted_rate, price,
                       amount_offered, amount_accepted, issue_number,
                       source, source_url, imported_at,
                       ROW_NUMBER() OVER (
                           PARTITION BY tenor_days
                           ORDER BY auction_date DESC
                       ) AS row_number
                FROM treasury_bill_observations
                WHERE tenor_days IN (91, 182, 364)
            )
            SELECT auction_date, tenor_days, accepted_rate, price,
                   amount_offered, amount_accepted, issue_number,
                   source, source_url, imported_at
            FROM ranked_bills
            WHERE row_number <= 2000
            ORDER BY auction_date, tenor_days
            """
        ).fetchall()
        refreshes = conn.execute(
            """
            SELECT source, status, started_at, completed_at,
                   fx_rows_upserted, bill_rows_upserted, details
            FROM data_refresh_runs
            ORDER BY started_at DESC
            LIMIT 1
            """
        ).fetchone()
    return fx, bills, refreshes


def build_workbook(fx, bills, refresh, macro_enabled=False):
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True})
    if macro_enabled:
        workbook.add_vba_project(io.BytesIO(VBA_PROJECT), is_stream=True)
    workbook.set_properties({
        "title": "Kenya Financial Analytics — Market Research Report",
        "subject": "Central Bank of Kenya foreign exchange and Treasury bill observations",
        "author": "Kenya Financial Analytics",
        "company": "Kenya Financial Analytics",
        "category": "Market Research",
        "keywords": "Kenya, CBK, foreign exchange, Treasury bills, market research",
        "comments": "Generated from the application's stored CBK market observations.",
    })
    workbook.set_calc_mode("auto")
    start_page = workbook.add_worksheet("Start Here")

    fmt = {}
    fmt["title"] = workbook.add_format({
        "bold": True, "font_name": "Aptos Display", "font_size": 22,
        "font_color": WHITE, "bg_color": NAVY, "valign": "vcenter",
    })
    fmt["subtitle"] = workbook.add_format({
        "font_name": "Aptos", "font_size": 10, "font_color": "#D7E3ED",
        "bg_color": NAVY, "valign": "vcenter",
    })
    fmt["section"] = workbook.add_format({
        "bold": True, "font_name": "Aptos", "font_size": 11,
        "font_color": WHITE, "bg_color": TEAL, "valign": "vcenter",
    })
    fmt["kpi_label"] = workbook.add_format({
        "bold": True, "font_size": 9, "font_color": MUTED,
        "bg_color": PALE, "align": "center", "valign": "vcenter",
        "bottom": 0,
    })
    fmt["kpi_value"] = workbook.add_format({
        "bold": True, "font_name": "Aptos Display", "font_size": 19,
        "font_color": NAVY, "bg_color": PALE, "align": "center",
        "valign": "vcenter", "num_format": '#,##0;[Red](#,##0);-',
    })
    fmt["kpi_date"] = workbook.add_format({
        "font_size": 9, "font_color": MUTED, "bg_color": PALE,
        "align": "center", "valign": "vcenter",
    })
    fmt["meta_label"] = workbook.add_format({"bold": True, "font_color": MUTED, "font_size": 9})
    fmt["meta_value"] = workbook.add_format({"font_color": INK, "font_size": 9})
    fmt["body"] = workbook.add_format({"font_color": INK, "font_size": 9, "valign": "vcenter"})
    fmt["body_wrap"] = workbook.add_format({"font_color": INK, "font_size": 9, "text_wrap": True, "valign": "top"})
    fmt["date"] = workbook.add_format({"font_color": INK, "font_size": 9, "num_format": "dd-mmm-yyyy"})
    fmt["num"] = workbook.add_format({"font_color": INK, "font_size": 9, "num_format": '#,##0.0000;[Red](#,##0.0000);-'})
    fmt["integer"] = workbook.add_format({"font_color": INK, "font_size": 9, "num_format": '#,##0;[Red](#,##0);-'})
    fmt["kes"] = workbook.add_format({"font_color": INK, "font_size": 9, "num_format": '"KES " #,##0.00;[Red]("KES " #,##0.00);-'})
    fmt["pct"] = workbook.add_format({"font_color": INK, "font_size": 9, "num_format": '0.00%;[Red](0.00%);-'})
    fmt["yield"] = workbook.add_format({"font_color": INK, "font_size": 9, "num_format": '0.0000%;[Red](0.0000%);-'})
    fmt["hyperlink"] = workbook.add_format({"font_color": BLUE, "underline": True, "font_size": 9})
    fmt["note"] = workbook.add_format({
        "font_color": MUTED, "font_size": 9, "text_wrap": True,
        "bg_color": PALE_BLUE, "valign": "top",
    })
    fmt["good"] = workbook.add_format({"font_color": GREEN, "bg_color": "#E8F5EE", "num_format": '0.00%;[Red](0.00%);-'})
    fmt["bad"] = workbook.add_format({"font_color": RED, "bg_color": "#FCEBEC", "num_format": '0.00%;[Red](0.00%);-'})
    fmt["small"] = workbook.add_format({"font_color": MUTED, "font_size": 8, "text_wrap": True, "valign": "top"})

    pairs = ("USD/KES", "GBP/KES", "EUR/KES")
    by_pair = {
        pair: [row for row in fx if row["instrument"] == pair]
        for pair in pairs
    }
    fx_stats = []
    for pair in pairs:
        rows = sorted(by_pair[pair], key=lambda row: as_date(row["observation_date"]))
        levels = [float(row["rate"]) for row in rows]
        daily_changes = []
        for index in range(1, len(rows)):
            previous = levels[index - 1]
            if previous:
                daily_changes.append({
                    "date": as_date(rows[index]["observation_date"]),
                    "value": levels[index] / previous - 1,
                })
        daily_returns = [item["value"] for item in daily_changes]
        lower_tail, average_worst_tail = historical_tail_metrics(daily_returns)
        best_day = max(daily_changes, key=lambda item: item["value"]) if daily_changes else None
        worst_day = min(daily_changes, key=lambda item: item["value"]) if daily_changes else None
        fx_stats.append({
            "pair": pair,
            "first_date": as_date(rows[0]["observation_date"]) if rows else None,
            "latest_date": as_date(rows[-1]["observation_date"]) if rows else None,
            "latest": levels[-1] if levels else None,
            "change": levels[-1] / levels[0] - 1 if len(levels) > 1 and levels[0] else None,
            "mean_daily_change": sum(daily_returns) / len(daily_returns) if daily_returns else None,
            "volatility": sample_std(daily_returns) * (252 ** 0.5) if len(daily_returns) > 1 else None,
            "drawdown": max_drawdown(levels) if levels else None,
            "best_daily_change": best_day["value"] if best_day else None,
            "best_daily_date": best_day["date"] if best_day else None,
            "worst_daily_change": worst_day["value"] if worst_day else None,
            "worst_daily_date": worst_day["date"] if worst_day else None,
            "lower_tail_5pct": lower_tail,
            "average_worst_5pct": average_worst_tail,
            "daily_observations": len(daily_returns),
            "observations": len(rows),
        })

    latest_fx_date = max((row["latest_date"] for row in fx_stats if row["latest_date"]), default=None)
    latest_bill_date = max((as_date(row["auction_date"]) for row in bills), default=None)
    latest_bills = [
        row for row in bills
        if latest_bill_date and as_date(row["auction_date"]) == latest_bill_date
    ]

    tenor_stats = []
    for tenor in (91, 182, 364):
        rows = sorted(
            [row for row in bills if int(row["tenor_days"]) == tenor],
            key=lambda row: as_date(row["auction_date"]),
        )
        yields = [float(row["accepted_rate"]) for row in rows]
        latest = rows[-1] if rows else None
        previous = rows[-2] if len(rows) > 1 else None
        amount_rows = [
            row for row in rows
            if row["amount_offered"] is not None
            and row["amount_accepted"] is not None
            and float(row["amount_offered"]) > 0
        ]
        total_offered = sum(float(row["amount_offered"]) for row in amount_rows)
        total_accepted = sum(float(row["amount_accepted"]) for row in amount_rows)
        latest_price = None
        if latest:
            latest_rate = float(latest["accepted_rate"])
            latest_price = (
                float(latest["price"])
                if latest["price"] is not None
                else 100 / (1 + latest_rate * tenor / 365)
            )
        tenor_stats.append({
            "tenor": tenor,
            "observations": len(rows),
            "first_date": as_date(rows[0]["auction_date"]) if rows else None,
            "latest_date": as_date(latest["auction_date"]) if latest else None,
            "latest_yield": float(latest["accepted_rate"]) if latest else None,
            "previous_yield": float(previous["accepted_rate"]) if previous else None,
            "change_vs_previous": (
                float(latest["accepted_rate"]) - float(previous["accepted_rate"])
                if latest and previous else None
            ),
            "mean_yield": sum(yields) / len(yields) if yields else None,
            "median_yield": median(yields),
            "minimum_yield": min(yields) if yields else None,
            "maximum_yield": max(yields) if yields else None,
            "latest_price": latest_price,
            "latest_issue": latest["issue_number"] if latest else None,
            "total_offered": total_offered if amount_rows else None,
            "total_accepted": total_accepted if amount_rows else None,
            "accepted_offered_ratio": total_accepted / total_offered if total_offered else None,
        })

    latest_curve = {
        int(row["tenor_days"]): float(row["accepted_rate"])
        for row in latest_bills
    }
    curve_spread = (
        latest_curve[364] - latest_curve[91]
        if 91 in latest_curve and 364 in latest_curve else None
    )
    if curve_spread is None:
        curve_reading = "Not available: both 91-day and 364-day observations are required on the same auction date."
    elif curve_spread > 0.0000001:
        curve_reading = "Upward slope: the 364-day accepted yield is above the 91-day yield."
    elif curve_spread < -0.0000001:
        curve_reading = "Downward slope: the 364-day accepted yield is below the 91-day yield."
    else:
        curve_reading = "Approximately flat: the 91-day and 364-day accepted yields are very close."
    retrieved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    status = (refresh or {}).get("status", "No import recorded")
    source = (refresh or {}).get("source", "Not recorded")
    last_import = (refresh or {}).get("completed_at")
    if last_import:
        if getattr(last_import, "tzinfo", None):
            last_import = last_import.astimezone(timezone.utc).replace(tzinfo=None)

    # Executive Summary
    summary = workbook.add_worksheet("Executive Summary")
    summary.hide_gridlines(2)
    summary.set_tab_color(TEAL)
    summary.set_zoom(90)
    summary.set_column("A:A", 15)
    summary.set_column("B:B", 14)
    summary.set_column("C:C", 14)
    summary.set_column("D:D", 14)
    summary.set_column("E:E", 14)
    summary.set_column("F:F", 14)
    summary.set_column("G:G", 16)
    summary.set_column("H:H", 18)
    summary.set_column("I:I", 3)
    summary.set_column("J:Q", 12)
    summary.set_row(0, 28)
    summary.set_row(1, 16)
    summary.merge_range("A1:H1", "KENYA FINANCIAL ANALYTICS", fmt["title"])
    summary.merge_range("A2:H2", "MARKET RESEARCH REPORT  /  KENYAN MARKETS  /  CBK SOURCE DATA", fmt["subtitle"])
    summary.merge_range("A3:H3", "Market report generated " + retrieved_at.strftime("%d %B %Y, %H:%M UTC"), fmt["small"])

    def kpi(label, value, note, first_col, last_col, number_format=None):
        summary.merge_range(4, first_col, 4, last_col, label.upper(), fmt["kpi_label"])
        value_format = fmt["kpi_value"]
        if number_format:
            value_format = workbook.add_format({
                "bold": True, "font_name": "Aptos Display", "font_size": 19,
                "font_color": NAVY, "bg_color": PALE, "align": "center",
                "valign": "vcenter", "num_format": number_format,
            })
        summary.merge_range(5, first_col, 6, last_col, value if value is not None else "—", value_format)
        summary.merge_range(7, first_col, 7, last_col, note, fmt["kpi_date"])

    summary.set_row(4, 18)
    summary.set_row(5, 23)
    summary.set_row(6, 14)
    summary.set_row(7, 20)
    kpi("FX observations", len(fx), "Three tracked KES currency pairs", 0, 1)
    kpi("Treasury bill records", len(bills), "91 / 182 / 364-day CBK auctions", 2, 3)
    kpi("Latest FX date", latest_fx_date.strftime("%d %b %Y") if latest_fx_date else "—", "Most recent stored CBK FX date", 4, 5)
    kpi("Latest auction date", latest_bill_date.strftime("%d %b %Y") if latest_bill_date else "—", "Most recent stored Treasury auction", 6, 7)

    summary.merge_range("A10:H10", "FOREIGN EXCHANGE PERFORMANCE", fmt["section"])
    fx_headers = ["Pair", "First date", "Latest date", "Latest rate (KES / unit)", "Cumulative change", "Annualised volatility", "Max drawdown", "Observations"]
    for col, header in enumerate(fx_headers):
        summary.write(10, col, header, workbook.add_format({
            "bold": True, "font_color": WHITE, "bg_color": NAVY,
            "font_size": 9, "text_wrap": True, "valign": "vcenter",
            "bottom": 1, "bottom_color": TEAL,
        }))
    for idx, stat in enumerate(fx_stats, start=11):
        summary.write(idx, 0, stat["pair"], fmt["body"])
        summary.write_datetime(idx, 1, datetime.combine(stat["first_date"], time.min), fmt["date"]) if stat["first_date"] else summary.write(idx, 1, "—", fmt["body"])
        summary.write_datetime(idx, 2, datetime.combine(stat["latest_date"], time.min), fmt["date"]) if stat["latest_date"] else summary.write(idx, 2, "—", fmt["body"])
        summary.write_number(idx, 3, stat["latest"], fmt["num"]) if stat["latest"] is not None else summary.write(idx, 3, "—", fmt["body"])
        summary.write_number(idx, 4, stat["change"], fmt["pct"]) if stat["change"] is not None else summary.write(idx, 4, "—", fmt["body"])
        summary.write_number(idx, 5, stat["volatility"], fmt["pct"]) if stat["volatility"] is not None else summary.write(idx, 5, "—", fmt["body"])
        summary.write_number(idx, 6, stat["drawdown"], fmt["pct"]) if stat["drawdown"] is not None else summary.write(idx, 6, "—", fmt["body"])
        summary.write_number(idx, 7, stat["observations"], fmt["integer"])
    summary.conditional_format("E12:G14", {"type": "3_color_scale", "min_color": "#E8F5EE", "mid_color": "#FFF4D6", "max_color": "#FCEBEC"})

    summary.merge_range("A17:H17", "LATEST TREASURY BILL AUCTION", fmt["section"])
    tbill_headers = ["Tenor", "Auction date", "Accepted yield", "Price / KES 100*", "Issue number", "Amount offered (KES)", "Amount accepted (KES)", "Source"]
    for col, header in enumerate(tbill_headers):
        summary.write(17, col, header, workbook.add_format({
            "bold": True, "font_color": WHITE, "bg_color": NAVY,
            "font_size": 9, "text_wrap": True, "valign": "vcenter",
        }))
    for idx, row in enumerate(sorted(latest_bills, key=lambda x: x["tenor_days"]), start=18):
        auction_date = as_date(row["auction_date"])
        rate = float(row["accepted_rate"])
        price = float(row["price"]) if row["price"] is not None else 100 / (1 + rate * int(row["tenor_days"]) / 365)
        summary.write_number(idx, 0, int(row["tenor_days"]), fmt["integer"])
        summary.write_datetime(idx, 1, datetime.combine(auction_date, time.min), fmt["date"])
        summary.write_number(idx, 2, rate, fmt["yield"])
        summary.write_number(idx, 3, price, fmt["num"])
        summary.write(idx, 4, row["issue_number"] or "—", fmt["body"])
        if row["amount_offered"] is not None:
            summary.write_number(idx, 5, float(row["amount_offered"]), fmt["kes"])
        else:
            summary.write(idx, 5, "—", fmt["body"])
        if row["amount_accepted"] is not None:
            summary.write_number(idx, 6, float(row["amount_accepted"]), fmt["kes"])
        else:
            summary.write(idx, 6, "—", fmt["body"])
        summary.write(idx, 7, row["source"], fmt["body"])
    summary.merge_range("A23:H23", "* Price per KES 100 is taken from the stored CBK result where available; otherwise it is calculated as 100 ÷ (1 + accepted yield × tenor / 365). It is a model comparison, not a dealer quote.", fmt["note"])
    summary.set_row(22, 34)
    summary.merge_range("A25:H25", "DATA PROVENANCE & CONTROL", fmt["section"])
    summary.write("A26", "Stored source", fmt["meta_label"])
    summary.merge_range("B26:D26", "Central Bank of Kenya official market publications", fmt["meta_value"])
    summary.write("E26", "Last import status", fmt["meta_label"])
    summary.merge_range("F26:H26", str(status).upper(), fmt["meta_value"])
    summary.write("A27", "Import source", fmt["meta_label"])
    summary.merge_range("B27:D27", str(source), fmt["meta_value"])
    summary.write("E27", "Last completed import (UTC)", fmt["meta_label"])
    summary.merge_range("F27:H27", last_import.strftime("%d %b %Y %H:%M") if last_import else "Not yet recorded", fmt["meta_value"])
    summary.merge_range("A29:H30", "Interpretation: KES per foreign-currency unit is the quote convention. A rise in a pair's rate means more shillings per unit of foreign currency. FX cumulative change and volatility describe the stored sample only; neither is a forecast. Missing dates are not filled.", fmt["note"])
    summary.set_row(28, 28)
    summary.set_row(29, 18)

    # Hidden aligned series used by charts, with missing observations left blank.
    chart_data = workbook.add_worksheet("Chart Data")
    chart_data.hide()
    chart_data.write_row(0, 0, ["Observation date", *pairs])
    all_fx_dates = sorted({as_date(row["observation_date"]) for row in fx})
    fx_lookup = {(as_date(row["observation_date"]), row["instrument"]): float(row["rate"]) for row in fx}
    for row_idx, observation_date in enumerate(all_fx_dates, start=1):
        chart_data.write_datetime(row_idx, 0, datetime.combine(observation_date, time.min))
        for col_idx, pair in enumerate(pairs, start=1):
            value = fx_lookup.get((observation_date, pair))
            if value is not None:
                chart_data.write_number(row_idx, col_idx, value)
    chart_data.write_row(0, 5, ["Auction date", "91-day", "182-day", "364-day"])
    all_bill_dates = sorted({as_date(row["auction_date"]) for row in bills})
    bill_lookup = {(as_date(row["auction_date"]), int(row["tenor_days"])): float(row["accepted_rate"]) for row in bills}
    for row_idx, auction_date in enumerate(all_bill_dates, start=1):
        chart_data.write_datetime(row_idx, 5, datetime.combine(auction_date, time.min))
        for col_idx, tenor_value in enumerate((91, 182, 364), start=6):
            value = bill_lookup.get((auction_date, tenor_value))
            if value is not None:
                chart_data.write_number(row_idx, col_idx, value)


    fx_chart = workbook.add_chart({"type": "line"})
    for idx, pair in enumerate(pairs):
        rows = by_pair[pair]
        if not rows:
            continue
        fx_chart.add_series({
            "name": pair,
            "categories": ["Chart Data", 1, 0, len(all_fx_dates), 0],
            "values": ["Chart Data", 1, idx + 1, len(all_fx_dates), idx + 1],
            "line": {"color": [TEAL, BLUE, GOLD][idx], "width": 2.0},
            "marker": {"type": "none"},
        })
    fx_chart.show_hidden_data()
    fx_chart.show_blanks_as("gap")
    fx_chart.set_title({"name": "KES exchange-rate history"})
    fx_chart.set_x_axis({"name": "CBK observation date", "date_axis": True, "num_format": "mmm-yy", "line": {"color": "#AAB7C4"}})
    fx_chart.set_y_axis({"name": "KES per unit", "num_format": "#,##0.00", "major_gridlines": {"visible": True, "line": {"color": "#E5EBF0"}}})
    fx_chart.set_legend({"position": "bottom"})
    fx_chart.set_chartarea({"border": {"none": True}, "fill": {"color": WHITE}})
    fx_chart.set_plotarea({"border": {"none": True}, "fill": {"color": WHITE}})
    fx_chart.set_size({"width": 640, "height": 300})
    if fx:
        summary.insert_chart("J4", fx_chart, {"x_offset": 6, "y_offset": 3})

    bill_chart = workbook.add_chart({"type": "line"})
    for idx, tenor_value in enumerate((91, 182, 364), start=1):
        rows = [row for row in bills if int(row["tenor_days"]) == tenor_value]
        if not rows:
            continue
        bill_chart.add_series({
            "name": f"{tenor_value}-day",
            "categories": ["Chart Data", 1, 5, len(all_bill_dates), 5],
            "values": ["Chart Data", 1, idx + 5, len(all_bill_dates), idx + 5],
            "line": {"color": [TEAL, BLUE, GOLD][idx - 1], "width": 2.0},
            "marker": {"type": "circle", "size": 3},
            "gap": True,
        })
    bill_chart.show_hidden_data()
    bill_chart.show_blanks_as("gap")
    bill_chart.set_title({"name": "Treasury bill auction yields"})
    bill_chart.set_x_axis({"name": "Auction date", "date_axis": True, "num_format": "mmm-yy"})
    bill_chart.set_y_axis({"name": "Accepted yield", "num_format": "0.00%", "major_gridlines": {"visible": True, "line": {"color": "#E5EBF0"}}})
    bill_chart.set_legend({"position": "bottom"})
    bill_chart.set_chartarea({"border": {"none": True}, "fill": {"color": WHITE}})
    bill_chart.set_plotarea({"border": {"none": True}, "fill": {"color": WHITE}})
    bill_chart.set_size({"width": 640, "height": 300})
    if bills:
        summary.insert_chart("J21", bill_chart, {"x_offset": 6, "y_offset": 3})


    # Detailed FX analytics, with the quote convention and sample limitations visible.
    analysis_header = workbook.add_format({
        "bold": True, "font_color": WHITE, "bg_color": NAVY,
        "font_size": 9, "text_wrap": True, "valign": "vcenter",
        "bottom": 2, "bottom_color": TEAL,
    })
    analysis_title = workbook.add_format({
        "bold": True, "font_name": "Aptos Display", "font_size": 18,
        "font_color": WHITE, "bg_color": NAVY, "valign": "vcenter",
    })
    analysis_note = workbook.add_format({
        "font_color": MUTED, "font_size": 9, "text_wrap": True,
        "bg_color": PALE_BLUE, "valign": "top",
    })
    analysis_text = workbook.add_format({
        "font_color": INK, "font_size": 9, "text_wrap": True, "valign": "top",
    })
    analysis_label = workbook.add_format({
        "bold": True, "font_color": MUTED, "font_size": 9,
        "text_wrap": True, "valign": "top",
    })
    analysis_percent = workbook.add_format({
        "font_color": INK, "font_size": 9,
        "num_format": "0.00%;[Red](0.00%);-",
    })
    analysis_yield = workbook.add_format({
        "font_color": INK, "font_size": 9,
        "num_format": "0.0000%;[Red](0.0000%);-",
    })
    analysis_number = workbook.add_format({
        "font_color": INK, "font_size": 9,
        "num_format": '#,##0.0000;[Red](#,##0.0000);-',
    })
    analysis_integer = workbook.add_format({
        "font_color": INK, "font_size": 9,
        "num_format": '#,##0;[Red](#,##0);-',
    })
    analysis_money = workbook.add_format({
        "font_color": INK, "font_size": 9,
        "num_format": '"KES " #,##0.00;[Red]("KES " #,##0.00);-',
    })

    fx_analytics = workbook.add_worksheet("FX Analytics")
    fx_analytics.hide_gridlines(2)
    fx_analytics.set_tab_color(BLUE)
    fx_analytics.freeze_panes(3, 0)
    fx_analytics.set_landscape()
    fx_analytics.fit_to_pages(1, 0)
    fx_analytics.set_column("A:A", 14)
    fx_analytics.set_column("B:C", 14)
    fx_analytics.set_column("D:D", 19)
    fx_analytics.set_column("E:I", 19)
    fx_analytics.set_column("J:J", 15)
    fx_analytics.set_column("K:K", 19)
    fx_analytics.set_column("L:L", 15)
    fx_analytics.set_column("M:N", 23)
    fx_analytics.set_column("O:P", 15)
    fx_analytics.merge_range("A1:P1", "FOREIGN-EXCHANGE PERFORMANCE & RISK ANALYSIS", analysis_title)
    fx_analytics.merge_range(
        "A2:P2",
        "All changes use the stored KES-per-foreign-currency-unit quote. Pair histories can have different start and end dates; comparisons are descriptive, not forecasts.",
        analysis_note,
    )
    fx_headers = [
        "Currency pair", "First observation", "Latest observation",
        "Latest quote (KES / unit)", "Cumulative quote change",
        "Mean daily quote change", "Annualised historical volatility",
        "Maximum drawdown in quote level", "Best daily quote change", "Best day",
        "Worst daily quote change", "Worst day",
        "5th percentile daily quote change",
        "Average of worst 5% daily changes",
        "Daily changes", "Rate observations",
    ]
    fx_analytics.write_row(2, 0, fx_headers, analysis_header)
    for row_index, stat in enumerate(fx_stats, start=3):
        fx_analytics.write(row_index, 0, stat["pair"], fmt["body"])
        for column, key in ((1, "first_date"), (2, "latest_date")):
            value = stat[key]
            if value:
                fx_analytics.write_datetime(row_index, column, datetime.combine(value, time.min), fmt["date"])
            else:
                fx_analytics.write(row_index, column, "—", fmt["body"])
        for column, key, number_format in (
            (3, "latest", analysis_number),
            (4, "change", analysis_percent),
            (5, "mean_daily_change", analysis_percent),
            (6, "volatility", analysis_percent),
            (7, "drawdown", analysis_percent),
            (8, "best_daily_change", analysis_percent),
            (10, "worst_daily_change", analysis_percent),
            (12, "lower_tail_5pct", analysis_percent),
            (13, "average_worst_5pct", analysis_percent),
        ):
            value = stat[key]
            if value is None:
                fx_analytics.write(row_index, column, "—", fmt["body"])
            else:
                fx_analytics.write_number(row_index, column, value, number_format)
        for column, key in ((9, "best_daily_date"), (11, "worst_daily_date")):
            value = stat[key]
            fx_analytics.write(row_index, column, value.strftime("%d-%b-%Y") if value else "—", fmt["body"])
        fx_analytics.write_number(row_index, 14, stat["daily_observations"], fmt["integer"])
        fx_analytics.write_number(row_index, 15, stat["observations"], fmt["integer"])
    if fx_stats:
        fx_analytics.autofilter(2, 0, 2 + len(fx_stats), len(fx_headers) - 1)
    fx_analytics.merge_range(
        6, 0, 7, 15,
        "Lower-tail note: the 5th percentile and average-worst-5% fields are calculated only when a pair has at least 20 daily changes. They describe the quote series only; they are not portfolio Value at Risk, expected shortfall, or an investor's loss estimate. Annualised volatility uses sample standard deviation of daily percentage changes multiplied by √252.",
        analysis_note,
    )
    fx_analytics.set_row(6, 30)
    fx_analytics.set_row(7, 30)

    treasury_analysis = workbook.add_worksheet("Treasury Analysis")
    treasury_analysis.hide_gridlines(2)
    treasury_analysis.set_tab_color(GOLD)
    treasury_analysis.freeze_panes(3, 0)
    treasury_analysis.set_landscape()
    treasury_analysis.fit_to_pages(1, 0)
    treasury_analysis.set_column("A:A", 13)
    treasury_analysis.set_column("B:B", 15)
    treasury_analysis.set_column("C:D", 15)
    treasury_analysis.set_column("E:J", 19)
    treasury_analysis.set_column("K:K", 20)
    treasury_analysis.set_column("L:M", 23)
    treasury_analysis.set_column("N:N", 21)
    treasury_analysis.merge_range("A1:N1", "TREASURY-BILL AUCTION & YIELD ANALYSIS", analysis_title)
    treasury_analysis.merge_range(
        "A2:N2",
        "Tenor histories are kept separate. Change versus the preceding stored observation is not necessarily a week-on-week change.",
        analysis_note,
    )
    treasury_headers = [
        "Tenor (days)", "Auction records", "First auction", "Latest auction",
        "Latest accepted yield", "Change vs preceding stored auction",
        "Mean accepted yield", "Median accepted yield",
        "Lowest accepted yield", "Highest accepted yield",
        "Latest price per KES 100*", "Total offered (KES)",
        "Total accepted (KES)", "Aggregate accepted / offered",
    ]
    treasury_analysis.write_row(2, 0, treasury_headers, analysis_header)
    for row_index, stat in enumerate(tenor_stats, start=3):
        treasury_analysis.write_number(row_index, 0, stat["tenor"], fmt["integer"])
        treasury_analysis.write_number(row_index, 1, stat["observations"], fmt["integer"])
        for column, key in ((2, "first_date"), (3, "latest_date")):
            value = stat[key]
            if value:
                treasury_analysis.write_datetime(row_index, column, datetime.combine(value, time.min), fmt["date"])
            else:
                treasury_analysis.write(row_index, column, "—", fmt["body"])
        for column, key, number_format in (
            (4, "latest_yield", analysis_yield),
            (5, "change_vs_previous", analysis_yield),
            (6, "mean_yield", analysis_yield),
            (7, "median_yield", analysis_yield),
            (8, "minimum_yield", analysis_yield),
            (9, "maximum_yield", analysis_yield),
            (10, "latest_price", analysis_number),
            (11, "total_offered", analysis_money),
            (12, "total_accepted", analysis_money),
            (13, "accepted_offered_ratio", analysis_percent),
        ):
            value = stat[key]
            treasury_analysis.write_number(row_index, column, value, number_format) if value is not None else treasury_analysis.write(row_index, column, "—", fmt["body"])
    if tenor_stats:
        treasury_analysis.autofilter(2, 0, 2 + len(tenor_stats), len(treasury_headers) - 1)
    treasury_analysis.merge_range(
        8, 0, 9, 13,
        "* A price is shown from the CBK record when available; otherwise it is estimated as 100 ÷ (1 + accepted yield × tenor days / 365). Aggregate accepted/offered is the sum of accepted amounts divided by the sum of offered amounts where both are recorded. Neither is a dealer price or a standalone measure of investor demand.",
        analysis_note,
    )
    treasury_analysis.set_row(8, 30)
    treasury_analysis.set_row(9, 30)
    treasury_analysis.merge_range("A12:N12", "LATEST MATCHED AUCTION CURVE", fmt["section"])
    treasury_analysis.write("A13", "Latest auction date", fmt["meta_label"])
    treasury_analysis.merge_range("B13:D13", latest_bill_date.strftime("%d %b %Y") if latest_bill_date else "No auction data", fmt["meta_value"])
    treasury_analysis.write("E13", "364-day less 91-day", fmt["meta_label"])
    if curve_spread is None:
        treasury_analysis.merge_range("F13:G13", "—", fmt["body"])
    else:
        treasury_analysis.merge_range("F13:G13", curve_spread, analysis_yield)
    treasury_analysis.merge_range("H13:N13", curve_reading, analysis_note)
    treasury_analysis.merge_range(
        "A15:N16",
        "The matched curve uses 91-day and 364-day accepted yields from the same auction date only. It is a snapshot of the short end, not a forecast of future policy rates, secondary-market yields or long-term bond prices.",
        analysis_note,
    )
    treasury_analysis.set_row(14, 25)
    treasury_analysis.set_row(15, 25)

    key_findings = workbook.add_worksheet("Key Findings")
    key_findings.hide_gridlines(2)
    key_findings.set_tab_color(TEAL)
    key_findings.set_column("A:A", 25)
    key_findings.set_column("B:B", 75)
    key_findings.set_column("C:C", 65)
    key_findings.merge_range("A1:C1", "KEY FINDINGS & INTERPRETATION", analysis_title)
    key_findings.merge_range(
        "A2:C2",
        "Findings describe the observations stored when this workbook was requested. They are not forecasts or investment recommendations.",
        analysis_note,
    )
    key_findings.write_row(2, 0, ["Area", "Observed finding", "How to read it"], analysis_header)
    comparable_fx = [stat for stat in fx_stats if stat["change"] is not None]
    largest_quote_change = max(comparable_fx, key=lambda stat: stat["change"]) if comparable_fx else None
    smallest_quote_change = min(comparable_fx, key=lambda stat: stat["change"]) if comparable_fx else None
    highest_volatility = max(
        [stat for stat in fx_stats if stat["volatility"] is not None],
        key=lambda stat: stat["volatility"],
        default=None,
    )
    tail_ready = [stat for stat in fx_stats if stat["lower_tail_5pct"] is not None]
    ratios = [stat["accepted_offered_ratio"] for stat in tenor_stats if stat["accepted_offered_ratio"] is not None]
    findings = [
        (
            "Coverage",
            f"{len(fx)} FX observations across {sum(bool(stat['observations']) for stat in fx_stats)} tracked currency pairs; {len(bills)} Treasury-bill auction observations across {sum(bool(stat['observations']) for stat in tenor_stats)} tracked tenors.",
            "The coverage dates are stated separately for each series. A missing pair or tenor is not filled with an estimate.",
        ),
        (
            "FX lower-tail sample",
            f"{len(tail_ready)} of {len(fx_stats)} currency pairs have at least 20 daily changes for the lower-tail statistics.",
            "The 5th-percentile and average-worst-5% figures are descriptive quote-series measures, not portfolio VaR or investor-level expected shortfall.",
        ),
        (
            "Treasury-bill curve",
            curve_reading,
            "The 91-day and 364-day comparison is made only when both observations share the same latest auction date.",
        ),
    ]
    if largest_quote_change:
        findings.insert(1, (
            "FX quote movement",
            f"{largest_quote_change['pair']} recorded the largest cumulative quote change in its stored window ({largest_quote_change['change']:.2%}).",
            "A rising KES-per-unit quote means more shillings are required for one unit of foreign currency. Pair windows can differ, so the ranking is descriptive rather than a perfectly matched comparison.",
        ))
    if smallest_quote_change:
        findings.insert(2, (
            "FX relative movement",
            f"{smallest_quote_change['pair']} recorded the smallest cumulative quote change in its stored window ({smallest_quote_change['change']:.2%}).",
            "A falling KES-per-unit quote means fewer shillings are required for one unit of foreign currency.",
        ))
    if highest_volatility:
        findings.append((
            "FX historical variability",
            f"{highest_volatility['pair']} had the highest annualised sample volatility among the tracked pairs ({highest_volatility['volatility']:.2%}).",
            "Volatility is backward-looking sample standard deviation of daily quote changes multiplied by √252. It is not a forecast.",
        ))
    if ratios:
        findings.append((
            "Auction amounts",
            f"Aggregate accepted/offered amounts are available for {len(ratios)} tenors; the simple average of those tenor-level ratios is {sum(ratios) / len(ratios):.2%}.",
            "Each tenor ratio is sum of accepted amounts divided by sum of offered amounts where both are published. It is not a bid-cover or investor-demand measure.",
        ))
    else:
        findings.append((
            "Auction amounts",
            "An aggregate accepted/offered ratio is not available from the stored sample.",
            "Both offered and accepted amounts are required. Missing amounts are left missing.",
        ))
    fx_age = (retrieved_at.date() - latest_fx_date).days if latest_fx_date else None
    bill_age = (retrieved_at.date() - latest_bill_date).days if latest_bill_date else None
    findings.extend([
        (
            "Data refresh",
            f"Latest FX observation age: {fx_age} calendar days; latest Treasury-bill auction age: {bill_age} calendar days. Last recorded refresh status: {str(status).upper()}.",
            "The date of a market observation is different from the retrieval time. A successful database connection does not imply all source series were refreshed at once.",
        ),
        (
            "Scope boundary",
            "This workbook analyses stored CBK FX and Treasury-bill observations.",
            "It does not include user-specific portfolio positions, bond calculator inputs, option positions or backtest settings because those inputs are not persisted in the shared market database.",
        ),
        (
            "Decision-use limitation",
            "The workbook does not issue buy/sell instructions or forward market forecasts.",
            "Verify the source publication and account for taxes, transaction costs, settlement terms and personal circumstances before using any figure.",
        ),
    ])
    for row_index, (area, finding, interpretation) in enumerate(findings, start=3):
        key_findings.write(row_index, 0, area, analysis_label)
        key_findings.write(row_index, 1, finding, analysis_text)
        key_findings.write(row_index, 2, interpretation, analysis_text)
        key_findings.set_row(row_index, 52 if max(len(finding), len(interpretation)) > 150 else 38)
    key_findings.freeze_panes(3, 0)
    key_findings.set_landscape()
    key_findings.fit_to_pages(1, 0)

    dictionary = workbook.add_worksheet("Data Dictionary")
    dictionary.hide_gridlines(2)
    dictionary.set_tab_color(MUTED)
    dictionary.set_column("A:A", 30)
    dictionary.set_column("B:B", 70)
    dictionary.set_column("C:C", 65)
    dictionary.merge_range("A1:C1", "DATA DICTIONARY & MEASURE DEFINITIONS", analysis_title)
    dictionary.merge_range(
        "A2:C2",
        "Definitions apply to this report's stored CBK data. Percentages are stored as decimals and displayed as percentages.",
        analysis_note,
    )
    dictionary.write_row(2, 0, ["Field or measure", "Definition", "Interpretation / caution"], analysis_header)
    definitions = [
        ("FX observation", "A stored CBK exchange-rate quote for one currency pair on an observation date.", "KES per one unit of foreign currency; not a bid/ask trading quote."),
        ("Daily FX quote change", "Current observation divided by the previous stored observation for the same pair, minus one.", "Missing dates are not interpolated and the prior observation need not be the previous calendar day."),
        ("Cumulative FX quote change", "Latest stored quote divided by the first stored quote in the pair history, minus one.", "Coverage windows can differ across pairs."),
        ("Annualised historical volatility", "Sample standard deviation of daily percentage quote changes multiplied by √252.", "Backward-looking; not a forecast or guaranteed risk interval."),
        ("Maximum drawdown in quote level", "Largest decline from a previous peak in the observed KES-per-unit quote level.", "Not a portfolio drawdown or realised investor loss."),
        ("5th-percentile daily quote change", "Nearest-rank 5th percentile of daily quote changes; displayed only with at least 20 daily observations.", "A lower-tail quote statistic, not portfolio Value at Risk."),
        ("Average worst 5% daily changes", "Arithmetic mean of the lowest 5% of daily quote changes, using at least 20 daily observations.", "Not a position-level expected shortfall or investor P&L."),
        ("Accepted Treasury-bill yield", "CBK market-weighted average accepted auction yield stored as a decimal annual rate.", "Auction yield, not a secondary-market yield or a guaranteed reinvestment rate."),
        ("Price per KES 100", "Stored CBK price where supplied; otherwise 100 divided by (1 + accepted yield × tenor days / 365).", "A calculated price is a model comparison, not a dealer quote or settlement price."),
        ("Aggregate accepted / offered", "Sum of accepted amounts divided by sum of offered amounts where both figures are recorded.", "Describes published auction amounts; not a measure of bids or investor demand."),
        ("Percentage-point change", "Difference between two percentage rates, expressed in percentage points.", "For example, 9.0% minus 8.5% is 0.5 percentage points, or 50 basis points."),
        ("Source URL", "Direct link saved with the imported observation when one is available.", "Open the original CBK publication to confirm context and later corrections."),
    ]
    for row_index, (term, definition, caution) in enumerate(definitions, start=3):
        dictionary.write(row_index, 0, term, analysis_label)
        dictionary.write(row_index, 1, definition, analysis_text)
        dictionary.write(row_index, 2, caution, analysis_text)
        dictionary.set_row(row_index, 40 if max(len(definition), len(caution)) > 115 else 30)

    # Source-level FX history
    fx_sheet = workbook.add_worksheet("FX History")
    fx_sheet.hide_gridlines(2)
    fx_sheet.set_tab_color(BLUE)
    fx_sheet.freeze_panes(1, 0)
    fx_sheet.set_zoom(90)
    fx_sheet.set_column("A:A", 15)
    fx_sheet.set_column("B:B", 14)
    fx_sheet.set_column("C:D", 18)
    fx_sheet.set_column("E:E", 28)
    fx_sheet.set_column("F:F", 55)
    fx_sheet.set_default_row(16)
    fx_headers = ["Observation date", "Currency pair", "Rate (KES / unit)", "Daily change", "Published source", "Source URL"]
    history_header = workbook.add_format({
        "bold": True, "font_color": WHITE, "bg_color": NAVY,
        "font_size": 9, "text_wrap": True, "valign": "vcenter",
        "bottom": 2, "bottom_color": TEAL,
    })
    fx_sheet.write_row(0, 0, fx_headers, history_header)
    previous = {}
    for row_idx, row in enumerate(fx, start=1):
        pair = row["instrument"]
        rate = float(row["rate"])
        prev = previous.get(pair)
        daily = rate / prev - 1 if prev else None
        previous[pair] = rate
        fx_sheet.write_datetime(row_idx, 0, datetime.combine(as_date(row["observation_date"]), time.min), fmt["date"])
        fx_sheet.write(row_idx, 1, pair, fmt["body"])
        fx_sheet.write_number(row_idx, 2, rate, fmt["num"])
        if daily is None:
            fx_sheet.write(row_idx, 3, "—", fmt["body"])
        else:
            fx_sheet.write_number(row_idx, 3, daily, fmt["pct"])
        fx_sheet.write(row_idx, 4, row["source"] or "Central Bank of Kenya", fmt["body_wrap"])
        if row["source_url"]:
            fx_sheet.write_url(row_idx, 5, row["source_url"], fmt["hyperlink"], string="Open CBK source")
        else:
            fx_sheet.write(row_idx, 5, "—", fmt["body"])
    if fx:
        fx_sheet.conditional_format(1, 0, len(fx), len(fx_headers) - 1, {
            "type": "formula", "criteria": "=MOD(ROW(),2)=0",
            "format": workbook.add_format({"bg_color": "#F6F9FB"}),
        })
        fx_sheet.conditional_format(1, 3, len(fx), 3, {"type": "3_color_scale", "min_color": "#FCEBEC", "mid_color": "#FFF4D6", "max_color": "#E8F5EE"})
        fx_sheet.autofilter(0, 0, len(fx), len(fx_headers) - 1)
    fx_sheet.repeat_rows(0)
    fx_sheet.set_landscape()
    fx_sheet.fit_to_pages(1, 0)

    # Treasury bill auction history
    bill_sheet = workbook.add_worksheet("Treasury Bills")
    bill_sheet.hide_gridlines(2)
    bill_sheet.set_tab_color(GOLD)
    bill_sheet.freeze_panes(1, 0)
    bill_sheet.set_zoom(90)
    bill_widths = [15, 12, 18, 18, 17, 22, 22, 28, 55]
    for col, width in enumerate(bill_widths):
        bill_sheet.set_column(col, col, width)
    bill_headers = ["Auction date", "Tenor (days)", "Accepted yield", "Price / KES 100*", "Issue number", "Amount offered (KES)", "Amount accepted (KES)", "Published source", "Source URL"]
    bill_header = workbook.add_format({
        "bold": True, "font_color": NAVY, "bg_color": GOLD,
        "font_size": 9, "text_wrap": True, "valign": "vcenter",
        "bottom": 2, "bottom_color": NAVY,
    })
    bill_sheet.write_row(0, 0, bill_headers, bill_header)
    for row_idx, row in enumerate(bills, start=1):
        auction_date = as_date(row["auction_date"])
        rate = float(row["accepted_rate"])
        tenor_value = int(row["tenor_days"])
        calculated_price = float(row["price"]) if row["price"] is not None else 100 / (1 + rate * tenor_value / 365)
        bill_sheet.write_datetime(row_idx, 0, datetime.combine(auction_date, time.min), fmt["date"])
        bill_sheet.write_number(row_idx, 1, tenor_value, fmt["integer"])
        bill_sheet.write_number(row_idx, 2, rate, fmt["yield"])
        bill_sheet.write_number(row_idx, 3, calculated_price, fmt["num"])
        bill_sheet.write(row_idx, 4, row["issue_number"] or "—", fmt["body"])
        if row["amount_offered"] is not None:
            bill_sheet.write_number(row_idx, 5, float(row["amount_offered"]), fmt["kes"])
        else:
            bill_sheet.write(row_idx, 5, "—", fmt["body"])
        if row["amount_accepted"] is not None:
            bill_sheet.write_number(row_idx, 6, float(row["amount_accepted"]), fmt["kes"])
        else:
            bill_sheet.write(row_idx, 6, "—", fmt["body"])
        bill_sheet.write(row_idx, 7, row["source"] or "Central Bank of Kenya", fmt["body_wrap"])
        if row["source_url"]:
            bill_sheet.write_url(row_idx, 8, row["source_url"], fmt["hyperlink"], string="Open CBK source")
        else:
            bill_sheet.write(row_idx, 8, "—", fmt["body"])
    if bills:
        bill_sheet.conditional_format(1, 0, len(bills), len(bill_headers) - 1, {
            "type": "formula", "criteria": "=MOD(ROW(),2)=0",
            "format": workbook.add_format({"bg_color": "#F6F9FB"}),
        })
        bill_sheet.conditional_format(1, 2, len(bills), 2, {"type": "3_color_scale", "min_color": "#E8F5EE", "mid_color": "#FFF4D6", "max_color": "#FCEBEC"})
        bill_sheet.autofilter(0, 0, len(bills), len(bill_headers) - 1)
    bill_sheet.repeat_rows(0)
    bill_sheet.set_landscape()
    bill_sheet.fit_to_pages(1, 0)

    # Methodology and limitations
    method = workbook.add_worksheet("Methodology")
    method.hide_gridlines(2)
    method.set_tab_color(MUTED)
    method.set_column("A:A", 29)
    method.set_column("B:B", 100)
    method.set_row(0, 28)
    method.merge_range("A1:B1", "METHODOLOGY & REPORTING NOTES", fmt["title"])
    methodology = [
        ("Source", "Market observations are stored from Central Bank of Kenya official publications. Each history row carries a publisher label and, when available, a direct source URL."),
        ("FX quote convention", "Rates are shown as Kenyan shillings per one unit of foreign currency (KES / unit). An increase in the quoted rate means more KES are needed to buy one unit of that foreign currency."),
        ("Daily FX change", "Current observation divided by the previous stored observation for the same currency pair, minus one. No synthetic observations are inserted for dates with no publication."),
        ("Cumulative FX change", "Latest stored rate divided by the first stored rate in that pair's available dataset, minus one. Pair windows may differ."),
        ("Annualised FX volatility", "Sample standard deviation of the stored daily percentage changes, multiplied by the square root of 252. It is historical realised volatility, not a forecast."),
        ("Maximum drawdown", "Largest decline from a previous peak in the stored KES-per-unit rate level. It is not a portfolio drawdown unless the series is used as that portfolio's value proxy."),
        ("Treasury-bill yield", "Market-weighted average accepted yield stored as a decimal and displayed as an annual percentage. Auction dates and tenors are not combined across different dates in the latest-curve summary."),
        ("Price per KES 100", "Where not already stored from the official result, the report calculates 100 / (1 + accepted yield × tenor days / 365). The result is a transparent model estimate, not a dealer's quote or settlement price."),
        ("Missing values", "Blank, missing, or unavailable records are shown as em dashes. The report does not interpolate missing auction outcomes or forward-fill missing FX observations."),
        ("Refresh status", "The report shows the latest recorded data-refresh status. A successful database connection does not mean that every CBK publication has been refreshed on the same day."),
        ("Lower-tail quote changes", "The 5th percentile and average worst 5% daily quote changes are shown only after at least 20 daily observations. They describe the FX quote series, not an investor's portfolio Value at Risk or expected shortfall."),
        ("Auction change", "Change versus the preceding stored auction compares the latest tenor-specific observation with the previous stored observation for that tenor. The elapsed calendar period may vary."),
        ("Auction amount ratio", "Aggregate accepted/offered equals total accepted divided by total offered over rows where both fields are present. It describes published auction amounts; it is not an investor-demand or bid-cover estimate."),
        ("Data scope", "The workbook covers stored CBK FX and Treasury-bill observations. User-entered bond valuations, option positions, portfolio allocations and backtest settings are not persisted in the shared market database and are not included."),
        ("Model limitations", "FX statistics are sample-based. Treasury-bill model prices exclude settlement timing, taxes, transaction costs and investor-specific terms. Calculated measures must not be confused with directly published observations."),
        ("Use", "For education, financial research and analysis. This workbook is not investment, legal, tax or accounting advice. It does not issue a buy/sell instruction or forward market forecast."),
    ]
    for idx, (label, description) in enumerate(methodology, start=2):
        method.write(idx, 0, label, fmt["meta_label"])
        method.write(idx, 1, description, fmt["body_wrap"])
        method.set_row(idx, 34 if len(description) > 145 else 25)

    # Workbook front sheet and print-friendly settings
    summary.set_landscape()
    summary.fit_to_pages(1, 1)
    summary.set_margins(0.25, 0.25, 0.45, 0.45)
    summary.set_header("&CKenya Financial Analytics")
    summary.set_footer("&LConfidential research output&CPage &P of &N&RSource: Central Bank of Kenya")
    start_page = _add_workbook_experience_sheets(workbook, fx, bills, refresh, all_fx_dates, all_bill_dates, start_page, macro_enabled)
    start_page.activate()
    start_page.set_first_sheet()
    workbook.close()
    return output.getvalue()


def build_live_workbook(fx, bills, refresh):
    """Build an .xlsm with the live query, safe refresh macro and button."""
    from pyopenvba import PowerQueryWorkbook

    payload = build_workbook(fx, bills, refresh, macro_enabled=True)
    headers = [
        "Observation Date", "Series Type", "Instrument", "Tenor (Days)", "Value", "Unit",
        "Price per KES 100", "Amount Offered (KES)", "Amount Accepted (KES)", "Issue Number",
        "Published Source", "Source URL", "Imported At",
    ]
    with tempfile.TemporaryDirectory() as directory:
        workbook_path = os.path.join(directory, "Kenya_Financial_Analytics_Market_Report.xlsm")
        with open(workbook_path, "wb") as workbook_file:
            workbook_file.write(payload)
        with PowerQueryWorkbook(workbook_path) as power_query_workbook:
            query = power_query_workbook.add_query(
                "KFA_MarketObservations",
                POWER_QUERY_M,
                description="Live read-only CBK market observations from the KFA public API.",
            )
            query.load_to_sheet(
                headers,
                sheet="Power BI Data",
                cell="A4",
                table_name="MarketObservations",
            )
            query.refresh.background = False
            query.refresh.in_refresh_all = True
            query.refresh.on_open = False
            query.refresh.keep_data = True
            query.refresh.enabled = True
            power_query_workbook.save()
        with open(workbook_path, "rb") as workbook_file:
            return workbook_file.read()


def _add_workbook_experience_sheets(workbook, fx, bills, refresh, all_fx_dates, all_bill_dates, start, macro_enabled=False):
    """Add a guided start page, portfolio models and Power BI-ready data."""
    from datetime import datetime, time

    navy, teal, blue, gold = "#102A43", "#087F8C", "#356BB3", "#D5A43B"
    ink, muted, pale, pale_blue, pale_teal, white = "#243B53", "#627D98", "#F3F6F9", "#EAF1F8", "#E7F3F3", "#FFFFFF"
    green = "#16835D"
    title = workbook.add_format({"bold": True, "font_name": "Aptos Display", "font_size": 22, "font_color": white, "bg_color": navy, "valign": "vcenter"})
    subtitle = workbook.add_format({"font_size": 10, "font_color": "#D7E3ED", "bg_color": navy, "valign": "vcenter", "text_wrap": True})
    section = workbook.add_format({"bold": True, "font_size": 11, "font_color": white, "bg_color": teal})
    label = workbook.add_format({"bold": True, "font_size": 9, "font_color": muted, "bg_color": pale, "text_wrap": True, "valign": "vcenter"})
    value = workbook.add_format({"bold": True, "font_name": "Aptos Display", "font_size": 12, "font_color": navy, "bg_color": pale, "text_wrap": True, "valign": "vcenter"})
    body = workbook.add_format({"font_size": 9, "font_color": ink, "text_wrap": True, "valign": "top"})
    note = workbook.add_format({"font_size": 9, "font_color": muted, "bg_color": pale_blue, "text_wrap": True, "valign": "top"})
    alert = workbook.add_format({"bold": True, "font_size": 12, "font_color": "#7A4A00", "bg_color": "#FFF1CC", "border": 1, "border_color": gold, "text_wrap": True, "valign": "vcenter"})
    link = workbook.add_format({"font_size": 9, "font_color": blue, "underline": True, "text_wrap": True})
    header = workbook.add_format({"bold": True, "font_size": 9, "font_color": white, "bg_color": navy, "text_wrap": True, "valign": "vcenter", "bottom": 2, "bottom_color": teal})
    code = workbook.add_format({"font_name": "Consolas", "font_size": 8, "font_color": ink, "bg_color": "#F6F8FA", "text_wrap": True, "valign": "top"})
    input_money = workbook.add_format({"font_size": 10, "font_color": "#0000FF", "bg_color": "#FFF2CC", "num_format": '"KES " #,##0.00;[Red]("KES " #,##0.00);-'})
    input_pct = workbook.add_format({"font_size": 10, "font_color": "#0000FF", "bg_color": "#FFF2CC", "num_format": '0.00%;[Red](0.00%);-'})
    calc_money = workbook.add_format({"font_size": 10, "font_color": "#000000", "num_format": '"KES " #,##0.00;[Red]("KES " #,##0.00);-'})
    calc_pct = workbook.add_format({"font_size": 10, "font_color": "#000000", "num_format": '0.00%;[Red](0.00%);-'})
    calc_num = workbook.add_format({"font_size": 10, "font_color": "#000000", "num_format": '#,##0.0000;[Red](#,##0.0000);-'})
    total_money = workbook.add_format({"bold": True, "font_size": 10, "font_color": navy, "top": 2, "top_color": teal, "num_format": '"KES " #,##0.00;[Red]("KES " #,##0.00);-'})
    total_pct = workbook.add_format({"bold": True, "font_size": 10, "font_color": navy, "top": 2, "top_color": teal, "num_format": "0.00%"})

    latest_fx = max((as_date(r["observation_date"]) for r in fx), default=None)
    latest_bill = max((as_date(r["auction_date"]) for r in bills), default=None)
    last_import = (refresh or {}).get("completed_at")
    if last_import and getattr(last_import, "tzinfo", None):
        last_import = last_import.astimezone(timezone.utc).replace(tzinfo=None)
    if last_import:
        imported_label = last_import.strftime("%d %b %Y, %H:%M UTC")
    else:
        imported_label = "Not recorded"

    # First-open landing page: macro-free XLSX files cannot display a VBA modal.
    start.hide_gridlines(2)
    start.set_tab_color(gold)
    start.set_column("A:A", 3)
    start.set_column("B:B", 27)
    start.set_column("C:G", 25)
    start.set_column("H:H", 3)
    start.merge_range("B1:G1", "KENYA FINANCIAL ANALYTICS", title)
    start.merge_range("B2:G2", "MARKET RESEARCH WORKBOOK  /  CBK DATA  /  PORTFOLIO MODELLING", subtitle)
    start.set_row(3, 48)
    start.merge_range(
        "B4:G4",
        "IMPORTANT — LIVE MARKET FEEDS REQUIRE AN INTERNET CONNECTION. "
        + ("This macro-enabled workbook opens with the latest saved analysis. Select the refresh button below to update the live market-data table and dependent dashboard calculations. The first refresh may ask you to allow Anonymous access to the public KFA API. Without internet, the saved analysis remains available."
           if macro_enabled else "This workbook opens with the latest saved snapshot. To refresh market data, use the Power BI Guide to set up the Power Query connection, then select Data → Refresh All. Without internet, the saved snapshot remains available."),
        alert,
    )
    if macro_enabled:
        start.set_row(4, 38)
        start.merge_range("D5:G5", "Ready — select the button to refresh live market data.", note)
        start.insert_button(4, 1, {
            "macro": "RefreshLiveMarketData",
            "caption": "REFRESH LIVE MARKET DATA",
            "width": 250,
            "height": 32,
        })
    start.merge_range("B6:G6", "CURRENT MARKET SNAPSHOT", section)
    snapshot = [
        ("Latest FX observation", latest_fx.strftime("%d %b %Y") if latest_fx else "No FX data"),
        ("Latest Treasury-bill auction", latest_bill.strftime("%d %b %Y") if latest_bill else "No auction data"),
        ("Last recorded import", imported_label),
        ("Refresh status", str((refresh or {}).get("status", "No refresh record"))),
    ]
    for row, (name, val) in enumerate(snapshot, start=6):
        start.write(row, 1, name, label)
        start.merge_range(row, 2, row, 6, val, value)
        start.set_row(row, 25)
    # Excel 2016+ on Windows can check the live KFA endpoint with WEBSERVICE.
    # The endpoint returns a short plain-text response so Excel can evaluate it
    # without downloading the full market JSON payload into a worksheet cell.
    status_pending = workbook.add_format({
        "bold": True, "font_color": NAVY, "bg_color": PALE_BLUE,
        "font_size": 10, "align": "center", "valign": "vcenter",
    })
    status_online = workbook.add_format({
        "bold": True, "font_color": GREEN, "bg_color": "#E8F5EE",
        "font_size": 10, "align": "center", "valign": "vcenter",
    })
    status_offline = workbook.add_format({
        "bold": True, "font_color": RED, "bg_color": "#FCEBEC",
        "font_size": 10, "align": "center", "valign": "vcenter",
    })
    start.write("B3", "Internet / API status", label)
    start.write_formula(
        "C3",
        '=IFERROR(IF(WEBSERVICE("https://kenya-financial-analytics.vercel.app/api/status")="ONLINE","ONLINE","OFFLINE"),"OFFLINE / BLOCKED")',
        status_pending,
        "CHECKING ON OPEN",
    )
    start.merge_range(
        "D3:G3",
        "API/database reachability · press Ctrl+Alt+F9 to recheck after reconnecting. Use Data → Refresh All to update market rows.",
        note,
    )
    start.conditional_format("C3", {
        "type": "text", "criteria": "containing", "value": "ONLINE",
        "format": status_online,
    })
    start.conditional_format("C3", {
        "type": "text", "criteria": "containing", "value": "OFFLINE",
        "format": status_offline,
    })
    start.set_row(2, 26)

    start.merge_range("B12:G12", "LIVE MARKET DASHBOARD", section)
    sections = [
        ("Executive Summary", "Headline market indicators and executive charts."),
        ("Key Findings", "Research interpretation and material observations."),
        ("FX Analytics", "Currency returns, volatility, correlations and rate trends."),
        ("Treasury Analysis", "Auction yields, tenor comparisons and curve analytics."),
        ("FX History", "Full published foreign-exchange observations and sources."),
        ("Treasury Bills", "Auction-by-tenor history, issue numbers and CBK references."),
        ("Portfolio Dashboard", "Portfolio value, return, risk, allocation and graphs."),
        ("Portfolio Holdings", "Enter positions and track KES market value, cost basis, unrealised P&L and estimated income."),
        ("Portfolio Model", "Edit KES holdings, expected returns and volatility assumptions."),
        ("Portfolio Correlations", "Set asset correlations used in portfolio risk calculations."),
        ("Bond Model", "Cash flows, coupon-date price, YTM, duration, convexity and yield sensitivity."),
        ("Options & Greeks", "Black–Scholes valuations, Greeks and underlying-price sensitivity."),
        ("Risk & Stress", "Portfolio bond-rate shocks and Treasury-bill reinvestment scenarios."),
        ("FX Backtesting", "Lagged moving-average research, trading costs and drawdown."),
        ("FX Basket Model", "Edit currency weights and run a historical quote-basket scenario."),
        ("Power BI Data", "Structured observations table for Excel and Power BI."),
        ("Power BI Guide", "Connect live CBK-fed data, refresh Excel and use Power BI."),
        ("Methodology", "Definitions, methods and analytical conventions."),
        ("Data Dictionary", "Field definitions, units, sources and interpretation."),
        ("Design References", "Microsoft workbook, dashboard, Power BI and PowerPoint references."),
    ]
    left_sections, right_sections = sections[:10], sections[10:]
    for offset in range(10):
        row = 32 + offset
        if offset < len(left_sections):
            name, desc = left_sections[offset]
            start.write_url(row, 1, f"internal:'{name}'!A1", link, string=name)
            start.merge_range(row, 2, row, 3, desc, body)
        if offset < len(right_sections):
            name, desc = right_sections[offset]
            start.write_url(row, 4, f"internal:'{name}'!A1", link, string=name)
            start.merge_range(row, 5, row, 6, desc, body)
        start.set_row(row, 32)

    start.merge_range(
        "B47:G48",
        "Blue text on pale-yellow cells indicates editable assumptions. Black text indicates calculated outputs. "
        "Market observations retain CBK source attribution. User-entered portfolio assumptions remain in this file "
        "and are not uploaded to the KFA market database.",
        note,
    )
    start.merge_range(
        "B50:G51",
        ("This is a macro-enabled .xlsm workbook. The refresh macro only runs the workbook's Power Query refresh and recalculates its dependent reports; it does not access files, run shell commands, or transmit workbook contents. If macros are disabled, use Data → Refresh All after setting Anonymous access once in Power Query."
         if macro_enabled else "This download is a macro-free .xlsx snapshot. Follow the Power BI Guide to configure a live Power Query connection in Excel, then use Data → Refresh All."),
        note,
    )
    start.write_url("B53", "https://kenya-financial-analytics.vercel.app/api/market", link, string="Open live KFA market-data endpoint")
    start.write_url("B54", "https://kenya-financial-analytics.vercel.app", link, string="Open the Kenya Financial Analytics application")
    latest_fx_rates = {}
    for pair in ("USD/KES", "GBP/KES", "EUR/KES"):
        pair_rows = [r for r in fx if r["instrument"] == pair]
        latest = max(pair_rows, key=lambda r: as_date(r["observation_date"]), default=None)
        if latest:
            latest_fx_rates[pair] = float(latest["rate"])
    latest_bill_rates = {}
    for tenor in (91, 182, 364):
        tenor_rows = [r for r in bills if int(r["tenor_days"]) == tenor]
        latest = max(tenor_rows, key=lambda r: as_date(r["auction_date"]), default=None)
        if latest:
            latest_bill_rates[tenor] = float(latest["accepted_rate"])
    quote_text = "  |  ".join(f"{pair}: {rate:,.4f}" for pair, rate in latest_fx_rates.items())
    bill_text = "  |  ".join(f"{tenor}d: {rate:.4%}" for tenor, rate in latest_bill_rates.items())
    start.merge_range(
        "B11:G11",
        f"Latest snapshot — FX: {quote_text or 'No data'}  ·  T-bill yields: {bill_text or 'No data'}  ·  Charts and model yields recalculate after Power Query refresh.",
        note,
    )
    start.set_row(10, 34)

    # Normalized fact table for Excel Tables, Power BI and future data models.
    data_sheet = workbook.add_worksheet("Power BI Data")
    data_sheet.hide_gridlines(2)
    data_sheet.set_tab_color(blue)
    data_sheet.freeze_panes(4, 0)
    data_sheet.set_column("A:A", 17)
    data_sheet.set_column("B:C", 18)
    data_sheet.set_column("D:D", 14)
    data_sheet.set_column("E:E", 16)
    data_sheet.set_column("F:F", 36)
    data_sheet.set_column("G:G", 17)
    data_sheet.set_column("H:I", 22)
    data_sheet.set_column("J:J", 18)
    data_sheet.set_column("K:K", 26)
    data_sheet.set_column("L:L", 58)
    data_sheet.set_column("M:M", 24)
    data_sheet.merge_range("A1:M1", "POWER BI-READY MARKET OBSERVATIONS", title)
    data_sheet.merge_range("A2:M2", "One row per published FX observation or Treasury-bill auction/tenor; units and sources are explicit.", note)
    data_sheet.merge_range("A3:M3", "Live KFA market observations. Use Refresh Live Market Data on Start Here to update this table." if macro_enabled else "Offline snapshot included. Follow Power BI Guide to connect this table to the internet feed for refresh.", note)
    rows = []
    def excel_timestamp(v):
        if isinstance(v, datetime) and getattr(v, "tzinfo", None):
            return v.astimezone(timezone.utc).replace(tzinfo=None)
        return v if isinstance(v, (datetime, date)) else str(v or "")
    for r in fx:
        rows.append([
            datetime.combine(as_date(r["observation_date"]), time.min), "FX", r["instrument"], None,
            float(r["rate"]), "KES per one unit of foreign currency", None, None, None, None,
            r["source"], r["source_url"], excel_timestamp(r.get("imported_at")),
        ])
    for r in bills:
        tenor = int(r["tenor_days"])
        rate = float(r["accepted_rate"])
        price = float(r["price"]) if r["price"] is not None else 100 / (1 + rate * tenor / 365)
        rows.append([
            datetime.combine(as_date(r["auction_date"]), time.min), "Treasury bill", f"TBILL-{tenor}D", tenor,
            rate, "Annual accepted yield (decimal)", price,
            float(r["amount_offered"]) if r["amount_offered"] is not None else None,
            float(r["amount_accepted"]) if r["amount_accepted"] is not None else None,
            r["issue_number"], r["source"], r["source_url"], excel_timestamp(r.get("imported_at")),
        ])
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    if not rows:
        rows = [[None] * 13]
    if not macro_enabled:
        data_sheet.add_table(
            3, 0, 3 + len(rows), 12,
            {
                "name": "MarketObservations",
                "style": "Table Style Medium 2",
                "columns": [
                    {"header": "Observation Date"}, {"header": "Series Type"}, {"header": "Instrument"},
                    {"header": "Tenor (Days)"}, {"header": "Value"}, {"header": "Unit"},
                    {"header": "Price per KES 100"}, {"header": "Amount Offered (KES)"},
                    {"header": "Amount Accepted (KES)"}, {"header": "Issue Number"},
                    {"header": "Published Source"}, {"header": "Source URL"}, {"header": "Imported At"},
                ],
                "data": rows,
            },
        )
    data_sheet.set_column("A:A", 17, workbook.add_format({"num_format": "dd-mmm-yyyy"}))
    data_sheet.set_column("D:D", 14, workbook.add_format({"num_format": "0"}))
    data_sheet.set_column("E:E", 16, workbook.add_format({"num_format": '#,##0.0000;[Red](#,##0.0000);-'}))
    data_sheet.set_column("G:I", 22, workbook.add_format({"num_format": '#,##0.0000;[Red](#,##0.0000);-'}))
    
    # Formula-backed chart ranges read from MarketObservations. After Power Query
    # refreshes that table, these rows recalculate and feed the opening dashboard.
    live_chart_data = workbook.add_worksheet("Live Chart Data")
    live_chart_data.hide()
    live_chart_data.set_column("A:L", 16)
    pair_columns = {}
    for pair_idx, pair in enumerate(("USD/KES", "GBP/KES", "EUR/KES")):
        date_col = pair_idx * 2
        value_col = date_col + 1
        date_letter = chr(ord("A") + date_col)
        pair_rows = sorted(
            [r for r in fx if r["instrument"] == pair],
            key=lambda r: as_date(r["observation_date"]),
        )
        live_chart_data.write(0, date_col, pair + " date")
        live_chart_data.write(0, value_col, pair + " quote")
        pair_columns[pair] = (date_col, value_col)
        for offset in range(2000):
            row_idx = offset + 1
            excel_row = row_idx + 1
            match_row = (
                '(ROW(MarketObservations[Observation Date])-'
                'ROW(INDEX(MarketObservations[Observation Date],1,1))+1)/'
                '((MarketObservations[Series Type]="FX")*'
                f'(MarketObservations[Instrument]="{pair}"))'
            )
            nth = f"AGGREGATE(15,6,{match_row},ROWS(${date_letter}$2:{date_letter}{excel_row}))"
            cached_date = (datetime.combine(as_date(pair_rows[offset]["observation_date"]), time.min) - datetime(1899, 12, 30)).days if offset < len(pair_rows) else ""
            cached_value = float(pair_rows[offset]["rate"]) if offset < len(pair_rows) else ""
            live_chart_data.write_formula(
                row_idx, date_col,
                f'=IFERROR(INDEX(MarketObservations[Observation Date],{nth}),"")',
                workbook.add_format({"num_format": "dd-mmm-yyyy"}), cached_date,
            )
            live_chart_data.write_formula(
                row_idx, value_col,
                f'=IFERROR(INDEX(MarketObservations[Value],{nth}),"")',
                workbook.add_format({"num_format": "#,##0.0000"}), cached_value,
            )
    tenor_columns = {}
    for tenor_idx, tenor in enumerate((91, 182, 364)):
        date_col = 6 + tenor_idx * 2
        value_col = date_col + 1
        date_letter = chr(ord("A") + date_col)
        tenor_rows = sorted(
            [r for r in bills if int(r["tenor_days"]) == tenor],
            key=lambda r: as_date(r["auction_date"]),
        )
        live_chart_data.write(0, date_col, f"{tenor}-day auction date")
        live_chart_data.write(0, value_col, f"{tenor}-day yield")
        tenor_columns[tenor] = (date_col, value_col)
        for offset in range(2000):
            row_idx = offset + 1
            excel_row = row_idx + 1
            match_row = (
                '(ROW(MarketObservations[Observation Date])-'
                'ROW(INDEX(MarketObservations[Observation Date],1,1))+1)/'
                '((MarketObservations[Series Type]="Treasury bill")*'
                f'(MarketObservations[Tenor (Days)]={tenor}))'
            )
            nth = f"AGGREGATE(15,6,{match_row},ROWS(${date_letter}$2:{date_letter}{excel_row}))"
            cached_date = (datetime.combine(as_date(tenor_rows[offset]["auction_date"]), time.min) - datetime(1899, 12, 30)).days if offset < len(tenor_rows) else ""
            cached_value = float(tenor_rows[offset]["accepted_rate"]) if offset < len(tenor_rows) else ""
            live_chart_data.write_formula(
                row_idx, date_col,
                f'=IFERROR(INDEX(MarketObservations[Observation Date],{nth}),"")',
                workbook.add_format({"num_format": "dd-mmm-yyyy"}), cached_date,
            )
            live_chart_data.write_formula(
                row_idx, value_col,
                f'=IFERROR(INDEX(MarketObservations[Value],{nth}),"")',
                workbook.add_format({"num_format": "0.0000%"}), cached_value,
            )


    opening_fx = workbook.add_chart({"type": "line"})
    for pair_idx, pair in enumerate(("USD/KES", "GBP/KES", "EUR/KES")):
        if any(r["instrument"] == pair for r in fx):
            opening_fx.add_series({
                "name": pair,
                "categories": ["Live Chart Data", 1, pair_columns[pair][0], 2000, pair_columns[pair][0]],
                "values": ["Live Chart Data", 1, pair_columns[pair][1], 2000, pair_columns[pair][1]],
                "line": {"color": [teal, blue, gold][pair_idx], "width": 2.1},
                "marker": {"type": "none"},
            })
    opening_fx.set_title({"name": "CBK foreign-exchange observations"})
    opening_fx.set_x_axis({"name": "Observation date", "date_axis": True, "num_format": "mmm-yy"})
    opening_fx.set_y_axis({"name": "KES per foreign-currency unit", "num_format": "#,##0.00"})
    opening_fx.set_legend({"position": "bottom"})
    opening_fx.set_size({"width": 480, "height": 275})
    if all_fx_dates:
        start.insert_chart("B13", opening_fx)

    opening_bill = workbook.add_chart({"type": "line"})
    for tenor_idx, tenor in enumerate((91, 182, 364)):
        if any(int(r["tenor_days"]) == tenor for r in bills):
            opening_bill.add_series({
                "name": f"{tenor}-day",
                "categories": ["Live Chart Data", 1, tenor_columns[tenor][0], 2000, tenor_columns[tenor][0]],
                "values": ["Live Chart Data", 1, tenor_columns[tenor][1], 2000, tenor_columns[tenor][1]],
                "line": {"color": [teal, blue, gold][tenor_idx], "width": 2.1},
                "marker": {"type": "circle", "size": 3},
            })
    opening_bill.set_title({"name": "CBK Treasury-bill auction yields"})
    opening_bill.set_x_axis({"name": "Auction date", "date_axis": True, "num_format": "mmm-yy"})
    opening_bill.set_y_axis({"name": "Accepted yield", "num_format": "0.00%"})
    opening_bill.set_legend({"position": "bottom"})
    opening_bill.set_size({"width": 480, "height": 275})
    if all_bill_dates:
        start.insert_chart("E13", opening_bill)

    # Fixed-income portfolio inputs and linked calculations.
    model = workbook.add_worksheet("Portfolio Model")
    model.hide_gridlines(2)
    model.set_tab_color(green)
    model.freeze_panes(5, 0)
    for col, width in enumerate([30, 22, 20, 20, 24, 17, 22, 42]):
        model.set_column(col, col, width)
    model.merge_range("A1:H1", "FIXED-INCOME PORTFOLIO MODEL", title)
    model.merge_range("A2:H2", "Enter KES market values and your own assumptions. Treasury-bill expected yields link to the latest connected CBK auction observations.", note)
    model.merge_range("A4:H4", "Yellow cells with blue text are editable assumptions. Rates are annual decimal figures.", note)
    headers = ["Asset / Position", "Market Value (KES)", "Expected Annual Return", "Volatility Assumption", "Expected Annual P&L (KES)", "Portfolio Weight", "Weighted Volatility Exposure", "Return / Assumption Basis"]
    model.write_row(4, 0, headers, header)
    assets = [
        ("91-day Treasury Bill", 91, "Latest CBK accepted yield"),
        ("182-day Treasury Bill", 182, "Latest CBK accepted yield"),
        ("364-day Treasury Bill", 364, "Latest CBK accepted yield"),
        ("Government Bond", None, "User-entered return assumption"),
        ("Cash / Deposits", None, "User-entered return assumption"),
        ("Other Investment", None, "User-entered return assumption"),
    ]
    first, last = 5, 10
    total_row = 11
    total_excel = total_row + 1
    for i, (name, tenor, basis) in enumerate(assets):
        r = first + i
        er = r + 1
        model.write(r, 0, name, body)
        model.write_number(r, 1, 0, input_money)
        if tenor:
            model.write_formula(
                r, 2,
                f'=IFERROR(LOOKUP(2,1/((MarketObservations[Series Type]="Treasury bill")*(MarketObservations[Tenor (Days)]={tenor})),MarketObservations[Value]),0)',
                calc_pct, 0,
            )
        else:
            model.write_number(r, 2, 0, input_pct)
        model.write_number(r, 3, 0, input_pct)
        model.write_formula(r, 4, f"=B{er}*C{er}", calc_money, 0)
        model.write_formula(r, 5, f"=IFERROR(B{er}/$B${total_excel},0)", calc_pct, 0)
        model.write_formula(r, 6, f"=F{er}*D{er}", calc_pct, 0)
        model.write(r, 7, basis, body)
    model.write(total_row, 0, "TOTAL PORTFOLIO", total_money)
    model.write_formula(total_row, 1, f"=SUM(B{first + 1}:B{last + 1})", total_money, 0)
    model.write_blank(total_row, 2, None, total_money)
    model.write_blank(total_row, 3, None, total_money)
    model.write_formula(total_row, 4, f"=SUM(E{first + 1}:E{last + 1})", total_money, 0)
    model.write_formula(total_row, 5, f"=SUM(F{first + 1}:F{last + 1})", total_pct, 0)
    correlation_variance_terms = " + ".join(["'Portfolio Correlations'!C5*G6*G7", "'Portfolio Correlations'!D5*G6*G8", "'Portfolio Correlations'!E5*G6*G9", "'Portfolio Correlations'!F5*G6*G10", "'Portfolio Correlations'!G5*G6*G11", "'Portfolio Correlations'!D6*G7*G8", "'Portfolio Correlations'!E6*G7*G9", "'Portfolio Correlations'!F6*G7*G10", "'Portfolio Correlations'!G6*G7*G11", "'Portfolio Correlations'!E7*G8*G9", "'Portfolio Correlations'!F7*G8*G10", "'Portfolio Correlations'!G7*G8*G11", "'Portfolio Correlations'!F8*G9*G10", "'Portfolio Correlations'!G8*G9*G11", "'Portfolio Correlations'!G9*G10*G11"])
    model.write_formula(total_row, 6, f"=SQRT(MAX(0,SUMSQ(G{first + 1}:G{last + 1})+2*({correlation_variance_terms})))", total_pct, 0)
    model.write(total_row, 7, "Portfolio volatility uses the editable correlation matrix and user-entered volatility assumptions.", note)
    model.set_row(1, 32)
    model.set_row(3, 32)
    model.set_row(4, 34)
    model.set_row(total_row, 26)
    model.autofilter(4, 0, last, 7)
    model.conditional_format(first, 5, last, 5, {"type": "data_bar", "bar_color": teal, "bar_solid": True})

    # Editable symmetric correlation matrix for portfolio volatility.
    correlations = workbook.add_worksheet("Portfolio Correlations")
    correlations.hide_gridlines(2)
    correlations.set_tab_color(gold)
    correlations.set_column("A:A", 31)
    correlations.set_column("B:G", 21)
    correlations.merge_range("A1:G1", "PORTFOLIO CORRELATION MATRIX", title)
    correlations.merge_range(
        "A2:G2",
        "Edit the yellow upper-triangle cells from -1.00 to +1.00. The lower triangle mirrors them automatically. The diagonal is fixed at 1.00. Correlation choices must form a valid positive-semidefinite matrix.",
        note,
    )
    correlations.write("A4", "Asset / Correlation", header)
    for j, (name, _, _) in enumerate(assets):
        correlations.write(3, j + 1, name, header)
    correlation_fmt = workbook.add_format({
        "font_size": 10, "font_color": "#0000FF", "bg_color": "#FFF2CC",
        "num_format": "0.00;[Red](0.00);-",
        "bottom": 1, "bottom_color": "#D9C27A",
    })
    mirror_fmt = workbook.add_format({
        "font_size": 10, "font_color": ink, "bg_color": pale,
        "num_format": "0.00;[Red](0.00);-",
    })
    diagonal_fmt = workbook.add_format({
        "bold": True, "font_size": 10, "font_color": navy,
        "bg_color": pale_teal, "num_format": "0.00",
    })
    for i, (name, _, _) in enumerate(assets):
        row_idx = 4 + i
        correlations.write(row_idx, 0, name, label)
        for j in range(len(assets)):
            col_idx = j + 1
            if i == j:
                correlations.write_number(row_idx, col_idx, 1.0, diagonal_fmt)
            elif i < j:
                correlations.write_number(row_idx, col_idx, 0.0, correlation_fmt)
                correlations.data_validation(
                    row_idx, col_idx, row_idx, col_idx,
                    {"validate": "decimal", "criteria": "between", "minimum": -1, "maximum": 1},
                )
            else:
                upper_col = chr(ord("B") + i)
                upper_row = 5 + j
                correlations.write_formula(row_idx, col_idx, f"={upper_col}{upper_row}", mirror_fmt, 0)
    correlations.freeze_panes(4, 1)
    correlations.conditional_format(
        4, 1, 9, 6,
        {"type": "3_color_scale", "min_color": "#F1D5D5", "mid_color": "#FFFFFF", "max_color": "#B7DDD0"},
    )

    # Customer-entered security positions, with currency conversion linked
    # to the latest FX quote in the CBK market table.
    holdings = workbook.add_worksheet("Portfolio Holdings")
    holdings.hide_gridlines(2)
    holdings.set_tab_color(green)
    holdings.freeze_panes(4, 0)
    for col, width in enumerate([30, 20, 13, 16, 19, 18, 22, 22, 22, 18, 22, 17, 40]):
        holdings.set_column(col, col, width)
    holdings.merge_range("A1:M1", "PORTFOLIO HOLDINGS REGISTER", title)
    holdings.merge_range(
        "A2:M2",
        "Enter each asset or security below. Current price, units, cost basis and yield are user inputs; FX conversion for USD, GBP and EUR uses the latest CBK quote in MarketObservations.",
        note,
    )
    holdings.merge_range(
        "A3:M3",
        "Blue text on pale-yellow cells is editable. KES market value = units × current price × FX rate. Unrealised P&L = market value − KES cost basis. Annual income is an estimate, not a guaranteed payment.",
        note,
    )
    holding_headers = [
        "Security / Asset", "Asset Class", "Currency", "Units / Nominal",
        "Current Price / Unit", "FX to KES", "Market Value (KES)",
        "Cost Basis (KES)", "Unrealised P&L (KES)", "Expected Income Yield",
        "Annual Income Estimate (KES)", "Valuation Date", "Source / Notes",
    ]
    holding_rows = [
        ["", "", "KES", 0, 0, 1, 0, 0, 0, 0, 0, None, ""]
        for _ in range(20)
    ]
    holdings.add_table(
        3, 0, 23, 12,
        {
            "name": "PortfolioPositions",
            "style": "Table Style Medium 2",
            "columns": [{"header": h} for h in holding_headers],
            "data": holding_rows,
        },
    )
    holding_input = workbook.add_format({
        "font_size": 9, "font_color": "#0000FF", "bg_color": "#FFF2CC",
        "text_wrap": True, "valign": "vcenter",
    })
    holding_input_num = workbook.add_format({
        "font_size": 9, "font_color": "#0000FF", "bg_color": "#FFF2CC",
        "num_format": '#,##0.0000;[Red](#,##0.0000);-',
    })
    holding_input_money = workbook.add_format({
        "font_size": 9, "font_color": "#0000FF", "bg_color": "#FFF2CC",
        "num_format": '"KES " #,##0.00;[Red]("KES " #,##0.00);-',
    })
    holding_input_pct = workbook.add_format({
        "font_size": 9, "font_color": "#0000FF", "bg_color": "#FFF2CC",
        "num_format": '0.00%;[Red](0.00%);-',
    })
    holding_calc_num = workbook.add_format({"font_size": 9, "font_color": ink, "num_format": '#,##0.0000;[Red](#,##0.0000);-'})
    holding_calc_money = workbook.add_format({"font_size": 9, "font_color": ink, "num_format": '"KES " #,##0.00;[Red]("KES " #,##0.00);-'})
    holding_calc_pct = workbook.add_format({"font_size": 9, "font_color": ink, "num_format": "0.00%"})
    holding_date = workbook.add_format({"font_size": 9, "font_color": "#0000FF", "bg_color": "#FFF2CC", "num_format": "dd-mmm-yyyy"})
    for row_idx in range(4, 24):
        er = row_idx + 1
        holdings.write(row_idx, 0, "", holding_input)
        holdings.write(row_idx, 1, "", holding_input)
        holdings.write(row_idx, 2, "KES", holding_input)
        holdings.write_number(row_idx, 3, 0, holding_input_num)
        holdings.write_number(row_idx, 4, 0, holding_input_money)
        fx_formula = (
            f'=IF(C{er}="KES",1,'
            f'IF(C{er}="USD",IFERROR(LOOKUP(2,1/((MarketObservations[Series Type]="FX")*(MarketObservations[Instrument]="USD/KES")),MarketObservations[Value]),0),'
            f'IF(C{er}="GBP",IFERROR(LOOKUP(2,1/((MarketObservations[Series Type]="FX")*(MarketObservations[Instrument]="GBP/KES")),MarketObservations[Value]),0),'
            f'IF(C{er}="EUR",IFERROR(LOOKUP(2,1/((MarketObservations[Series Type]="FX")*(MarketObservations[Instrument]="EUR/KES")),MarketObservations[Value]),0),0))))'
        )
        holdings.write_formula(row_idx, 5, fx_formula, holding_calc_num, 1)
        holdings.write_formula(row_idx, 6, f"=D{er}*E{er}*F{er}", holding_calc_money, 0)
        holdings.write_number(row_idx, 7, 0, holding_input_money)
        holdings.write_formula(row_idx, 8, f"=G{er}-H{er}", holding_calc_money, 0)
        holdings.write_number(row_idx, 9, 0, holding_input_pct)
        holdings.write_formula(row_idx, 10, f"=G{er}*J{er}", holding_calc_money, 0)
        holdings.write_blank(row_idx, 11, None, holding_date)
        holdings.write(row_idx, 12, "", holding_input)
    holdings.data_validation("B5:B24", {"validate": "list", "source": ["Treasury bill", "Government bond", "Equity", "ETF", "Cash", "Foreign currency", "Other"]})
    holdings.data_validation("C5:C24", {"validate": "list", "source": ["KES", "USD", "GBP", "EUR"]})
    holdings.data_validation("D5:E24", {"validate": "decimal", "criteria": ">=", "value": 0})
    holdings.data_validation("J5:J24", {"validate": "decimal", "criteria": "between", "minimum": 0, "maximum": 1})
    holdings.conditional_format("I5:I24", {"type": "cell", "criteria": ">=", "value": 0, "format": workbook.add_format({"font_color": green, "num_format": '"KES " #,##0.00'})})
    holdings.conditional_format("I5:I24", {"type": "cell", "criteria": "<", "value": 0, "format": workbook.add_format({"font_color": "#C45151", "num_format": '"KES " #,##0.00'})})
    holdings.write("A26", "TOTAL HOLDINGS", total_money)
    holdings.write_formula("G26", "=SUM(G5:G24)", total_money, 0)
    holdings.write_formula("H26", "=SUM(H5:H24)", total_money, 0)
    holdings.write_formula("I26", "=SUM(I5:I24)", total_money, 0)
    holdings.write_formula("K26", "=SUM(K5:K24)", total_money, 0)
    holdings.write_formula("D26", '=COUNTIF(G5:G24,">0")', body, 0)
    holdings.write("E26", "Active positions", body)
    holdings.merge_range(
        "A28:M29",
        "Pricing limitation: this register does not fetch live security prices or broker valuations. Enter the latest price and cost basis yourself. Only the USD/KES, GBP/KES and EUR/KES currency conversion is linked to the CBK-fed market table. Portfolio values and estimated income update when inputs or the connected FX feed change.",
        note,
    )

    # Dashboard charts and linked metrics.
    dash = workbook.add_worksheet("Portfolio Dashboard")
    dash.hide_gridlines(2)
    dash.set_tab_color(green)
    dash.set_column("A:A", 23)
    dash.set_column("B:B", 19)
    dash.set_column("C:C", 4)
    dash.set_column("D:D", 24)
    dash.set_column("E:E", 19)
    dash.set_column("F:F", 4)
    dash.set_column("G:G", 24)
    dash.set_column("H:H", 19)
    dash.merge_range("A1:H1", "PORTFOLIO DASHBOARD", title)
    dash.merge_range("A2:H2", "Update Portfolio Model, Portfolio Correlations and Portfolio Holdings to recalculate the KPIs and charts. Holding prices and cost basis are entered by the customer; foreign-currency conversion uses the connected CBK market table.", note)
    kpis = [
        ("Strategic Model Value", "B5", f"='Portfolio Model'!B{total_excel}", calc_money, 0),
        ("Expected Annual Return", "D5", f"=IFERROR('Portfolio Model'!E{total_excel}/'Portfolio Model'!B{total_excel},0)", calc_pct, 0),
        ("Expected Annual P&L", "F5", f"='Portfolio Model'!E{total_excel}", calc_money, 0),
        ("Estimated Annual Volatility", "H5", f"='Portfolio Model'!G{total_excel}", calc_pct, 0),
        ("One-day VaR (95%)", "B8", "=1.645*H5*B5/SQRT(252)", calc_money, 0),
        ("Concentration (HHI)", "D8", f"=SUMSQ('Portfolio Model'!F{first + 1}:F{last + 1})", calc_num, 0),
        ("Funded Positions", "F8", f'=COUNTIF(\'Portfolio Model\'!B{first + 1}:B{last + 1},">0")', calc_num, 0),
        ("Allocation Check", "H8", f'=IF(ABS(\'Portfolio Model\'!F{total_excel}-1)<0.0001,"Fully allocated","Review weights")', body, "No funded positions"),
        ("Holdings Market Value", "B11", "='Portfolio Holdings'!G26", calc_money, 0),
        ("Unrealised P&L", "D11", "='Portfolio Holdings'!I26", calc_money, 0),
        ("Annual Income Estimate", "F11", "='Portfolio Holdings'!K26", calc_money, 0),
        ("Active Holdings", "H11", '=COUNTIF(\'Portfolio Holdings\'!G5:G24,">0")', calc_num, 0),
    ]
    for label_text, cell, formula, fmt, cached in kpis:
        letters = "".join(ch for ch in cell if ch.isalpha())
        row_num = int("".join(ch for ch in cell if ch.isdigit()))
        col_num = ord(letters) - ord("A")
        dash.write(row_num - 2, col_num, label_text, label)
        dash.merge_range(row_num - 1, col_num, row_num, min(col_num + 1, 7), "", fmt)
        dash.write_formula(row_num - 1, col_num, formula, fmt, cached)
    dash.merge_range("A13:H14", "Strategic model values are based on asset-class allocations and expected-return inputs. Holdings values use customer-entered security prices and cost basis; foreign-currency holdings translate at the latest connected CBK quote. Risk statistics use the editable correlation matrix and remain model estimates, not forecasts.", note)
    allocation = workbook.add_chart({"type": "doughnut"})
    allocation.add_series({
        "name": "Portfolio weight",
        "categories": ["Portfolio Model", first, 0, last, 0],
        "values": ["Portfolio Model", first, 5, last, 5],
        "data_labels": {"category": True, "percentage": True},
    })
    allocation.set_title({"name": "Portfolio allocation"})
    allocation.set_legend({"position": "bottom"})
    allocation.set_hole_size(58)
    allocation.set_size({"width": 520, "height": 310})
    dash.insert_chart("A16", allocation)
    pnl = workbook.add_chart({"type": "column"})
    pnl.add_series({
        "name": "Expected annual P&L (KES)",
        "categories": ["Portfolio Model", first, 0, last, 0],
        "values": ["Portfolio Model", first, 4, last, 4],
        "fill": {"color": teal}, "border": {"none": True},
        "data_labels": {"value": True, "num_format": '"KES " #,##0'},
    })
    pnl.set_title({"name": "Expected annual P&L by position"})
    pnl.set_y_axis({"name": "KES", "num_format": '"KES " #,##0'})
    pnl.set_legend({"none": True})
    pnl.set_size({"width": 520, "height": 310})
    dash.insert_chart("E16", pnl)
    risk_exposure = workbook.add_chart({"type": "bar"})
    risk_exposure.add_series({
        "name": "Weighted volatility exposure",
        "categories": ["Portfolio Model", first, 0, last, 0],
        "values": ["Portfolio Model", first, 6, last, 6],
        "fill": {"color": gold},
        "border": {"none": True},
        "data_labels": {"value": True, "num_format": "0.00%"},
    })
    risk_exposure.set_title({"name": "Weighted volatility exposure by asset"})
    risk_exposure.set_x_axis({"name": "Annual volatility exposure", "num_format": "0.00%"})
    risk_exposure.set_legend({"none": True})
    risk_exposure.set_size({"width": 820, "height": 300})
    dash.insert_chart("A33", risk_exposure)
    holdings_value_chart = workbook.add_chart({"type": "bar"})
    holdings_value_chart.add_series({
        "name": "Market Value (KES)",
        "categories": ["Portfolio Holdings", 4, 0, 23, 0],
        "values": ["Portfolio Holdings", 4, 6, 23, 6],
        "fill": {"color": teal},
        "border": {"none": True},
        "data_labels": {"value": True, "num_format": '"KES " #,##0'},
    })
    holdings_value_chart.set_title({"name": "Market value by holding"})
    holdings_value_chart.set_x_axis({"name": "KES", "num_format": '"KES " #,##0'})
    holdings_value_chart.set_legend({"none": True})
    holdings_value_chart.set_size({"width": 620, "height": 320})
    dash.insert_chart("A50", holdings_value_chart)

    holdings_pnl_chart = workbook.add_chart({"type": "bar"})
    holdings_pnl_chart.add_series({
        "name": "Unrealised P&L (KES)",
        "categories": ["Portfolio Holdings", 4, 0, 23, 0],
        "values": ["Portfolio Holdings", 4, 8, 23, 8],
        "fill": {"color": gold},
        "border": {"none": True},
        "data_labels": {"value": True, "num_format": '"KES " #,##0'},
    })
    holdings_pnl_chart.set_title({"name": "Unrealised P&L by holding"})
    holdings_pnl_chart.set_x_axis({"name": "KES", "num_format": '"KES " #,##0'})
    holdings_pnl_chart.set_legend({"none": True})
    holdings_pnl_chart.set_size({"width": 620, "height": 320})
    dash.insert_chart("E50", holdings_pnl_chart)



    # Bond analytics: editable assumptions, cash-flow valuation, duration,
    # convexity and a native Excel yield-sensitivity chart.
    bond = workbook.add_worksheet("Bond Model")
    bond.hide_gridlines(2)
    bond.set_tab_color(gold)
    bond.set_column("A:A", 27)
    bond.set_column("B:B", 18)
    bond.set_column("C:J", 17)
    bond.set_column("L:L", 18)
    bond.set_column("M:M", 20)
    bond.merge_range("A1:M1", "GOVERNMENT BOND VALUATION & RISK", title)
    bond.merge_range("A2:M2", "Editable conventional fixed-coupon bond model using periodic compounding. Cash-flow schedule, price, duration and convexity update in Excel.", note)
    bond_input_integer = workbook.add_format({"font_size": 10, "font_color": "#0000FF", "bg_color": "#FFF2CC", "num_format": "0"})
    for cell, label_text, val in [
        ("A4", "Face value (KES)", 1000),
        ("A5", "Annual coupon rate", 0.10),
        ("A6", "Annual yield to maturity", 0.09),
        ("A7", "Years to maturity", 5),
        ("A8", "Coupon payments per year", 2),
    ]:
        bond.write(cell, label_text, label)
        target = "B" + cell[1:]
        bond.write_number(target, val, input_money if cell == "A4" else input_pct if cell in ("A5", "A6") else bond_input_integer)
    bond.write("A10", "Model price on coupon date (KES)", label)
    bond.write_formula("B10", "=SUM(G15:G374)", calc_money, 0)
    bond.write("A11", "Macaulay duration (years)", label)
    bond.write_formula("B11", "=SUM(I15:I374)", calc_num, 0)
    bond.write("A12", "Modified duration (years)", label)
    bond.write_formula("B12", "=IFERROR(B11/(1+B6/B8),0)", calc_num, 0)
    bond.write("A13", "Convexity (years squared)", label)
    bond.write_formula("B13", "=SUM(J15:J374)", calc_num, 0)
    bond.write("D10", "Current yield", label)
    bond.write_formula("E10", "=IFERROR(B4*B5/B10,0)", calc_pct, 0)
    bond.write("D11", "Yield convention", label)
    bond.merge_range("E11:F11", "Nominal annual YTM, periodic compounding", body)
    bond.write("D12", "Cash-flow frequency", label)
    bond.write_formula("E12", "=B8", calc_num, 2)
    bond.write("D13", "Model limitation", label)
    bond.merge_range("E13:J13", "Excludes accrued interest, settlement date, tax, liquidity and issuer-specific terms.", note)
    bond.write_row("A14", ["Period", "Time (years)", "Coupon (KES)", "Principal (KES)", "Total cash flow", "Discount factor", "Present value (KES)", "PV weight", "Duration contribution", "Convexity contribution"], header)
    for idx, period in enumerate(range(1, 361), start=14):
        er = idx + 1
        bond.write_number(idx, 0, period, body)
        bond.write_formula(idx, 1, f"=IF(A{er}<=$B$7*$B$8,A{er}/$B$8,0)", calc_num, 0)
        bond.write_formula(idx, 2, f"=IF(A{er}<=$B$7*$B$8,$B$4*$B$5/$B$8,0)", calc_money, 0)
        bond.write_formula(idx, 3, f"=IF(A{er}=$B$7*$B$8,$B$4,0)", calc_money, 0)
        bond.write_formula(idx, 4, f"=C{er}+D{er}", calc_money, 0)
        bond.write_formula(idx, 5, f"=IF(E{er}>0,1/(1+$B$6/$B$8)^A{er},0)", calc_num, 0)
        bond.write_formula(idx, 6, f"=E{er}*F{er}", calc_money, 0)
        bond.write_formula(idx, 7, f"=IFERROR(G{er}/$B$10,0)", calc_pct, 0)
        bond.write_formula(idx, 8, f"=B{er}*H{er}", calc_num, 0)
        bond.write_formula(idx, 9, f"=IFERROR(E{er}*A{er}*(A{er}+1)/($B$8^2*(1+$B$6/$B$8)^(A{er}+2))/$B$10,0)", calc_num, 0)
    bond.write_row("L14", ["Scenario YTM", "Model price (KES)"], header)
    for row_idx, delta in enumerate((-0.02, -0.015, -0.01, -0.005, 0, 0.005, 0.01, 0.015, 0.02), start=14):
        er = row_idx + 1
        bond.write_formula(row_idx, 11, f"=$B$6+({delta})", calc_pct, 0.09 + delta)
        bond.write_formula(row_idx, 12, f"=SUMPRODUCT($E$15:$E$374,1/(1+L{er}/$B$8)^$A$15:$A$374)", calc_money, 0)
    bond_chart = workbook.add_chart({"type": "line"})
    bond_chart.add_series({"name": "Bond price", "categories": ["Bond Model", 14, 11, 22, 11], "values": ["Bond Model", 14, 12, 22, 12], "line": {"color": blue, "width": 2.5}, "marker": {"type": "circle", "size": 4}})
    bond_chart.set_title({"name": "Bond price sensitivity to yield"})
    bond_chart.set_x_axis({"name": "Yield to maturity", "num_format": "0.00%"})
    bond_chart.set_y_axis({"name": "Price (KES)", "num_format": '"KES " #,##0'})
    bond_chart.set_legend({"none": True})
    bond_chart.set_size({"width": 540, "height": 310})
    bond.insert_chart("L26", bond_chart)
    bond.data_validation("B4", {"validate": "decimal", "criteria": ">", "value": 0})
    bond.data_validation("B5", {"validate": "decimal", "criteria": "between", "minimum": 0, "maximum": 1.5})
    bond.data_validation("B6", {"validate": "decimal", "criteria": "between", "minimum": -0.99, "maximum": 1})
    bond.data_validation("B7", {"validate": "integer", "criteria": "between", "minimum": 1, "maximum": 30})
    bond.data_validation("B8", {"validate": "list", "source": [1, 2, 4, 12]})
    bond.freeze_panes(14, 0)

    # Black-Scholes option pricing and Greeks, with a spot-price sensitivity plot.
    options = workbook.add_worksheet("Options & Greeks")
    options.hide_gridlines(2)
    options.set_tab_color(blue)
    options.set_column("A:A", 32)
    options.set_column("B:B", 20)
    options.set_column("C:C", 22)
    options.set_column("D:D", 20)
    options.set_column("E:E", 20)
    options.set_column("G:G", 18)
    options.set_column("H:J", 20)
    options.merge_range("A1:J1", "OPTIONS VALUATION & BLACK–SCHOLES GREEKS", title)
    options.merge_range("A2:J2", "European option illustration on a non-dividend-paying underlying. Rates are continuously compounded; volatility and time are annualised.", note)
    option_inputs = [
        ("Spot price / underlying (KES)", 130.0, input_money),
        ("Strike price (KES)", 130.0, input_money),
        ("Time to expiry (years)", 0.5, body),
        ("Risk-free rate (continuous)", 0.09, input_pct),
        ("Annual volatility", 0.20, input_pct),
    ]
    for offset, (label_text, val, fmt_obj) in enumerate(option_inputs, start=4):
        options.write(offset - 1, 0, label_text, label)
        options.write_number(offset - 1, 1, val, fmt_obj)
    options.write("A10", "d₁", label)
    options.write_formula("B10", "=(LN(B4/B5)+(B7+B8^2/2)*B6)/(B8*SQRT(B6))", calc_num, 0)
    options.write("A11", "d₂", label)
    options.write_formula("B11", "=B10-B8*SQRT(B6)", calc_num, 0)
    options.write_row("A13", ["Measure", "Call", "Put", "Unit / convention"], header)
    option_formulas = [
        ("Black–Scholes value", "=B4*NORM.S.DIST(B10,TRUE)-B5*EXP(-B7*B6)*NORM.S.DIST(B11,TRUE)", "=B5*EXP(-B7*B6)*NORM.S.DIST(-B11,TRUE)-B4*NORM.S.DIST(-B10,TRUE)", "KES per option unit"),
        ("Delta", "=NORM.S.DIST(B10,TRUE)", "=NORM.S.DIST(B10,TRUE)-1", "Price sensitivity"),
        ("Gamma", "=NORM.S.DIST(B10,FALSE)/(B4*B8*SQRT(B6))", "=NORM.S.DIST(B10,FALSE)/(B4*B8*SQRT(B6))", "Delta sensitivity"),
        ("Vega", "=B4*NORM.S.DIST(B10,FALSE)*SQRT(B6)/100", "=B4*NORM.S.DIST(B10,FALSE)*SQRT(B6)/100", "KES per 1 volatility point"),
        ("Theta", "=(-B4*NORM.S.DIST(B10,FALSE)*B8/(2*SQRT(B6))-B7*B5*EXP(-B7*B6)*NORM.S.DIST(B11,TRUE))/365", "=(-B4*NORM.S.DIST(B10,FALSE)*B8/(2*SQRT(B6))+B7*B5*EXP(-B7*B6)*NORM.S.DIST(-B11,TRUE))/365", "KES per day"),
        ("Rho", "=B5*B6*EXP(-B7*B6)*NORM.S.DIST(B11,TRUE)/100", "=-B5*B6*EXP(-B7*B6)*NORM.S.DIST(-B11,TRUE)/100", "KES per 1 percentage point"),
    ]
    for row_idx, (measure, call_formula, put_formula, unit_text) in enumerate(option_formulas, start=13):
        er = row_idx + 1
        options.write(row_idx, 0, measure, body)
        options.write_formula(row_idx, 1, call_formula, calc_num, 0)
        options.write_formula(row_idx, 2, put_formula, calc_num, 0)
        options.write(row_idx, 3, unit_text, body)
    options.merge_range("A21:D23", "Model limitations: European exercise only; no dividends, discrete distributions, volatility smile/skew, transaction costs, early exercise or counterparty credit effects. Greeks are local sensitivities, not predictions.", note)
    options.write_row("G4", ["Spot scenario", "Call value", "Put value"], header)
    for idx, mult in enumerate((0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.00, 1.05, 1.10, 1.15, 1.20, 1.25, 1.30), start=4):
        er = idx + 1
        options.write_formula(idx, 6, f"=$B$4*{mult}", calc_money, 130 * mult)
        d1 = f"(LN(G{er}/$B$5)+($B$7+$B$8^2/2)*$B$6)/($B$8*SQRT($B$6))"
        d2 = f"({d1}-$B$8*SQRT($B$6))"
        options.write_formula(idx, 7, f"=G{er}*NORM.S.DIST({d1},TRUE)-$B$5*EXP(-$B$7*$B$6)*NORM.S.DIST({d2},TRUE)", calc_num, 0)
        options.write_formula(idx, 8, f"=$B$5*EXP(-$B$7*$B$6)*NORM.S.DIST(-{d2},TRUE)-G{er}*NORM.S.DIST(-{d1},TRUE)", calc_num, 0)
    option_chart = workbook.add_chart({"type": "line"})
    option_chart.add_series({"name": "Call", "categories": ["Options & Greeks", 4, 6, 16, 6], "values": ["Options & Greeks", 4, 7, 16, 7], "line": {"color": teal, "width": 2.2}})
    option_chart.add_series({"name": "Put", "categories": ["Options & Greeks", 4, 6, 16, 6], "values": ["Options & Greeks", 4, 8, 16, 8], "line": {"color": gold, "width": 2.2}})
    option_chart.set_title({"name": "Option value versus underlying price"})
    option_chart.set_x_axis({"name": "Underlying price (KES)", "num_format": '"KES " #,##0'})
    option_chart.set_y_axis({"name": "Option value (KES)", "num_format": '"KES " #,##0'})
    option_chart.set_legend({"position": "bottom"})
    option_chart.set_size({"width": 560, "height": 315})
    options.insert_chart("G20", option_chart)
    options.data_validation("B4:B5", {"validate": "decimal", "criteria": ">", "value": 0})
    options.data_validation("B6", {"validate": "decimal", "criteria": ">", "value": 0})
    options.data_validation("B8", {"validate": "decimal", "criteria": ">", "value": 0})
    options.freeze_panes(13, 0)

    # Transparent portfolio rate-shock analysis linked to the editable portfolio.
    stress = workbook.add_worksheet("Risk & Stress")
    stress.hide_gridlines(2)
    stress.set_tab_color("#C45151")
    stress.set_column("A:A", 25)
    stress.set_column("B:E", 22)
    stress.set_column("F:F", 28)
    stress.merge_range("A1:F1", "PORTFOLIO RISK & RATE-SHOCK ANALYSIS", title)
    stress.merge_range("A2:F2", "Bond values are shocked with the duration–convexity approximation. Treasury-bill values show a simple reinvestment-yield sensitivity over each bill tenor.", note)
    stress.write_row("A4", ["Scenario", "Yield shift", "Bond price P/L (KES)", "T-bill reinvestment change (KES)", "Combined P/L (KES)", "Interpretation"], header)
    scenarios = [
        ("Sharp sell-off", 0.02, "Rates rise 200 bps"),
        ("Bear steepening", 0.01, "Rates rise 100 bps"),
        ("Moderate sell-off", 0.005, "Rates rise 50 bps"),
        ("Unchanged", 0, "No rate shock"),
        ("Moderate rally", -0.005, "Rates fall 50 bps"),
        ("Strong rally", -0.01, "Rates fall 100 bps"),
    ]
    for row_idx, (name, shift, meaning) in enumerate(scenarios, start=4):
        er = row_idx + 1
        stress.write(row_idx, 0, name, body)
        stress.write_number(row_idx, 1, shift, calc_pct)
        stress.write_formula(row_idx, 2, f"='Portfolio Model'!B9*(-'Bond Model'!B12*B{er}+0.5*'Bond Model'!B13*B{er}^2)", calc_money, 0)
        bill_formula = (
            f"='Portfolio Model'!B6*B{er}*91/365"
            f"+'Portfolio Model'!B7*B{er}*182/365"
            f"+'Portfolio Model'!B8*B{er}*364/365"
        )
        stress.write_formula(row_idx, 3, bill_formula, calc_money, 0)
        stress.write_formula(row_idx, 4, f"=C{er}+D{er}", calc_money, 0)
        stress.write(row_idx, 5, meaning, body)
    stress.merge_range("A12:F14", "Limitations: duration–convexity is a local approximation and assumes a parallel yield shock. The bill calculation is an illustrative reinvestment-income change, not a mark-to-market bill price shock. It excludes correlation, curve twists, credit spreads, liquidity, taxes and transaction costs.", note)
    stress_chart = workbook.add_chart({"type": "column"})
    stress_chart.add_series({"name": "Bond price impact", "categories": ["Risk & Stress", 4, 0, 9, 0], "values": ["Risk & Stress", 4, 2, 9, 2], "fill": {"color": blue}})
    stress_chart.add_series({"name": "T-bill reinvestment impact", "categories": ["Risk & Stress", 4, 0, 9, 0], "values": ["Risk & Stress", 4, 3, 9, 3], "fill": {"color": gold}})
    stress_chart.set_title({"name": "Portfolio impact across rate scenarios"})
    stress_chart.set_y_axis({"name": "Change in value / income (KES)", "num_format": '"KES " #,##0'})
    stress_chart.set_legend({"position": "bottom"})
    stress_chart.set_size({"width": 700, "height": 340})
    stress.insert_chart("A16", stress_chart)

    # Historical FX moving-average research. Signals are lagged one observation
    # so the current return is never used to generate its own position.
    backtest = workbook.add_worksheet("FX Backtesting")
    backtest.hide_gridlines(2)
    backtest.set_tab_color("#C45151")
    backtest.set_column("A:A", 16)
    backtest.set_column("B:B", 14)
    backtest.set_column("C:C", 18)
    backtest.set_column("D:I", 18)
    backtest.set_column("J:J", 58)
    backtest.merge_range("A1:J1", "FX MOVING-AVERAGE BACKTEST RESEARCH", title)
    backtest.merge_range("A2:J2", "20/60-observation moving-average quote-index strategy; the signal is based on the latest 20 and 60 observations and applied to the next observation. Ten-basis-point cost is charged on each position change. Historical simulation only.", note)
    backtest.merge_range("A4:J4", "SUMMARY BY CURRENCY PAIR", section)
    backtest.write_row("A5", ["Pair", "Observations", "Buy & hold", "Strategy net return", "Strategy max drawdown", "Entries / exits", "Average exposure", "Short window", "Long window", "Interpretation"], header)
    summary_rows = []
    detail_rows = []
    pair_detail_ranges = {}
    for pair in ("USD/KES", "GBP/KES", "EUR/KES"):
        pair_start = len(detail_rows)
        series = sorted(
            [r for r in fx if r["instrument"] == pair],
            key=lambda r: as_date(r["observation_date"]),
        )
        levels = [float(r["rate"]) for r in series]
        strategy_index = 1.0
        buy_hold_index = 1.0
        last_position = 0
        strategy_levels = [1.0]
        entries = 0
        active_days = 0
        for i, record in enumerate(series):
            daily_return = levels[i] / levels[i - 1] - 1 if i > 0 and levels[i - 1] else 0.0
            short_avg = sum(levels[max(0, i - 19):i + 1]) / min(i + 1, 20)
            long_avg = sum(levels[max(0, i - 59):i + 1]) / min(i + 1, 60)
            position = 1 if i >= 59 and short_avg > long_avg else 0
            # The previous close's signal earns today's return, preventing look-ahead.
            prior_position = last_position if i > 0 else 0
            switched = 1 if position != last_position and i >= 59 else 0
            if switched:
                entries += 1
            net_return = (prior_position * daily_return) - (0.001 if switched else 0.0)
            strategy_index *= 1 + net_return
            buy_hold_index *= 1 + daily_return
            if prior_position:
                active_days += 1
            strategy_levels.append(strategy_index)
            detail_rows.append([
                datetime.combine(as_date(record["observation_date"]), time.min),
                pair, levels[i], daily_return,
                short_avg if i >= 19 else None,
                long_avg if i >= 59 else None,
                prior_position, net_return, buy_hold_index, strategy_index,
            ])
            last_position = position
        pair_detail_ranges[pair] = (pair_start, len(detail_rows) - pair_start)
        summary_rows.append([
            pair, len(series), buy_hold_index - 1 if series else None,
            strategy_index - 1 if series else None, max_drawdown(strategy_levels),
            entries, active_days / max(1, len(series)), 20, 60,
            "Lagged historical simulation; no forecast or trade instruction.",
        ])
    for row_idx, row in enumerate(summary_rows, start=5):
        backtest.write(row_idx, 0, row[0], body)
        backtest.write_number(row_idx, 1, row[1], body)
        for col in (2, 3, 4, 6):
            backtest.write_number(row_idx, col, row[col] if row[col] is not None else 0, calc_pct)
        backtest.write_number(row_idx, 5, row[5], body)
        backtest.write_number(row_idx, 7, row[7], body)
        backtest.write_number(row_idx, 8, row[8], body)
        backtest.write(row_idx, 9, row[9], body)
    backtest.merge_range(
        "A10:J11",
        "Detail rows include the market quote, daily quote change, 20/60 observation averages, lagged position, strategy return after transaction costs, buy-and-hold quote index and strategy index. A pair needs more than 60 observations before the model can take a position.",
        note,
    )
    detail_header = ["Observation Date", "Currency Pair", "Market Quote", "Daily Quote Change", "SMA 20", "SMA 60", "Lagged Position", "Strategy Net Return", "Buy & Hold Quote Index", "Strategy Index"]
    backtest.write_row(12, 0, detail_header, header)
    for row_idx, row in enumerate(detail_rows, start=13):
        backtest.write_datetime(row_idx, 0, row[0], workbook.add_format({"num_format": "dd-mmm-yyyy"}))
        for col, val in enumerate(row[1:], start=1):
            if val is None:
                backtest.write_blank(row_idx, col, None, body)
            elif isinstance(val, (int, float)):
                fmt_obj = calc_pct if col in (3, 6, 7) else calc_num
                backtest.write_number(row_idx, col, val, fmt_obj)
            else:
                backtest.write(row_idx, col, val, body)
    if detail_rows:
        backtest.autofilter(12, 0, 12 + len(detail_rows), 9)
    for chart_idx, pair in enumerate(("USD/KES", "GBP/KES", "EUR/KES")):
        pair_start, pair_count = pair_detail_ranges.get(pair, (0, 0))
        if pair_count:
            first_row = 13 + pair_start
            last_row = first_row + pair_count - 1
            strategy_chart = workbook.add_chart({"type": "line"})
            strategy_chart.add_series({
                "name": "Buy & hold quote index",
                "categories": ["FX Backtesting", first_row, 0, last_row, 0],
                "values": ["FX Backtesting", first_row, 8, last_row, 8],
                "line": {"color": blue, "width": 1.6},
            })
            strategy_chart.add_series({
                "name": "Strategy index",
                "categories": ["FX Backtesting", first_row, 0, last_row, 0],
                "values": ["FX Backtesting", first_row, 9, last_row, 9],
                "line": {"color": teal, "width": 2.2},
            })
            strategy_chart.set_title({"name": pair + " · strategy vs buy & hold"})
            strategy_chart.set_x_axis({"name": "Observation date", "date_axis": True, "num_format": "mmm-yy"})
            strategy_chart.set_y_axis({"name": "Growth of 1.00", "num_format": "0.00"})
            strategy_chart.set_legend({"position": "bottom"})
            strategy_chart.set_size({"width": 620, "height": 275})
            backtest.insert_chart(3 + chart_idx * 17, 11, strategy_chart)
    backtest.freeze_panes(5, 0)


    # FX currency basket model mirroring the app's portfolio workspace.
    basket = workbook.add_worksheet("FX Basket Model")
    basket.hide_gridlines(2)
    basket.set_tab_color(blue)
    for col, width in enumerate([22, 18, 18, 23, 16, 22, 38, 28]):
        basket.set_column(col, col, width)
    basket.merge_range("A1:H1", "FX EXPOSURE BASKET MODEL", title)
    basket.merge_range("A2:H2", "A historical KES-per-foreign-currency quote basket. Edit capital and weights to explore a reference scenario.", note)
    basket.write("A4", "Starting reference value (KES)", label)
    basket.write_number("B4", 1000000, input_money)
    basket.write("D4", "Total allocation", label)
    basket.write_formula("E4", "=SUM(E7:E9)", calc_pct, 1)
    basket.write_row("A6", ["Currency Pair", "Latest Quote", "First Quote", "Cumulative Quote Change", "Weight", "Weighted Contribution", "Interpretation", "Source"], header)
    for i, pair in enumerate(("USD/KES", "GBP/KES", "EUR/KES"), start=6):
        er = i + 1
        basket.write(i, 0, pair, body)
        basket.write_formula(i, 1, f'=IFERROR(LOOKUP(2,1/((MarketObservations[Series Type]="FX")*(MarketObservations[Instrument]=A{er})),MarketObservations[Value]),0)', calc_num, 0)
        basket.write_formula(i, 2, f'=IFERROR(SUMIFS(MarketObservations[Value],MarketObservations[Series Type],"FX",MarketObservations[Instrument],A{er},MarketObservations[Observation Date],MINIFS(MarketObservations[Observation Date],MarketObservations[Series Type],"FX",MarketObservations[Instrument],A{er})),0)', calc_num, 0)
        basket.write_formula(i, 3, f"=IFERROR(B{er}/C{er}-1,0)", calc_pct, 0)
        basket.write_number(i, 4, (0.4, 0.3, 0.3)[i - 6], input_pct)
        basket.write_formula(i, 5, f"=D{er}*E{er}", calc_pct, 0)
        basket.write(i, 6, "Higher KES/unit quote means more KES per foreign-currency unit.", body)
        basket.write(i, 7, "Central Bank of Kenya", body)
    basket.write("A11", "Weighted basket change", total_money)
    basket.write_formula("F11", "=SUM(F7:F9)", total_pct, 0)
    basket.write("A12", "Indicative ending value (KES)", total_money)
    basket.write_formula("F12", "=B4*(1+F11)", total_money, 1000000)
    basket.merge_range("A14:H16", "Limitation: currency-pair histories can start on different dates. This uses each pair's first and latest stored quote, not an aligned daily investable portfolio return. It excludes conversion spreads, carry, financing, taxes, rebalancing and execution costs.", note)
    fx_chart = workbook.add_chart({"type": "bar"})
    fx_chart.add_series({"name": "Weight", "categories": ["FX Basket Model", 6, 0, 8, 0], "values": ["FX Basket Model", 6, 4, 8, 4], "fill": {"color": blue}, "border": {"none": True}, "data_labels": {"value": True, "num_format": "0%"}})
    fx_chart.set_title({"name": "FX basket allocation"})
    fx_chart.set_legend({"none": True})
    fx_chart.set_size({"width": 520, "height": 300})
    basket.insert_chart("A18", fx_chart)

    # Query recipe and refresh instructions. The customer configures the
    # connection once in Excel; the macro-free file itself stores no credentials.
    guide = workbook.add_worksheet("Power BI Guide")
    guide.hide_gridlines(2)
    guide.set_tab_color(teal)
    guide.set_column("A:A", 5)
    guide.set_column("B:B", 35)
    guide.set_column("C:C", 105)
    guide.merge_range("B1:C1", "LIVE MARKET CONNECTION & POWER BI GUIDE", title)
    guide.merge_range("B2:C2", "Public, read-only KFA market API. Official CBK observations retain source attribution.", note)
    guide.merge_range("B4:C4", "ONE-TIME EXCEL SETUP", section)
    steps = ([
        ("1. Open this downloaded workbook", "Choose Enable Editing if Excel opens in Protected View. If Windows blocks the downloaded macro, close Excel, right-click the .xlsm file → Properties → check Unblock → Apply, then reopen it. Enable macros only for this KFA workbook if Excel asks."),
        ("2. Set the public data permission once", "On first refresh, choose Anonymous for https://kenya-financial-analytics.vercel.app/api/powerbi if Power Query asks for credentials. The workbook stores no password or customer data."),
        ("3. Refresh with one click", "Return to Start Here and select REFRESH LIVE MARKET DATA. The button refreshes the Power Query table, waits for the query to finish and recalculates the dependent live charts and model formulas."),
        ("4. Navigate the workbook", "Start Here has links to the executive summary, FX analysis, Treasury analysis, history tables and portfolio tools. Use the worksheet tabs to return or move between reports."),
    ] if macro_enabled else [
        ("1. Create a query", "In Excel 2016 on Windows, select Data → New Query → From Other Sources → Blank Query. Do NOT choose the older From Web command at the far-left of the Data ribbon; it opens the legacy Web Query wizard and may show an Internet Explorer script error. This query must read the web API, not the saved snapshot table."),
        ("2. Open Advanced Editor", "In Power Query Editor, select Home → Advanced Editor and paste the M code below."),
        ("3. Prepare the destination", "Save a working copy first. On Power BI Data, click inside the offline MarketObservations table → Table Design → Convert to Range. Confirm, then clear the old snapshot range A4:M (including headers and data) to free the sheet for the query output. Keep the worksheet itself."),
        ("4. Load the live query", "In Power Query Editor choose Close & Load To… → Table → Existing worksheet and select Power BI Data!$A$4. The query output creates a new Excel table in the same position as the snapshot. This is the live internet-fed result."),
        ("5. Preserve formulas", "Click the new query output table → Table Design → Table Name and set it to MarketObservations. This exact name is used by the opening charts, FX basket, holdings currency conversions and Treasury-yield inputs."),
        ("6. Refresh on opening", "Select Data → Queries & Connections → right-click the query → Properties → Usage. Enable Refresh data when opening the file. You can also enable Refresh every N minutes if the customer needs periodic updates."),
        ("7. Check connection status", "The Start Here sheet checks KFA API and database availability when the workbook opens or Excel recalculates. If your internet returns while the file remains open, press Ctrl+Alt+F9 to check again. A successful check confirms service reachability; use Data → Refresh All to retrieve the market observations."),
    ])
    for row, (heading, detail) in enumerate(steps, start=5):
        guide.write(row - 1, 1, heading, label)
        guide.write(row - 1, 2, detail, body)
        guide.set_row(row - 1, 32)
    guide.merge_range("B12:C12", "POWER QUERY M CODE — COPY INTO ADVANCED EDITOR", section)
    m = [
        "let",
        '    BaseUrl = "https://kenya-financial-analytics.vercel.app",',
        '    Raw = Json.Document(Web.Contents(BaseUrl, [RelativePath="api/market", Timeout=#duration(0,0,1,0)])),',
        "    FxRows = List.Transform(Raw[fx], (r) => [",
        '        #"Observation Date" = Date.FromText(r[date]),',
        '        #"Series Type" = "FX",',
        "        Instrument = Text.From(r[instrument]),",
        '        #"Tenor (Days)" = null,',
        "        Value = Number.From(r[value]),",
        '        Unit = "KES per one unit of foreign currency",',
        '        #"Price per KES 100" = null,',
        '        #"Amount Offered (KES)" = null,',
        '        #"Amount Accepted (KES)" = null,',
        '        #"Issue Number" = null,',
        '        #"Published Source" = Text.From(r[source]),',
        '        #"Source URL" = try Text.From(r[source_url]) otherwise null,',
        '        #"Imported At" = try DateTimeZone.From(r[imported_at]) otherwise null',
        "    ]),",
        "    BillRows = List.Transform(Raw[bills], (r) => [",
        '        #"Observation Date" = Date.FromText(r[date]),',
        '        #"Series Type" = "Treasury bill",',
        '        Instrument = "TBILL-" & Text.From(r[tenor_days]) & "D",',
        '        #"Tenor (Days)" = Int64.From(r[tenor_days]),',
        "        Value = Number.From(r[rate]),",
        '        Unit = "Annual accepted yield (decimal)",',
        '        #"Price per KES 100" = try Number.From(r[price]) otherwise null,',
        '        #"Amount Offered (KES)" = try Number.From(r[amount_offered]) otherwise null,',
        '        #"Amount Accepted (KES)" = try Number.From(r[amount_accepted]) otherwise null,',
        '        #"Issue Number" = try Text.From(r[issue_number]) otherwise null,',
        '        #"Published Source" = Text.From(r[source]),',
        '        #"Source URL" = Text.From(r[source_url]),',
        '        #"Imported At" = try DateTimeZone.From(r[imported_at]) otherwise null',
        "    ]),",
        "    Combined = Table.FromRecords(List.Combine({FxRows, BillRows})),",
        '    Types = Table.TransformColumnTypes(Combined, {{"Observation Date", type date}, {"Series Type", type text}, {"Instrument", type text}, {"Tenor (Days)", Int64.Type}, {"Value", type number}, {"Unit", type text}, {"Price per KES 100", type number}, {"Amount Offered (KES)", type number}, {"Amount Accepted (KES)", type number}, {"Issue Number", type text}, {"Published Source", type text}, {"Source URL", type text}, {"Imported At", type datetimezone}})',
        "in",
        "    Types",
    ]
    if macro_enabled:
        m = POWER_QUERY_M.splitlines()
    for row, line in enumerate(m, start=13):
        guide.write(row - 1, 2, line, code)
        guide.set_row(row - 1, 18)
    code_end = 12 + len(m)
    guide.merge_range(code_end + 1, 1, code_end + 3, 2, "Power BI Desktop: Get Data → Web and connect to the same API URL, then normalize the FX and Treasury-bill arrays into a single fact table. For scheduled Power BI Service refresh, publish the model and configure the web source according to your tenant policy.", note)
    guide.write_url(code_end + 5, 1, "https://kenya-financial-analytics.vercel.app/api/powerbi" if macro_enabled else "https://kenya-financial-analytics.vercel.app/api/market", link, string="Open live market API")
    guide.write_url(code_end + 6, 1, "https://learn.microsoft.com/en-us/power-bi/create-reports/sample-datasets", link, string="Microsoft Power BI sample workbook library")
    guide.merge_range(code_end + 8, 1, code_end + 8, 2, "DOWNLOAD READY POWERPOINT PRESENTATION", section)
    guide.merge_range(
        code_end + 9, 1, code_end + 11, 2,
        "A customer-ready PowerPoint deck is generated directly from the latest stored CBK market observations. Open the Kenya Financial Analytics application, choose Financial Reports and select Download PowerPoint. The deck includes an executive snapshot, FX trends and performance, Treasury-bill yields, source notes and methodology.",
        note,
    )
    guide.write_url(
        code_end + 13, 1, "https://kenya-financial-analytics.vercel.app/api/presentation",
        link, string="Download the PowerPoint presentation (.pptx)"
    )

    # Public references used for the information architecture and data workflow.
    refs = workbook.add_worksheet("Design References")
    refs.hide_gridlines(2)
    refs.set_tab_color(muted)
    for col, width in enumerate([34, 72, 66, 70]):
        refs.set_column(col, col, width)
    refs.merge_range("A1:D1", "DESIGN REFERENCES & BENCHMARKS", title)
    refs.merge_range("A2:D2", "Microsoft's public examples informed the reporting layout, clean data layer, charting and refresh workflow. These are design references; CBK remains the source of Kenyan market observations.", note)
    refs.write_row(3, 0, ["Reference", "What it demonstrates", "How it informed KFA", "URL"], header)
    refs_data = [
        ["Microsoft Financial Sample Excel Workbook for Power BI", "Downloadable financial dataset organized by market segment and country/region.", "Clean source data structure with explicit fields; KFA adds a typed MarketObservations fact table for FX and Treasury bills.", "https://learn.microsoft.com/en-us/power-bi/create-reports/sample-financial-download"],
        ["Microsoft Power BI sample datasets", "Catalogue of PBIX, PBIT, Excel and SQL samples, including financial workbook examples.", "Separates reusable data from finished reports; KFA separates market facts from its executive and portfolio dashboards.", "https://learn.microsoft.com/en-us/power-bi/create-reports/sample-datasets"],
        ["Microsoft: Create a report from an Excel workbook in Power BI", "Data preparation and transformation before report visuals and slicers.", "Dedicated normalized data table, then summary and portfolio visuals on separate sheets.", "https://learn.microsoft.com/en-us/power-bi/create-reports/desktop-excel-stunning-report"],
        ["Microsoft Excel: Refresh an external data connection", "Refresh All, refresh-on-open and refresh-interval connection properties.", "Opening notice and one-time refresh workflow are documented for customers.", "https://support.microsoft.com/en-us/excel/refresh-an-external-data-connection-in-excel"],
        ["Microsoft Excel dashboard guidance", "Tables, Power Query, charts, PivotTables, slicers and timelines.", "The workbook has a data layer, calculated model layer and separate visual layer.", "https://excel.cloud.microsoft/create/en/dashboards/"],
        ["Microsoft PowerPoint: link Excel content", "Paste linked Excel content into a PowerPoint slide so the source workbook can update the slide object.", "The workbook is designed with native charts that can be linked into a customer presentation.", "https://support.microsoft.com/en-us/powerpoint/import-content-from-other-applications-into-powerpoint"],
        ["Microsoft PowerPoint: export a presentation as video", "Create an MP4 with slide timings, narration, animations and transitions.", "A separate PowerPoint story can turn selected workbook visuals into a narrated customer-facing video.", "https://support.microsoft.com/en-us/powerpoint/training/save-a-presentation-as-a-video-in-powerpoint"],
    ]
    for row, item in enumerate(refs_data, start=4):
        refs.write(row, 0, item[0], body)
        refs.write(row, 1, item[1], body)
        refs.write(row, 2, item[2], body)
        refs.write_url(row, 3, item[3], link, string=item[3])
        refs.set_row(row, 62)
    refs.autofilter(3, 0, 3 + len(refs_data), 3)
    refs.freeze_panes(4, 0)

    return start


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] != "/api/report":
            self.send_error(404)
            return
        try:
            fx, bills, refresh = load_report_data()
            payload = build_live_workbook(fx, bills, refresh)
            filename = "Kenya_Financial_Analytics_Market_Report.xlsm"
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.ms-excel.sheet.macroEnabled.12")
            self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
        except Exception:
            payload = json.dumps({
                "ok": False,
                "error": "The formatted market report could not be generated. The market database may be unavailable.",
            }).encode("utf-8")
            self.send_response(503)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)
