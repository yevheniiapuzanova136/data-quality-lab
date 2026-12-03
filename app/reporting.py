"""Export of findings as CSV and of a formatted scan report as PDF (ReportLab)."""

from __future__ import annotations

import csv
import io
from xml.sax.saxutils import escape
from pathlib import Path
from typing import Any

from reportlab.graphics.shapes import Drawing, Line, PolyLine, Circle, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

CSV_COLUMNS = [
    "severity",
    "rule",
    "dataset",
    "file_name",
    "row_number",
    "column",
    "value",
    "message",
    "affected_rows",
]
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_FONT, _FONT_BOLD = "Helvetica", "Helvetica-Bold"
_DEJAVU = Path("/usr/share/fonts/truetype/dejavu")
for candidate in (_DEJAVU, Path(__file__).resolve().parent / "fonts"):
    regular, bold = candidate / "DejaVuSans.ttf", candidate / "DejaVuSans-Bold.ttf"
    if regular.exists() and bold.exists():
        pdfmetrics.registerFont(TTFont("DQLSans", str(regular)))
        pdfmetrics.registerFont(TTFont("DQLSans-Bold", str(bold)))
        _FONT, _FONT_BOLD = "DQLSans", "DQLSans-Bold"
        break


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def neutralise(value: Any) -> Any:
    """Prevent spreadsheet formula execution when the CSV is opened (CSV injection)."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES) and not _is_number(value):
        return "'" + value
    return value


def findings_csv(findings: list[dict[str, Any]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\r\n"
    )
    writer.writeheader()
    for item in findings:
        writer.writerow({k: neutralise(item.get(k)) for k in CSV_COLUMNS})
    return buffer.getvalue().encode("utf-8-sig")


def _volume_chart(
    points: list[dict[str, Any]], width: float = 170 * mm, height: float = 55 * mm
) -> Drawing:
    drawing = Drawing(width, height)
    left, bottom, right, top = 32, 18, 8, 10
    plot_w, plot_h = width - left - right, height - bottom - top
    values = [p["count"] for p in points] + [
        p["baseline"] for p in points if p["baseline"] is not None
    ]
    vmax = max(values) if values else 1
    vmax = vmax * 1.1 if vmax > 0 else 1
    n = len(points)

    def xy(i: int, v: float) -> tuple[float, float]:
        x = left + (plot_w * i / (n - 1) if n > 1 else plot_w / 2)
        return x, bottom + plot_h * v / vmax

    drawing.add(Line(left, bottom, left + plot_w, bottom, strokeColor=colors.grey))
    drawing.add(Line(left, bottom, left, bottom + plot_h, strokeColor=colors.grey))
    for frac in (0, 0.5, 1):
        y = bottom + plot_h * frac
        drawing.add(
            String(
                left - 4, y - 3, f"{vmax * frac:.0f}", fontName=_FONT, fontSize=6, textAnchor="end"
            )
        )
    counts = [c for i, p in enumerate(points) for c in xy(i, p["count"])]
    if n > 1:
        drawing.add(PolyLine(counts, strokeColor=colors.HexColor("#1f5fa8"), strokeWidth=1.2))
    elif n == 1:
        # A single day cannot form a line; draw it as a marker so the chart is not empty.
        x, y = xy(0, points[0]["count"])
        drawing.add(Circle(x, y, 2.4, fillColor=colors.HexColor("#1f5fa8"), strokeColor=None))
    base = [
        c for i, p in enumerate(points) if p["baseline"] is not None for c in xy(i, p["baseline"])
    ]
    if len(base) >= 4:
        drawing.add(
            PolyLine(
                base,
                strokeColor=colors.HexColor("#8a8a8a"),
                strokeWidth=0.8,
                strokeDashArray=[3, 2],
            )
        )
    for i, p in enumerate(points):
        if p["flagged"]:
            x, y = xy(i, p["count"])
            drawing.add(Circle(x, y, 2.4, fillColor=colors.HexColor("#c0392b"), strokeColor=None))
    step = max(1, n // 6)
    for i in range(0, n, step):
        x, _ = xy(i, 0)
        drawing.add(
            String(
                x,
                bottom - 10,
                points[i]["day"][5:],
                fontName=_FONT,
                fontSize=6,
                textAnchor="middle",
            )
        )
    return drawing


def scan_report_pdf(
    scan: dict[str, Any], findings: list[dict[str, Any]], detail_limit: int = 300
) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Data Quality Lab scan {scan['id']}",
        author="Data Quality Lab",
    )
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle(
        "h1", parent=styles["Heading1"], fontName=_FONT_BOLD, fontSize=16, spaceAfter=4
    )
    h2 = ParagraphStyle(
        "h2",
        parent=styles["Heading2"],
        fontName=_FONT_BOLD,
        fontSize=11.5,
        spaceBefore=8,
        spaceAfter=4,
    )
    body = ParagraphStyle(
        "body",
        parent=styles["BodyText"],
        fontName=_FONT,
        fontSize=8.5,
        leading=11,
        alignment=TA_LEFT,
    )
    cell = ParagraphStyle("cell", parent=body, fontSize=7.2, leading=8.8)

    def table(rows: list[list[Any]], widths: list[float], header: bool = True) -> Table:
        data = [[Paragraph(escape(str("" if v is None else v)), cell) for v in r] for r in rows]
        t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
        style = [
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#b8b8b8")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9eef5")))
        t.setStyle(TableStyle(style))
        return t

    def pct(v: Any) -> str:
        return "not applicable" if v is None else f"{v:.2f} %"

    story: list[Any] = [
        Paragraph("Data Quality Lab scan report", h1),
        Paragraph(
            f"Scan {scan['id']} created {scan['created_at'].replace('T', ' ').replace('Z', ' UTC')}; processing time {scan['duration_ms']} ms.",
            body,
        ),
    ]
    story.append(Paragraph("Summary", h2))
    story.append(
        table(
            [
                [
                    "Quality score",
                    "Rows analysed",
                    "Rows with critical findings",
                    "Critical",
                    "Warnings",
                    "Anomaly flags",
                ],
                [
                    pct(scan["quality_score"]),
                    scan["rows_analysed"],
                    scan["rows_failing"],
                    scan["critical_count"],
                    scan["warning_count"],
                    scan["anomaly_count"],
                ],
            ],
            [29 * mm] * 6,
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        table(
            [
                ["Completeness", "Uniqueness", "Validity", "Consistency"],
                [
                    pct(scan["completeness"]),
                    pct(scan["uniqueness"]),
                    pct(scan["validity"]),
                    pct(scan["consistency"]),
                ],
            ],
            [43.5 * mm] * 4,
        )
    )

    story.append(Paragraph("Files", h2))
    rows = [
        ["File", "Dataset type", "Inferred by", "Rows", "Columns", "Rows with critical findings"]
    ]
    rows += [
        [
            f["file_name"],
            f["dataset_type"],
            f["inference_method"],
            f["row_count"],
            f["column_count"],
            f["rows_failing"],
        ]
        for f in scan["files"]
    ]
    story.append(table(rows, [52 * mm, 24 * mm, 22 * mm, 18 * mm, 18 * mm, 40 * mm]))

    if scan["rule_totals"]:
        story.append(Paragraph("Findings by rule", h2))
        rows = [["File", "Severity", "Rule", "Total"]]
        rows += [
            [t["file_name"], t["severity"], t["rule"], t["total"]] for t in scan["rule_totals"]
        ]
        story.append(table(rows, [70 * mm, 30 * mm, 50 * mm, 24 * mm]))

    for f in scan["files"]:
        if f["daily_volume"]:
            story.append(
                KeepTogether(
                    [
                        Paragraph(f"Daily record volume: {escape(f['file_name'])}", h2),
                        Paragraph(
                            "Solid line: records per UTC day; dashed line: median of the preceding seven days; "
                            "red points: days flagged for review.",
                            body,
                        ),
                        _volume_chart(f["daily_volume"]),
                    ]
                )
            )

    story.append(Paragraph("Findings", h2))
    shown = findings[:detail_limit]
    if len(findings) > detail_limit:
        story.append(
            Paragraph(
                f"The first {detail_limit} of {len(findings)} stored findings are listed. "
                "The CSV export contains the complete list.",
                body,
            )
        )
    rows = [["Severity", "File", "Row", "Column", "Rule", "Explanation"]]
    rows += [
        [
            f["severity"],
            f["file_name"],
            f["row_number"] or "",
            f["column"] or "",
            f["rule"],
            f["message"],
        ]
        for f in shown
    ]
    if len(rows) == 1:
        rows.append(["", "", "", "", "", "No findings were produced by this scan."])
    story.append(table(rows, [16 * mm, 27 * mm, 11 * mm, 18 * mm, 34 * mm, 68 * mm]))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont(_FONT, 7)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
