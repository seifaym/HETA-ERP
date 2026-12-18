import re
import subprocess
from datetime import datetime
from pathlib import Path

from odoo import fields, models
from odoo.exceptions import ValidationError


def suggestions(text):
    values = {}
    number = re.search(r"(?i)\b(?:passport|document|id|permit|visa)\s*(?:no\.?|number|#)\s*:?\s*([A-Z0-9-]{5,24})\b", text)
    if number:
        values["number"] = number[1]
    for field, label in (("expiry", "expiry|expiration|expires"), ("issued", "issue|issued")):
        match = re.search(rf"(?i)\b(?:{label})\b(?: date)?\s*:?\s*(\d{{2}}[./-]\d{{2}}[./-]\d{{4}})", text)
        if match:
            try:
                values[field] = datetime.strptime(re.sub("[.-]", "/", match[1]), "%d/%m/%Y").date()
            except ValueError:
                pass
    return values


class File(models.Model):
    _inherit = "vctr.file"

    def action_scan(self):
        self.ensure_one()
        self.check_access("read")
        doc = self.document_id
        doc.check_access("write")
        if not doc.active or self.content.size > 10000000:
            raise ValidationError("Use an active document and a file up to 10 MB.")
        try:
            process = subprocess.run(["/usr/bin/swift", str(Path(__file__).with_suffix(".swift"))],
                                     input=self.content.content, capture_output=True, timeout=60, check=True)
        except (OSError, subprocess.SubprocessError):
            raise ValidationError("Local recognition needs macOS Vision and Swift on the Odoo server.") from None
        text = process.stdout.decode("utf8", errors="replace").strip()[:12000]
        if not text:
            raise ValidationError("No readable text found. Use a clearer image or PDF.")
        defaults = dict(file_id=self.id, text=text, **suggestions(text))
        return dict(type="ir.actions.act_window", name="Review extracted details", target="new",
                    res_model="vctr.scan", views=[(False, "form")],
                    context={"default_" + k: v for k, v in defaults.items()})


class Scan(models.TransientModel):
    _name = "vctr.scan"
    _description = "Review document details"

    file_id = fields.Many2one("vctr.file", required=True)
    text = fields.Text()
    number = fields.Char()
    issued = fields.Date()
    expiry = fields.Date()

    def action_apply(self):
        self.ensure_one()
        self.check_access("read")
        self.file_id.check_access("read")
        doc = self.file_id.document_id
        doc.check_access("write")
        if not doc.active:
            raise ValidationError("This document is archived.")
        doc.write({key: self[key] for key in ("issued", "expiry", "number") if self[key]})
        return {"type": "ir.actions.act_window_close"}
