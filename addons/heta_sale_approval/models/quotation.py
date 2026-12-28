"""Fill the original HETA quotation artwork in its native design coordinates."""
import re
from io import BytesIO
from pathlib import Path

from PyPDF2 import PdfReader, PdfWriter
from PyPDF2.generic import DecodedStreamObject, NameObject
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

from odoo import models
from odoo.tools import html2plaintext

FORM = Path(__file__).parents[1] / 'report/HETA_Quotation.pdf'


def strip_fields(match):
    block = match.group()
    position = re.search(rb'([\d.]+) ([\d.]+) Tm', block)
    if position:
        x, y = (round(float(value)) for value in position.groups())
        if (y in (116, 204, 332, 754, 773) or 459 <= y <= 686
                or (x, y) in ((109, 377), (673, 738))):
            return b''
    return block


def quotation(order):
    currency = order.currency_id
    digits = currency.decimal_places

    def money(value):
        return f'{value:,.{digits}f}'

    def wrapped(text, width):
        return simpleSplit(text or '', 'Helvetica', 11, width)

    rows = []
    for line in order.order_line:
        description = line.label or line.name or line.product_id.display_name or ''
        if line.vctr_remarks:
            description += '\n' + line.vctr_remarks
        if line.discount:
            description += f' (-{line.discount:g}%)'
        parts = wrapped(description, 262) or ['']
        cells = () if line.display_type else (
            line.product_uom_id.name, f'{line.product_uom_qty:g}',
            f'{line.price_unit:,.4f}'.rstrip('0').rstrip('.'), money(line.price_subtotal))
        for index in range(0, len(parts), 2):
            rows.append((parts[index:index + 2], cells if not index else ()))

    terms = wrapped(html2plaintext(order.note or ''), 340)
    customer = wrapped(order.partner_id.name, 310)
    # Keep the standard report when the fixed form cannot hold the data.
    if len(terms) > 5 or len(customer) > 4:
        return
    writer = PdfWriter()
    pages = max(1, (len(rows) + 6) // 7)
    for page_number in range(pages):
        page = PdfReader(BytesIO(FORM.read_bytes())).pages[0]
        stream = DecodedStreamObject()
        stream.set_data(re.sub(rb'BT\b.*?\bET', strip_fields, page.get_contents().get_data(), flags=re.S))
        page[NameObject('/Contents')] = stream
        layer = BytesIO()
        canvas = Canvas(layer, pagesize=tuple(map(float, page.mediabox[2:])))
        canvas.scale(.75, .75)

        def put(x, y, text, width, size=11, right=False, bold=False, color='#102137'):
            text = str(text or '')
            text.encode('cp1252')
            font = 'Helvetica-Bold' if bold else 'Helvetica'
            size = min(size, size * width / max(1, canvas.stringWidth(text, font, size)))
            if size < 7:
                raise OverflowError
            canvas.setFont(font, size)
            canvas.setFillColor(color)
            draw = canvas.drawRightString if right else canvas.drawString
            draw(x, 1122.56 - y, text)

        put(733, 116, order.name, 185, 14, True)
        put(60, 204, order.company_id.name, 335, 13, bold=True)
        for i, part in enumerate(customer):
            put(410, 204 + i * 16, part, 310, 13, bold=True)
        put(80, 332, order.date_order.strftime('%d %b %Y'), 150, 12)
        put(241, 332, order.validity_date and order.validity_date.strftime('%d %b %Y'), 150, 12)
        put(403, 332, order.client_order_ref, 150, 12)
        put(564, 332, currency.name, 145, 12)
        put(111, 377, order.project_id.name, 610, 12)
        start = page_number * 7
        for i in range(7):
            y = 459 + i * 37.8
            put(75, y, f'{start+i+1:02}', 19, color='#415874')
            if start + i >= len(rows):
                continue
            parts, cells = rows[start + i]
            for j, part in enumerate(parts):
                put(100, y + j * 13 - 6 * (len(parts)-1), part, 264)
            for x, width, cell in zip((424, 485, 592, 727), (51, 53, 100, 125), cells):
                put(x, y, cell, width, right=True)
        for i, term in enumerate(terms):
            put(60, 754 + i * 14, term, 340)
        if page_number == pages - 1:
            if order.amount_tax:
                put(465, 717, 'Tax', 100)
                put(728, 717, money(order.amount_tax), 165, right=True)
            put(728, 738, money(order.amount_untaxed), 165, 12, True)
            put(465, 773, 'Total ' + currency.name, 118, 14, bold=True, color='#b74714')
            put(728, 773, money(order.amount_total), 140, 14, True, True, '#b74714')
        else:
            put(465, 773, 'Continued', 230, 14)
        if pages > 1:
            put(380, 1076, f'{page_number+1} / {pages}', 90)
        canvas.save()
        page.merge_page(PdfReader(layer).pages[0])
        writer.add_page(page)
    output = BytesIO()
    writer.write(output)
    output.seek(0)
    return output


class QuotationReport(models.Model):
    _inherit = 'ir.actions.report'

    def _render_qweb_pdf_prepare_streams(self, report_ref, data, res_ids=None):
        result = super()._render_qweb_pdf_prepare_streams(report_ref, data, res_ids=res_ids)
        if self._get_report(report_ref).report_name != 'sale.report_saleorder':
            return result
        for order in self.env['sale.order'].browse(res_ids or []):
            if (order.state not in ('draft', 'sent') or order.company_id.name != 'HETA'
                    or not result.get(order.id, {}).get('stream')
                    or order.quotation_document_ids or order.order_line.product_document_ids):
                continue
            try:
                stream = quotation(order)
            except (UnicodeEncodeError, OverflowError):
                continue
            if stream:
                result[order.id]['stream'] = stream
        return result
