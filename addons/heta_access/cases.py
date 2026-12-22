import hashlib
from datetime import timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import plaintext2html

from .policy import EVENTS, METHODS, admin

MODELS = {"quote": "sale.order", "order": "sale.order", "discount": "sale.order",
          "cost": "sale.order", "cancel": "sale.order", "won": "crm.lead", "po": "purchase.order",
          "expense": "hr.expense", "invoice": "account.move", "bill": "account.move",
          "journal": "account.move", "payment": "account.payment", "archive": "hr.employee", "people": "vctr.service", "leave": "hr.leave",
          "done": "project.task", "transfer": "stock.picking"}


def company_of(doc):
    return doc.company_id or doc.env.company


def terms(doc, event):
    company = company_of(doc)
    amount = 0
    if event in ("quote", "order", "discount", "cost", "cancel", "po"):
        amount = doc._amount()
        data = (doc.partner_id.id, doc.currency_id.id, doc.date_order, doc.amount_total,
                [(l.id, l.product_id.id, l.write_date, l.price_unit, l.price_subtotal) for l in doc.order_line])
    elif event == "people":
        amount = doc.amount
        data = (doc.employee_id.id, doc.name, doc.kind, doc.date, doc.hours, doc.details)
    elif event == "expense":
        amount = doc.total_amount
        data = (doc.employee_id.id, doc.date, doc.product_id.id, doc.currency_id.id,
                doc.total_amount_currency, doc.name, doc.payment_mode)
    elif event in ("invoice", "bill", "journal"):
        amount = doc.amount_total_signed if event != "journal" else sum(doc.line_ids.mapped("debit"))
        data = (doc.date, doc.partner_id.id, doc.move_type, doc.currency_id.id,
                [(l.account_id.id, l.partner_id.id, l.balance, l.amount_currency, l.name) for l in doc.line_ids])
    elif event == "payment":
        amount = doc.currency_id._convert(doc.amount, company.currency_id, company, doc.date)
        data = (doc.date, doc.partner_id.id, doc.partner_bank_id.id, doc.currency_id.id, doc.amount,
                doc.payment_type, doc.payment_method_line_id.id, doc.journal_id.id)
    elif event == "won":
        amount = doc.expected_revenue
        data = (doc.name, doc.partner_id.id, doc.user_id.id)
    elif event == "leave":
        data = (doc.employee_id.id, doc.work_entry_type_id.id, doc.date_from, doc.date_to, doc.number_of_days)
    elif event == "transfer":
        data = [(m.product_id.id, m.quantity, m.location_id.id, m.location_dest_id.id) for m in doc.move_ids]
    else:
        data = (doc.name, doc.project_id.id, doc.user_ids.ids) if event == "done" else (doc.name, doc.user_id.id)
    stamp = (doc._name, doc.id, company.id, event, amount, data)
    return abs(amount), hashlib.sha256(repr(stamp).encode()).hexdigest()


class Member(models.Model):
    _inherit = "vctr.member"

    def _qualifies(self, doc, amount, excluded):
        user = self.user_id
        if (not self.enabled or not self.employee_id.active or user != self.employee_id.user_id
                or not user.active or user.share or self.company_id not in user.company_ids):
            return False
        if user.id in excluded and not (self.self_rule == "yes" or
                                       self.self_rule == "default" and self.group_id.self_ok):
            return False
        rights = self._winner(user, self.module)._rights()
        if not rights.approve_ok or not rights.view_ok or not self._rights().approve_ok:
            return False
        limit = self._effective_limit()
        if limit.mode == "limited" and self.currency_id.compare_amounts(amount, limit.amount) > 0:
            return False
        target = doc.with_user(user).with_company(self.company_id)
        return target.has_access("read") and (doc._name not in ("sale.order", "purchase.order", "hr.expense")
                                                or target.has_access("write"))


class Group(models.Model):
    _inherit = "vctr.group"

    def _route_case(self, doc, requester, amount):
        excluded = {requester.id, doc.create_uid.id}
        if doc._name in ("hr.expense", "hr.leave"):
            excluded.add(doc.employee_id.user_id.id)
        today = fields.Date.today()
        group = self
        path = []
        while group and group.id not in path:
            path.append(group.id)
            members = group.member_ids.filtered(lambda m: m._qualifies(doc, amount, excluded))
            ids = []
            for member in members:
                if member.delegate_id and member.start <= today <= member.end:
                    member = members.filtered(lambda m: m.employee_id == member.delegate_id)
                    if not member or member.delegate_id and member.start <= today <= member.end:
                        continue
                if member.user_id.id not in ids:
                    ids.append(member.user_id.id)
            if ids:
                return group, ids, path
            if group.escalation == "manager":
                manager = group.manager_id
                candidate = self.env["vctr.member"].search([
                    ("employee_id", "=", manager.id), ("module", "=", group.module),
                    ("company_id", "=", group.company_id.id), ("enabled", "=", True),
                ]).filtered(lambda m: m._qualifies(doc, amount, excluded)
                            and not (m.delegate_id and m.start <= today <= m.end))[:1]
                if candidate:
                    return candidate.group_id, [candidate.user_id.id], path + [candidate.group_id.id]
            if group.escalation != "group":
                break
            group = group.higher_id
        raise ValidationError("No eligible approver. Ask Administrator to check membership, limits and escalation.")


class Case(models.Model):
    _name = "vctr.case"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Approval request"
    _order = "id desc"

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    amount = fields.Monetary()
    event = fields.Selection(EVENTS, required=True, index=True)
    document = fields.Integer(required=True, index=True)
    signature = fields.Char(required=True)
    requester_id = fields.Many2one("res.users", required=True)
    group_id = fields.Many2one("vctr.group", required=True)
    method = fields.Selection(METHODS, required=True)
    reviewers = fields.Json(required=True)
    approved = fields.Json(default=list)
    participant_ids = fields.Many2many("res.users", "vctr_case_participant")
    waiting_ids = fields.Many2many("res.users", "vctr_case_waiting")
    state = fields.Selection([(s, s.title()) for s in ("pending", "approved", "returned", "rejected", "superseded")],
                             default="pending", required=True, index=True)
    escalated = fields.Boolean()
    overdue = fields.Boolean(index=True)
    next_reminder = fields.Datetime()
    history = fields.Text()
    can_act = fields.Boolean(compute="_can_act")
    used = fields.Boolean()

    @api.depends_context("uid")
    @api.depends("waiting_ids", "state")
    def _can_act(self):
        for case in self:
            case.can_act = case.state == "pending" and self.env.user in case.waiting_ids

    def _doc(self):
        return self.env[MODELS[self.event]].browse(self.document)

    def action_document(self):
        self.ensure_one()
        self.check_access("read")
        doc = self._doc()
        doc.check_access("read")
        return dict(type="ir.actions.act_window", res_model=doc._name, res_id=doc.id, views=[(False, "form")])

    def _log(self, action):
        line = f"{fields.Datetime.now()} UTC · {self.env.user.name} · {action}"
        self.sudo().history = ((self.history or "") + "\n" + line).strip()
        self.env["vctr.audit"]._log(self.company_id, self.name, action, self)

    def _notify(self, users, subject, note=""):
        self.ensure_one()
        title = f"{subject} · {self.name}"
        url = f"{self.get_base_url()}/odoo/action-{self.env.ref('heta_access.dashboard').id}/{self.id}"
        for user in users.filtered("active"):
            self.sudo().with_context(mail_activity_quick_update=True).activity_schedule(
                "mail.mail_activity_data_todo", user_id=user.id, summary=title, note=plaintext2html(note))
            if user.email:
                self.env["mail.mail"].sudo().create(dict(subject=title, email_to=user.email,
                    body_html=plaintext2html(f"{title}\n{note}\n{url}"), auto_delete=True))

    def _wait(self, ids):
        self.sudo().write({"waiting_ids": [Command.set(ids)], "overdue": False,
                           "next_reminder": fields.Datetime.now() + timedelta(hours=self.sudo().group_id.reminder)})
        self._notify(self.waiting_ids, "Approval required")

    def _close(self, state, note=""):
        self.sudo().activity_unlink(["mail.mail_activity_data_todo"])
        self.sudo().write(dict(state=state, waiting_ids=[Command.clear()], next_reminder=False, overdue=False))
        self._log(state.title() + (f" · {note}" if note else ""))
        self._notify(self.requester_id, state.title(), note)

    @api.model
    def _reminders(self):
        for case in self.search([("state", "=", "pending"), ("next_reminder", "<=", fields.Datetime.now())]):
            case.lock_for_update()
            if case.state == "pending" and case.next_reminder <= fields.Datetime.now():
                case.activity_unlink(["mail.mail_activity_data_todo"])
                case._notify(case.waiting_ids, "Approval reminder")
                case.write(dict(overdue=True, next_reminder=fields.Datetime.now() + timedelta(hours=case.group_id.reminder)))

    def _latest(self, doc, event):
        return self.sudo().search([("company_id", "=", company_of(doc).id), ("document", "=", doc.id),
                                   ("event", "=", event)], limit=1)

    def _open(self, doc, event, requester=None):
        doc.ensure_one()
        doc.check_access("write")
        doc.lock_for_update()
        company = company_of(doc)
        flow = self.env["vctr.flow"]._find(company, event)
        if not flow:
            raise ValidationError("No enabled group workflow for this transaction.")
        requester = requester or self.env.user
        amount, signature = terms(doc.sudo(), event)
        group, ids, path = flow.group_id._route_case(doc.sudo(), requester, amount)
        old = self._latest(doc, event)
        if old.state == "pending":
            if old.signature == signature and old.reviewers == ids and old.group_id == group and old.method == group.method:
                raise ValidationError("This request is already pending.")
            old._close("superseded", "Transaction terms or routing changed.")
        if old.state == "rejected" and old.signature == signature:
            raise ValidationError("This transaction was rejected. Change the terms before submitting a new request.")
        case = self.sudo().create(dict(name=f"{dict(EVENTS)[event]} · {doc.display_name}",
            event=event, company_id=company.id, document=doc.id, requester_id=requester.id,
            amount=amount, signature=signature, group_id=group.id, method=group.method, reviewers=ids,
            participant_ids=[Command.set(list(set(ids + [requester.id])))], escalated=len(path) > 1))
        case._log(f"Submitted · route {path} · reviewers {ids} · {group.method}")
        case._wait(ids[:1] if group.method == "sequence" else ids)
        return case

    def _require(self, doc, event):
        flow = self.env["vctr.flow"]._find(company_of(doc), event)
        if not flow:
            return
        doc.lock_for_update()
        case = self._latest(doc, event)
        if case.state != "approved" or case.used or case.signature != terms(doc.sudo(), event)[1]:
            raise ValidationError(f"Use Actions → Request group approval for {dict(EVENTS)[event]} first.")
        group, ids, _path = flow.group_id._route_case(doc.sudo(), case.requester_id, case.amount)
        if (group, ids, group.method) != (case.group_id, case.reviewers, case.method):
            raise ValidationError("The approval route has changed. Request a fresh review.")
        case.used = True
        case._log("Applied to transaction")

    def action_withdraw(self):
        self.ensure_one()
        self.check_access("read")
        self.sudo().lock_for_update()
        if self.state != "pending" or not (admin(self.env) or self.requester_id == self.env.user):
            raise AccessError("Only Administrator or the requester can withdraw a pending request.")
        if self.event in ("quote", "order", "po", "expense", "people"):
            doc = self._doc()
            doc.check_access("write")
            self._close("superseded", "Withdrawn for revision")
            if doc.exists():
                doc._group_result(self.event, "returned", "Withdrawn for revision")
        else:
            self._close("superseded", "Withdrawn for revision")
        return True

    def action_approve(self):
        return self._decide("approved", "")

    def action_return(self):
        return self._reason("returned")

    def action_reject(self):
        return self._reason("rejected")

    def _reason(self, state):
        self.ensure_one()
        self.check_access("read")
        return dict(type="ir.actions.act_window", res_model="vctr.reason", views=[(False, "form")],
                    target="new", context={"default_case_id": self.id, "default_decision": state})

    def _decide(self, decision, note):
        self.ensure_one()
        self.check_access("read")
        doc = self._doc()
        doc.check_access("read")
        doc.lock_for_update()
        case = self.sudo()
        case.lock_for_update()
        if case.state != "pending" or self.env.user not in case.waiting_ids:
            raise AccessError("Only a current reviewer can decide this request.")
        if decision != "approved" and not note.strip():
            raise ValidationError("Provide a reason.")
        flow = self.env["vctr.flow"]._find(case.company_id, case.event)
        if not flow or terms(doc.sudo(), case.event)[1] != case.signature:
            raise ValidationError("Workflow or terms changed. Submit a fresh review.")
        group, ids, path = flow.group_id._route_case(doc.sudo(), case.requester_id, case.amount)
        if (group, ids, group.method) != (case.group_id, case.reviewers, case.method):
            raise ValidationError("Reviewers changed. Resubmit for the new approval route.")
        if decision == "approved":
            done = (case.approved or []) + [self.env.uid]
            case.approved = done
            case._log("Vote approved" + (" (self-approval)" if self.env.user == case.requester_id else ""))
            remaining = [uid for uid in ids if uid not in done]
            if case.method != "any" and remaining:
                case.activity_unlink(["mail.mail_activity_data_todo"])
                case._wait(remaining[:1] if case.method == "sequence" else remaining)
                return True
        case._close(decision, note)
        if case.event in ("quote", "order", "po", "expense", "people"):
            doc._group_result(case.event, decision, note)
        return True


class Reason(models.TransientModel):
    _name = "vctr.reason"
    _description = "Decision reason"

    case_id = fields.Many2one("vctr.case", required=True)
    decision = fields.Selection([("returned", "Return for correction"), ("rejected", "Reject")], required=True)
    reason = fields.Text(required=True)

    def action_apply(self):
        self.ensure_one()
        self.case_id._decide(self.decision, self.reason or "")
        return {"type": "ir.actions.act_window_close"}
