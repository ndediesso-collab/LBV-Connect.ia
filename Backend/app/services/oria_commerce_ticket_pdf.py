"""Generate black-and-white ORIA event tickets with embedded QR codes."""
from __future__ import annotations

import re
from datetime import datetime
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph


PAGE_WIDTH = 420
PAGE_HEIGHT = 595


def _draw_paragraph(pdf: canvas.Canvas, text: str, x: float, y: float, width: float,
                    font_size: float = 10, leading: float | None = None,
                    color: colors.Color = colors.black) -> float:
    style = ParagraphStyle(
        "ticket",
        fontName="Helvetica",
        fontSize=font_size,
        leading=leading or font_size * 1.35,
        textColor=color,
        spaceAfter=0,
        spaceBefore=0,
    )
    paragraph = Paragraph(escape(str(text or "")), style)
    _, height = paragraph.wrap(width, PAGE_HEIGHT)
    paragraph.drawOn(pdf, x, y - height)
    return height


def _qr_drawing(value: str, size: float = 118) -> Drawing:
    qr = QrCodeWidget(value)
    x0, y0, x1, y1 = qr.getBounds()
    width = max(x1 - x0, 1)
    height = max(y1 - y0, 1)
    drawing = Drawing(size, size, transform=[size / width, 0, 0, size / height, 0, 0])
    drawing.add(qr)
    return drawing


def _filename(phone: str, buyer_name: str) -> str:
    digits = re.sub(r"\D", "", phone or "") or "SANSNUMERO"
    first_name = (buyer_name or "CLIENT").strip().split()[0]
    abbreviation = re.sub(r"[^A-Za-z0-9]", "", first_name)[:3].upper() or "CLI"
    return f"{digits}_{abbreviation}.pdf"


def build_ticket_pdf(payload: dict[str, Any]) -> tuple[bytes, str]:
    order = payload.get("order") or {}
    event = payload.get("event") or {}
    ticket_type = payload.get("ticket_type") or {}
    tickets = payload.get("tickets") or []
    if order.get("payment_status") != "paid" or not tickets:
        raise ValueError("Tickets are only available after payment confirmation.")

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT))
    pdf.setTitle(f"Billets {event.get('title', 'ORIA')}")
    pdf.setAuthor("ORIA Commerce")

    title = str(event.get("title") or "Événement ORIA")
    venue = str(event.get("venue") or "")
    starts_at = str(event.get("starts_at") or "")
    if starts_at:
        try:
            dt = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
            starts_label = dt.strftime("%d/%m/%Y à %H:%M")
        except ValueError:
            starts_label = starts_at
    else:
        starts_label = "Date à confirmer"

    for index, ticket in enumerate(tickets, start=1):
        pdf.setFillColor(colors.black)
        pdf.roundRect(24, 24, PAGE_WIDTH - 48, PAGE_HEIGHT - 48, 16, stroke=1, fill=0)
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(44, PAGE_HEIGHT - 58, "ORIA COMMERCE  /  BILLET ÉLECTRONIQUE")
        pdf.setLineWidth(1)
        pdf.line(44, PAGE_HEIGHT - 70, PAGE_WIDTH - 44, PAGE_HEIGHT - 70)

        y = PAGE_HEIGHT - 105
        height = _draw_paragraph(pdf, title, 44, y, PAGE_WIDTH - 88, 19, 23)
        y -= height + 16
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(44, y, str(ticket_type.get("name") or "Entrée"))
        pdf.setFont("Helvetica", 8)
        pdf.drawRightString(PAGE_WIDTH - 44, y, f"BILLET {index}/{len(tickets)}")
        y -= 25

        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(44, y, "TITULAIRE")
        y -= 16
        _draw_paragraph(pdf, str(ticket.get("holder_name") or order.get("buyer_name") or ""), 44, y, PAGE_WIDTH - 88, 13, 16)
        y -= 44

        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(44, y, "LIEU")
        y -= 15
        _draw_paragraph(pdf, venue, 44, y, PAGE_WIDTH - 88, 10, 13)
        y -= 32
        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(44, y, "DATE")
        y -= 15
        _draw_paragraph(pdf, starts_label, 44, y, PAGE_WIDTH - 88, 10, 13)
        y -= 42

        qr = _qr_drawing(str(ticket["qr_token"]), 122)
        renderPDF.draw(qr, pdf, (PAGE_WIDTH - 122) / 2, y - 124)
        y -= 146

        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawCentredString(PAGE_WIDTH / 2, y, str(ticket.get("ticket_code") or ""))
        y -= 23
        pdf.setFont("Helvetica", 8)
        pdf.drawCentredString(PAGE_WIDTH / 2, y, f"Commande {order.get('reference', '')}")
        y -= 27
        pdf.setFont("Helvetica", 7)
        pdf.drawCentredString(PAGE_WIDTH / 2, y, "Présentez ce QR code à l'entrée. Un seul passage autorisé.")
        pdf.drawCentredString(PAGE_WIDTH / 2, 43, "Billet nominatif — vérification électronique à l'entrée.")
        pdf.showPage()

    pdf.save()
    return buffer.getvalue(), _filename(order.get("buyer_phone", ""), order.get("buyer_name", ""))
