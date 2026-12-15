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


def summary_pdf(*, season, stage, rows, company=None, culture=None, manufacturer=None):
    styles = _styles()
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
    table_rows = [[_p(text, styles["header"]) for text in
                   ("ТМЦ", "Виробник", "Категорія", "Од. виміру", "Розрахункова потреба", "Тара", "До закупівлі")]]
    for row in rows:
        table_rows.append([
            _p(row["name"], styles["small"]),
            _p(row["manufacturer_name"], styles["small"]), _p(row["category_name"], styles["small"]),
            _p(row["unit_name"], styles["small"]),
            _p(format2(row["quantity"]), styles["small"]),
            _p(format_pack(row["pack_size"]) if row["pack_size"] is not None else "Не визначено", styles["small"]),
            _p(format_pack(row["purchase_quantity"]), styles["small"]),
        ])
        # Company purchases are individually rounded to full packages,
        # while total purchase is the sum of company purchase quantities.
        for company_row in row.get("companies", []):
            table_rows.append([
                _p("    ↳ " + company_row["company_name"], styles["small"]),
                _p("—", styles["small"]), _p("—", styles["small"]),
                _p(row["unit_name"], styles["small"]),
                _p(format2(company_row["quantity"]), styles["small"]),
                _p("—", styles["small"]),
                _p(format_pack(company_row["purchase_quantity"]), styles["small"]),
            ])
    if len(table_rows) == 1:
        table_rows.append([
            _p("Немає позицій", styles["small"]), _p("—", styles["small"]),
            _p("—", styles["small"]),
            _p("—", styles["small"]), _p("—", styles["small"]),
            _p("—", styles["small"]), _p("—", styles["small"]),
        ])
    elements.append(_table(table_rows, [170, 105, 133, 70, 110, 95, 89]))
    return _response(elements, f"AgroERP_needs_{season.year}_{stage}.pdf")
