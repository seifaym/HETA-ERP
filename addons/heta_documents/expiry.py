from datetime import date, timedelta

from odoo import Command, fields, models
from odoo.exceptions import UserError
from odoo.tools import plaintext2html


def parse_expiry(value):
    if value is False:
        return False
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except (ValueError, TypeError):
        pass
    raise UserError("Choose whether the file expires and enter a valid date if it does.")


class Document(models.Model):
    _inherit = "vctr.document.item"

    expiry = fields.Date(index=True)
    reminders = fields.Json()

    def _reporting_manager(self):
        owner = self.create_uid
        employee = self.env["hr.employee"].search([
            ("company_id", "=", self.company_id.id), ("user_id", "=", owner.id),
        ], limit=1)
        assignment = self.env["vctr.authority"]._assignment(employee) if employee else False
        manager = (assignment.manager_id if assignment else employee.parent_id).user_id
        return (manager - owner).filtered(
            lambda u: u.active and not u.share and self.company_id in u.company_ids
        )

    def _inbox(self, user, text):
        message = self.env["mail.message"].create({
            "message_type": "user_notification", "body": plaintext2html(text),
            "partner_ids": [Command.link(user.partner_id.id)],
            "author_id": self.env.ref("base.partner_root").id,
        })
        self.env["mail.thread"]._notify_thread_by_inbox(message, [{
            "id": user.partner_id.id, "uid": user.id, "notif": "inbox",
        }])

    def _can_read(self, user):
        from .drive import Drive
        if not user.active or user.share or self.company_id not in user.company_ids:
            return False
        drive = Drive(self.with_user(user).with_company(self.company_id).env)
        level, hidden = drive.access(self)
        return level and not hidden

    def _cron_expiry(self):
        today = fields.Date.context_today(self.with_context(tz="Asia/Dubai"))
        for item in self.sudo().search([
            ("deleted", "=", False), ("folder", "=", False),
            ("expiry", ">=", today), ("expiry", "<=", today + timedelta(days=30)),
        ]):
            ancestor = item.parent_id
            while ancestor and not ancestor.deleted:
                ancestor = ancestor.parent_id
            if ancestor:
                continue
            sent = dict(item.reminders or {})
            for user in item.create_uid | item._reporting_manager():
                if not user.active or user.share or item.company_id not in user.company_ids:
                    continue
                name = item.name if item._can_read(user) else f"Restricted document #{item.id}"
                text = f"{name} expires on {item.expiry} ({item.company_id.name})."
                key = str(user.id)
                if key not in sent:
                    item._inbox(user, text)
                    sent[key] = True
                if (item.expiry - today).days <= 14 and user.email and sent[key] != str(today):
                    self.env["mail.mail"].sudo().with_company(item.company_id).create({
                        "subject": "Document expiry reminder",
                        "body_html": plaintext2html(text), "email_to": user.email,
                    })
                    sent[key] = str(today)
            if sent != (item.reminders or {}):
                item.reminders = sent
