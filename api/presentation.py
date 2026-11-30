import io
import json
import math
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from api.report import as_date, load_report_data, sample_std


NAVY = RGBColor(16, 42, 67)
TEAL = RGBColor(8, 127, 140)
BLUE = RGBColor(53, 107, 179)
GOLD = RGBColor(213, 164, 59)
INK = RGBColor(36, 59, 83)
MUTED = RGBColor(98, 125, 152)
PALE = RGBColor(243, 246, 249)
WHITE = RGBColor(255, 255, 255)


def _text(slide, value, x, y, w, h, size=12, color=INK, bold=False,
          align=PP_ALIGN.LEFT, font="Aptos", valign=MSO_ANCHOR.MIDDLE):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.vertical_anchor = valign
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    run = paragraph.add_run()
    run.text = str(value)
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    return shape


def _rect(slide, x, y, w, h, fill, line=None, radius=False):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    shape.line.color.rgb = line or fill
    return shape


def _base_slide(prs, title, subtitle, page):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = WHITE
    _rect(slide, 0, 0, 13.333, 0.16, TEAL)
    _text(slide, title, 0.62, 0.38, 12.0, 0.5, 23, NAVY, True)
    _text(slide, subtitle, 0.64, 0.92, 12.0, 0.35, 9, MUTED)
    _rect(slide, 0.62, 7.08, 12.1, 0.012, PALE)
    _text(slide, "KENYA FINANCIAL ANALYTICS  ·  CENTRAL BANK OF KENYA SOURCE DATA", 0.64, 7.13, 10.5, 0.18, 7, MUTED)
    _text(slide, str(page), 12.05, 7.12, 0.55, 0.2, 8, MUTED, align=PP_ALIGN.RIGHT)
    return slide


def _card(slide, x, y, w, label, value, foot=""):
    _rect(slide, x, y, w, 1.02, PALE, PALE, True)
    _text(slide, label.upper(), x + 0.15, y + 0.10, w - 0.3, 0.2, 8, MUTED, True)
    _text(slide, value, x + 0.15, y + 0.34, w - 0.3, 0.36, 18, NAVY, True)
    if foot:
        _text(slide, foot, x + 0.15, y + 0.75, w - 0.3, 0.18, 7, MUTED)


def _table(slide, headers, rows, x, y, w, h, widths=None, font_size=9):
    table_shape = slide.shapes.add_table(len(rows) + 1, len(headers), Inches(x), Inches(y), Inches(w), Inches(h))
    table = table_shape.table
    if widths:
        for index, width in enumerate(widths):
            table.columns[index].width = Inches(width)
    for row_index in range(len(rows) + 1):
        for col_index in range(len(headers)):
            cell = table.cell(row_index, col_index)
            cell.fill.solid()
            cell.fill.fore_color.rgb = NAVY if row_index == 0 else (PALE if row_index % 2 == 0 else WHITE)
            cell.margin_left = Inches(0.08)
            cell.margin_right = Inches(0.06)
            cell.margin_top = Inches(0.035)
            cell.margin_bottom = Inches(0.035)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text = str(headers[col_index] if row_index == 0 else rows[row_index - 1][col_index])
            for paragraph in cell.text_frame.paragraphs:
                paragraph.alignment = PP_ALIGN.LEFT
                for run in paragraph.runs:
                    run.font.name = "Aptos"
                    run.font.size = Pt(font_size)
                    run.font.bold = row_index == 0
                    run.font.color.rgb = WHITE if row_index == 0 else INK
    return table_shape


def _metrics(fx):
    result = []
    for pair in ("USD/KES", "GBP/KES", "EUR/KES"):
        rows = sorted((row for row in fx if row["instrument"] == pair),
                      key=lambda row: as_date(row["observation_date"]))
        values = [float(row["rate"]) for row in rows]
        returns = [values[i] / values[i - 1] - 1 for i in range(1, len(values)) if values[i - 1]]
        peak = None
        drawdown = 0.0
        for value in values:
            peak = value if peak is None else max(peak, value)
            if peak:
                drawdown = min(drawdown, value / peak - 1)
        result.append({
            "pair": pair, "rows": rows,
            "latest": values[-1] if values else None,
            "latest_date": as_date(rows[-1]["observation_date"]) if rows else None,
            "first_date": as_date(rows[0]["observation_date"]) if rows else None,
            "change": values[-1] / values[0] - 1 if len(values) > 1 and values[0] else None,
            "volatility": sample_std(returns) * math.sqrt(252) if len(returns) > 1 else None,
            "drawdown": drawdown if values else None,
        })
    return result


def build_presentation(fx, bills, refresh=None):
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    prs.core_properties.title = "Kenya Financial Analytics — Market Briefing"
    prs.core_properties.subject = "CBK foreign exchange and Treasury bill market observations"
    prs.core_properties.author = "Kenya Financial Analytics"
    prs.core_properties.keywords = "Kenya, CBK, FX, Treasury bills, market briefing"

    metrics = _metrics(fx)
    latest_fx_date = max((item["latest_date"] for item in metrics if item["latest_date"]), default=None)
    latest_bill_date = max((as_date(row["auction_date"]) for row in bills), default=None)
    latest_bills = sorted(
        [row for row in bills if latest_bill_date and as_date(row["auction_date"]) == latest_bill_date],
        key=lambda row: int(row["tenor_days"]),
    )
    generated = datetime.now(timezone.utc).strftime("%d %B %Y, %H:%M UTC")

    # 1. Cover
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = NAVY
    _rect(slide, 0, 0, 0.22, 7.5, TEAL)
    _text(slide, "KENYA FINANCIAL ANALYTICS", 0.9, 1.25, 10.8, 0.45, 13, RGBColor(111, 209, 207), True)
    _text(slide, "Kenyan Markets\nMarket Briefing", 0.9, 2.0, 11.4, 1.8, 34, WHITE, True, valign=MSO_ANCHOR.TOP)
    _text(slide, "Foreign exchange · Treasury bills · Market observations", 0.94, 4.15, 10.8, 0.45, 15, RGBColor(220, 231, 240))
    _rect(slide, 0.94, 5.28, 2.2, 0.055, GOLD)
    _text(slide, "Prepared " + generated, 0.94, 5.55, 8.5, 0.3, 10, RGBColor(192, 207, 220))
    _text(slide, "Source: Central Bank of Kenya observations stored by Kenya Financial Analytics", 0.94, 6.75, 11.4, 0.25, 8, RGBColor(192, 207, 220))

    # 2. Executive snapshot
    slide = _base_slide(prs, "Executive market snapshot", "Latest stored observations available at the time this presentation was generated", 2)
    card_w = 2.85
    gap = 0.18
    for i, item in enumerate(metrics):
        value = f"{item['latest']:,.4f}" if item["latest"] is not None else "—"
        foot = item["latest_date"].strftime("%d %b %Y") if item["latest_date"] else "No observation"
        _card(slide, 0.64 + i * (card_w + gap), 1.48, card_w, item["pair"] + " · KES per unit", value, foot)
    _card(slide, 9.72, 1.48, 2.96, "Latest FX observation", latest_fx_date.strftime("%d %b %Y") if latest_fx_date else "—", "Across tracked currency pairs")
    _card(slide, 0.64, 2.78, 3.0, "Latest Treasury-bill auction", latest_bill_date.strftime("%d %b %Y") if latest_bill_date else "—", "CBK auction date")
    _card(slide, 3.88, 2.78, 2.8, "FX records", f"{len(fx):,}", "Stored observations")
    _card(slide, 6.92, 2.78, 2.8, "Treasury-bill records", f"{len(bills):,}", "Stored auction / tenor observations")
    _card(slide, 9.96, 2.78, 2.72, "Feed status", (refresh or {}).get("status", "Not recorded").title(), "Latest recorded import attempt")
    if latest_bills:
        rows = [[f"{int(row['tenor_days'])} days", f"{float(row['accepted_rate']):.3%}",
                 f"{float(row['price']):.4f}" if row.get("price") is not None else "Yield-implied",
                 row.get("issue_number") or "—"] for row in latest_bills]
        _text(slide, "Latest matched Treasury-bill auction", 0.68, 4.2, 7.0, 0.28, 13, NAVY, True)
        _table(slide, ["Tenor", "Accepted yield", "Price per KES 100", "Issue"], rows, 0.66, 4.55, 8.6, 1.45, [1.6, 2.0, 2.4, 2.6], 9)
    else:
        _text(slide, "No Treasury-bill auction observations are currently available.", 0.7, 4.5, 7.0, 0.4, 11, MUTED)

    # 3. FX indexed performance chart
    slide = _base_slide(prs, "Foreign-exchange trend", "Each currency series is indexed to 100 at its own first available observation", 3)
    pairs = ("USD/KES", "GBP/KES", "EUR/KES")
    date_values = sorted({as_date(row["observation_date"]) for row in fx})
    if date_values:
        chart_data = CategoryChartData()
        chart_data.categories = [day.strftime("%d %b %y") for day in date_values]
        for pair in pairs:
            item = next(value for value in metrics if value["pair"] == pair)
            base = float(item["rows"][0]["rate"]) if item["rows"] else None
            lookup = {as_date(row["observation_date"]): float(row["rate"]) for row in item["rows"]}
            chart_data.add_series(pair, [lookup[day] / base * 100 if base and day in lookup else None for day in date_values])
        chart = slide.shapes.add_chart(XL_CHART_TYPE.LINE, Inches(0.75), Inches(1.55), Inches(11.8), Inches(4.85), chart_data).chart
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.chart_style = 13
        chart.value_axis.has_major_gridlines = True
        chart.value_axis.tick_labels.font.size = Pt(9)
        chart.category_axis.tick_labels.font.size = Pt(8)
        for index, color in enumerate((TEAL, BLUE, GOLD)):
            chart.series[index].format.line.color.rgb = color
            chart.series[index].format.line.width = Pt(2.25)
    else:
        _text(slide, "No FX history is available for plotting.", 0.9, 2.3, 10, 0.5, 16, MUTED)

    # 4. FX performance table
    slide = _base_slide(prs, "Foreign-exchange performance", "Observed historical statistics; volatility is annualised from daily quote changes", 4)
    fx_rows = [[
        item["pair"],
        item["first_date"].strftime("%d %b %Y") if item["first_date"] else "—",
        item["latest_date"].strftime("%d %b %Y") if item["latest_date"] else "—",
        f"{item['latest']:,.4f}" if item["latest"] is not None else "—",
        f"{item['change']:.2%}" if item["change"] is not None else "—",
        f"{item['volatility']:.2%}" if item["volatility"] is not None else "—",
        f"{item['drawdown']:.2%}" if item["drawdown"] is not None else "—",
        f"{len(item['rows']):,}",
    ] for item in metrics]
    _table(slide, ["Pair", "First date", "Latest date", "Latest rate", "Cumulative change", "Annualised volatility", "Max drawdown", "Rows"],
           fx_rows, 0.65, 1.72, 12.0, 1.7, [1.25, 1.45, 1.45, 1.3, 1.6, 1.85, 1.5, 1.0], 8)
    _text(slide, "Interpretation", 0.7, 3.85, 2.0, 0.25, 13, NAVY, True)
    _text(slide, "A rising KES-per-unit quote indicates that more Kenyan shillings are required to buy one unit of the foreign currency. It therefore represents a weaker KES against that currency. Cumulative change compares the first and latest stored observations; it is not a forecast.", 0.7, 4.2, 11.8, 1.0, 12, INK, valign=MSO_ANCHOR.TOP)
    _text(slide, "Daily changes are calculated within each currency series. The standard deviation is annualised using √252. Drawdown is measured on the quoted exchange-rate level.", 0.7, 5.45, 11.8, 0.7, 10, MUTED, valign=MSO_ANCHOR.TOP)

    # 5. Treasury-bill yield curve
    slide = _base_slide(prs, "Treasury-bill auction yields", "Only tenors published for the same latest auction date are compared", 5)
    if latest_bills:
        chart_data = CategoryChartData()
        chart_data.categories = [f"{int(row['tenor_days'])} days" for row in latest_bills]
        chart_data.add_series("Accepted yield", [float(row["accepted_rate"]) * 100 for row in latest_bills])
        chart = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.8), Inches(1.5), Inches(7.0), Inches(4.55), chart_data).chart
        chart.has_legend = False
        chart.chart_style = 10
        chart.value_axis.has_major_gridlines = True
        chart.value_axis.tick_labels.font.size = Pt(9)
        chart.category_axis.tick_labels.font.size = Pt(10)
        chart.value_axis.tick_labels.number_format = '0.00"%"'
        for point in chart.series[0].points:
            point.format.fill.solid()
            point.format.fill.fore_color.rgb = TEAL
        table_rows = [[
            f"{int(row['tenor_days'])} days", f"{float(row['accepted_rate']):.3%}",
            row.get("issue_number") or "—",
            f"{float(row['amount_offered']):,.0f}" if row.get("amount_offered") is not None else "—",
            f"{float(row['amount_accepted']):,.0f}" if row.get("amount_accepted") is not None else "—",
        ] for row in latest_bills]
        _text(slide, "Auction details · " + latest_bill_date.strftime("%d %B %Y"), 8.1, 1.62, 4.3, 0.35, 12, NAVY, True)
        _table(slide, ["Tenor", "Yield", "Issue", "Offered (KES)", "Accepted (KES)"], table_rows,
               8.05, 2.05, 4.55, 2.35, [0.85, 0.75, 0.9, 1.05, 1.0], 7)
        _text(slide, "Auction yields are accepted rates recorded by the CBK. A missing tenor is not filled using another auction date.", 8.1, 4.8, 4.3, 0.9, 10, MUTED, valign=MSO_ANCHOR.TOP)
    else:
        _text(slide, "No Treasury-bill auction observations are currently available.", 0.9, 2.3, 10, 0.5, 16, MUTED)

    # 6. Sources and methodology
    slide = _base_slide(prs, "Sources, methodology and important notes", "Read these notes before using the figures in an investment or customer decision", 6)
    notes = [
        ("Source", "Market observations are attributed to the Central Bank of Kenya. The presentation is generated from the records currently stored by Kenya Financial Analytics."),
        ("Snapshot timing", "Figures reflect the latest records stored at generation time. A successful API connection does not mean a new CBK publication has occurred."),
        ("FX statistics", "Exchange-rate changes are computed within each pair's own time series. A higher KES-per-unit quote means the KES has weakened against that foreign currency."),
        ("Treasury-bill yields", "Accepted auction yields and prices are shown only where reported. Yield-implied prices are clearly identified when a published price is not available."),
        ("No forecasts", "Historical performance, realised volatility, drawdown and auction yields do not predict future prices, yields or investment returns."),
        ("Supporting workbook", "Use the detailed Excel workbook for source-linked history, editable assumptions, bond calculations, portfolio scenarios, risk models and supporting analysis."),
    ]
    y = 1.5
    for heading, body in notes:
        _text(slide, heading, 0.75, y, 2.0, 0.26, 11, TEAL, True, valign=MSO_ANCHOR.TOP)
        _text(slide, body, 2.75, y, 9.65, 0.62, 10, INK, valign=MSO_ANCHOR.TOP)
        y += 0.82

    output = io.BytesIO()
    prs.save(output)
    return output.getvalue()


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] != "/api/presentation":
            self.send_error(404)
            return
        try:
            fx, bills, refresh = load_report_data()
            payload = build_presentation(fx, bills, refresh)
            filename = "Kenya_Financial_Analytics_Market_Presentation.pptx"
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.presentationml.presentation")
            self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
        except Exception:
            payload = json.dumps({
                "ok": False,
                "error": "The PowerPoint presentation could not be generated. The market database or presentation service may be unavailable.",
            }).encode("utf-8")
            self.send_response(503)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)
