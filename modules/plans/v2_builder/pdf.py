"""Ukrainian PDF exports for V2 plans and grouped material requirements.

All tables wrap long names using ReportLab Paragraphs. The PDF is generated
in memory with a Unicode font and never writes files on Render disks.
"""
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from flask import current_app, send_file
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from modules.plans.v2_builder.reporting import stage_label, plan_stage, material_labels, format2, format_pack

FONT = "AgroERP-V2-DejaVu"
INK = colors.HexColor("#23364b")
GREEN = colors.HexColor("#e6f3e9")
GREY = colors.HexColor("#f6f7f8")


def _font():
    try:
        pdfmetrics.getFont(FONT)
    except KeyError:
        filename = Path(current_app.root_path) / "static" / "fonts" / "DejaVuSans.ttf"
        pdfmetrics.registerFont(TTFont(FONT, str(filename)))


def _styles():
    _font()
    return {
        "title": ParagraphStyle("v2pdfTitle", fontName=FONT, fontSize=15,
                                 leading=22, textColor=INK, spaceAfter=11),
        "body": ParagraphStyle("v2pdfBody", fontName=FONT, fontSize=8.5,
                                leading=12, textColor=INK),
        "small": ParagraphStyle("v2pdfSmall", fontName=FONT, fontSize=7.3,
                                 leading=10, textColor=INK),
        "header": ParagraphStyle("v2pdfHeader", fontName=FONT, fontSize=8,
                                  leading=11, textColor=INK),
    }


def _p(value, style):
    return Paragraph(escape(str(value if value is not None else "—")), style)


def _table(rows, widths, *, header=True):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0,
              hAlign="LEFT")
    styles = [
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d2dce4")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]
    if header:
        styles.extend([
            ("BACKGROUND", (0, 0), (-1, 0), GREEN),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, GREY]),
        ])
    t.setStyle(TableStyle(styles))
    return t


def _response(elements, filename):
    data = BytesIO()
    doc = SimpleDocTemplate(
        data, pagesize=landscape(A4), leftMargin=28, rightMargin=28,
        topMargin=30, bottomMargin=30, title="AgroERP — технологічне планування",
    )
    doc.build(elements)
    data.seek(0)
    return send_file(
        data, mimetype="application/pdf", as_attachment=True,
        download_name=filename, max_age=0,
    )


def plan_pdf(plan, label):
    styles = _styles()
    elements = [
        _p(f"Технологічний план — {label['field']}", styles["title"]),
        _p(
            f"Сезон: {plan.season.year}    Статус: {stage_label(plan_stage(plan))}",
            styles["body"],
        ),
        _p(
            f"Підприємство: {label['company']}    Культура: {label['culture']}"
            f"    Площа: {format2(label['area'])} га",
            styles["body"],
        ),
        Spacer(1, 18),
    ]
    if not plan.operations:
        elements.append(_p("Операції відсутні.", styles["body"]))
    for op in plan.operations:
        rows = [[
            _p("ТМЦ", styles["header"]), _p("Виробник", styles["header"]), _p("Категорія", styles["header"]),
            _p("Норма / га", styles["header"]), _p("Площа, га", styles["header"]),
            _p("Од.", styles["header"]),
            _p("Потреба", styles["header"]),
        ]]
        for line in op.materials:
            rows.append([
                _p(line.material_name_snapshot, styles["small"]),
                _p(material_labels(line)["manufacturer_name"], styles["small"]),
                _p(material_labels(line)["category_name"], styles["small"]),
                _p(format2(line.rate), styles["small"]),
                _p(format2(line.application_area), styles["small"]),
                _p(line.unit_name_snapshot, styles["small"]),
                _p(format2(line.quantity), styles["small"]),
            ])
        if len(rows) == 1:
            rows.append([_p("Без ТМЦ", styles["small"]),
                         _p("—", styles["small"]), _p("—", styles["small"]),
                         _p("—", styles["small"]), _p("—", styles["small"]),
                         _p("—", styles["small"]), _p("—", styles["small"])])
        # Do not KeepTogether a complete operation: a large material table
        # must split across pages rather than trigger a LayoutError.
        elements.append(KeepTogether([
            _p(f"{op.position}. {op.treatment_type.name}", styles["body"]),
            Spacer(1, 5),
        ]))
        elements.append(_table(rows, [190, 105, 125, 80, 85, 60, 75]))
        elements.append(Spacer(1, 13))
    return _response(elements, f"AgroERP_plan_{plan.id}_{plan.season.year}.pdf")


def summary_pdf(*, season, stage, rows, company=None, culture=None,
                manufacturer=None, expanded=None):
    """Export the visible summary hierarchy, in the same order as the HTML.

    expanded contains one-based row positions from the filtered table.
    Missing expanded (direct PDF URL) means all positions stay collapsed.
    """
    styles = _styles()
    navy = colors.HexColor("#193b69")
    pale_blue = colors.HexColor("#ecf2f8")
    gold = colors.HexColor("#d8ae4d")
    soft_blue = colors.HexColor("#f8fafc")
    grid = colors.HexColor("#dce5ef")
    from reportlab.lib.styles import ParagraphStyle
    name_style = ParagraphStyle(
        "v2SummaryName", parent=styles["small"], textColor=navy,
        fontName=FONT, leading=11,
    )
    elements = [
        _p(f"Зведена потреба в ТМЦ — сезон {season.year}", styles["title"]),
        _p(f"Стан планів: {stage_label(stage)}", styles["body"]),
        _p(
            f"Підприємство: {company or 'Усі'}    Культура: {culture or 'Усі'}",
            styles["body"],
        ),
        _p(f"Виробник: {manufacturer or 'Усі'}", styles["body"]),
        Spacer(1, 14),
    ]
    headers = ("Найменування ТМЦ", "Виробник", "Категорія",
               "Од. виміру", "Розрахункова потреба",
               "Тара / фасування", "До закупівлі")
    table_rows = [[_p(text, styles["header"]) for text in headers]]
    details = set(expanded or ())
    expanded_ranges = []
    for index, row in enumerate(rows, start=1):
        is_expanded = index in details
        table_rows.append([
            _p(("▾ " if is_expanded else "▸ ") + row["name"], name_style),
            _p(row["manufacturer_name"], styles["small"]),
            _p(row["category_name"], styles["small"]),
            _p(row["unit_name"], styles["small"]),
            _p(format2(row["quantity"]), styles["small"]),
            _p(format_pack(row["pack_size"]) if row["pack_size"] is not None
               else "Не визначено", styles["small"]),
            _p(format_pack(row["purchase_quantity"]), name_style),
        ])
        if not is_expanded:
            continue
        header_index = len(table_rows)
        table_rows.append([
            _p("Потреба за підприємствами — " + row["name"], name_style),
            "", "", "", "", "", "",
        ])
        subhead_index = len(table_rows)
        table_rows.append([
            _p("Підприємство", styles["header"]), "", "",
            _p("Розрахункова потреба (" + row["unit_name"] + ")", styles["header"]),
            "", _p("До закупівлі (" + row["unit_name"] + ")", styles["header"]),
            "",
        ])
        for company_row in row.get("companies", []):
            table_rows.append([
                _p(company_row["company_name"], styles["small"]), "", "",
                _p(format2(company_row["quantity"]), styles["small"]), "",
                _p(format_pack(company_row["purchase_quantity"]), name_style), "",
            ])
        expanded_ranges.append((header_index, subhead_index, len(table_rows) - 1))

    if len(table_rows) == 1:
        table_rows.append([
            _p("За обраними параметрами потреби немає.", styles["small"]),
            "", "", "", "", "", "",
        ])
    pdf_table = _table(table_rows, [170, 105, 133, 70, 110, 95, 89])
    styling = [
        ("BACKGROUND", (0, 0), (-1, 0), pale_blue),
        ("LINEBELOW", (0, 0), (-1, 0), 1.4, gold),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    for start, subhead, end in expanded_ranges:
        styling.extend([
            ("SPAN", (0, start), (-1, start)),
            ("BACKGROUND", (0, start), (-1, end), soft_blue),
            ("SPAN", (0, subhead), (2, subhead)),
            ("SPAN", (3, subhead), (4, subhead)),
            ("SPAN", (5, subhead), (6, subhead)),
            ("BACKGROUND", (0, subhead), (-1, subhead), pale_blue),
        ])
        for row_index in range(subhead + 1, end + 1):
            styling.extend([
                ("SPAN", (0, row_index), (2, row_index)),
                ("SPAN", (3, row_index), (4, row_index)),
                ("SPAN", (5, row_index), (6, row_index)),
            ])
    if not rows:
        styling.append(("SPAN", (0, 1), (-1, 1)))
    pdf_table.setStyle(TableStyle(styling))
    elements.append(pdf_table)
    return _response(elements, f"AgroERP_needs_{season.year}_{stage}.pdf")
