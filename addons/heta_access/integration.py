from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .cases import MODELS, company_of
from .policy import EVENTS, admin

# A client-supplied context can never be this object.
_FINAL = object()
SCOPE = {
    "sale.order": ("sale", "user_id"), "sale.order.line": ("sale", "order_id.user_id"),
    "crm.lead": ("sale", "user_id"), "purchase.order": ("purchase", "user_id"),
    "purchase.order.line": ("purchase", "order_id.user_id"),
    "hr.expense": ("expense", "employee_id.user_id"), "hr.leave": ("leave", "user_id"),
    "hr.employee": ("hr", "user_id"), "hr.version": ("hr", "employee_id.user_id"),
    "vctr.labour": ("hr", "employee_id.user_id"), "vctr.history": ("hr", "employee_id.user_id"),
    "vctr.document": ("hr", "employee_id.user_id"), "vctr.file": ("hr", "document_id.employee_id.user_id"),
    "account.move": ("account", "create_uid"), "account.move.line": ("account", "move_id.create_uid"),
    "account.payment": ("account", "create_uid"), "project.task": ("project", "user_ids"),
    "project.project": ("project", "user_id"), "stock.picking": ("stock", "user_id"),
    "stock.move": ("stock", "picking_id.user_id"), "stock.move.line": ("stock", "picking_id.user_id"),
}
FLAGS = {"read": "view_ok", "write": "edit_ok", "create": "create_ok", "unlink": "delete_ok",
         "export": "export_ok"}


class Access(models.AbstractModel):
    _inherit = "base"

    def _matrix_domain(self, operation):
        if self.env.su or self._name not in SCOPE:
            return fields.Domain.TRUE
        module, owner = SCOPE[self._name]
        member = self.env["vctr.member"]._winner(self.env.user, module)
        if not member:
            return fields.Domain.TRUE
        rights = member._rights()
        if (not rights.view_ok or not rights[FLAGS[operation]] or not member.employee_id.active
                or member.employee_id.user_id.id != self.env.uid):
            return fields.Domain.FALSE
        if rights.scope == "all":
            return fields.Domain.TRUE
        ids = [self.env.uid]
        if rights.scope == "team":
            ids += self.env["hr.employee"].sudo().search([
                ("id", "child_of", member.employee_id.id), ("company_id", "=", member.company_id.id),
            ]).user_id.ids
        return fields.Domain(owner, "in", ids)

    def _access_domain(self, operation):
        return super()._access_domain(operation) & self._matrix_domain(operation)

    def export_data(self, fields_to_export):
        if self._matrix_domain("export").is_false():
            raise AccessError("Your access matrix disables export for this application.")
        return super().export_data(fields_to_export)


class Request(models.TransientModel):
    _name = "vctr.submit"
    _description = "Request group approval"

    event = fields.Selection(EVENTS, required=True)

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        model = self.env.context.get("active_model")
        if model in MODELS.values() and self.env.context.get("active_id"):
            doc = self.env[model].browse(self.env.context["active_id"])
            event = next(k for k, v in MODELS.items() if model == v)
            if model == "account.move":
                event = "bill" if doc.is_purchase_document(True) else "invoice" if doc.is_sale_document(True) else "journal"
            if model == "sale.order":
                event = "order" if doc.vctr_stage == "order_review" else "quote"
            values["event"] = event
        return values

    def action_submit(self):
        self.ensure_one()
        if self.env.context.get("active_model") != MODELS[self.event]:
            raise ValidationError("Select a transaction type that matches the open record.")
        doc = self.env[MODELS[self.event]].browse(self.env.context.get("active_id")).exists()
        doc.ensure_one()
        doc.check_access("write")
        if self.event == "people":
            return doc.action_submit()
        if self.event in ("quote", "order", "po", "expense"):
            if self.event in ("quote", "order"):
                stage = "quote_review" if self.event == "quote" else "order_review"
                if doc.vctr_stage != stage:
                    raise ValidationError("Use the quotation or order request button first.")
            if self.event == "po" and doc.state != "to approve":
                raise ValidationError("Confirm the purchase order first.")
            if self.event == "expense" and doc.approval_state != "submitted":
                raise ValidationError("Submit the expense first.")
            old = self.env["vctr.case"]._latest(doc, self.event)
            if old and old.requester_id != self.env.user and not admin(self.env):
                raise AccessError("Ask the requester to resubmit.")
            requester = old.requester_id or self.env.user
        else:
            requester = self.env.user
        case = self.env["vctr.case"]._open(doc, self.event, requester)
        return dict(type="ir.actions.act_window", res_model="vctr.case", views=[(False, "form")], res_id=case.id)


class Sale(models.Model):
    _inherit = "sale.order"

    def _vctr_notify(self, activity):
        if not self._group_case():
            return super()._vctr_notify(activity)

    def _request_review(self, stage, summary):
        event = "quote" if stage == "quote_review" else "order"
        if event == "quote":
            lines = self.order_line.filtered(lambda l: not l.display_type)
            if any(l.discount > 0 for l in lines):
                self.env["vctr.case"]._require(self, "discount")
            if self.env["vctr.flow"]._find(self.company_id, "cost") and any(l.margin < 0 for l in lines.sudo()):
                self.env["vctr.case"]._require(self, "cost")
        if not self.env["vctr.flow"]._find(self.company_id, event):
            return super()._request_review(stage, summary)
        self._check_review_stage(("draft",) if event == "quote" else ("approved",))
        self._start_review(stage)
        self.env["vctr.case"]._open(self, event)

    def _group_case(self):
        event = {"quote_review": "quote", "order_review": "order"}.get(self.vctr_stage)
        if event:
            case = self.env["vctr.case"]._latest(self, event)
            if case.state == "pending":
                return case
        return self.env["vctr.case"]

    def _compute_can_review(self):
        super()._compute_can_review()
        for order in self:
            if order._group_case():
                order.vctr_can_review = False

    def _review_access(self, stages, *, manager_only=False):
        if manager_only and self.env.context.get("_vctr_final") is _FINAL:
            self._check_review_stage(stages)
            return self.env.user
        if manager_only and self._group_case():
            raise AccessError("Use the Access & Approvals dashboard to review this transaction.")
        return super()._review_access(stages, manager_only=manager_only)

    def _group_result(self, event, decision, note):
        self._check_review_stage(("quote_review",) if event == "quote" else ("order_review",))
        if decision != "approved":
            self._reset_review(return_note=note)
            return
        doc = self.with_context(_vctr_final=_FINAL)
        if event == "quote":
            doc.action_approve_quotation()
        else:
            doc.action_confirm()

    def _reset_review(self, **kwargs):
        case = self._group_case()
        if case:
            self.check_access("write")
            case._close("superseded", "Quotation withdrawn for revision.")
        return super()._reset_review(**kwargs)

    def write(self, vals):
        if vals.get("state") == "cancel":
            for doc in self.filtered(lambda r: r.state != "cancel"):
                self.env["vctr.case"]._require(doc, "cancel")
        return super().write(vals)


class Purchase(models.Model):
    _inherit = "purchase.order"

    def _vctr_notify(self, activity):
        if not self.env["vctr.flow"]._find(self.company_id, "po"):
            return super()._vctr_notify(activity)

    def _approval_allowed(self):
        if self.env["vctr.flow"]._find(self.company_id, "po"):
            return self.env.context.get("_vctr_final") is _FINAL and self.state == "to approve"
        return super()._approval_allowed()

    def button_confirm(self):
        orders = self.filtered(lambda r: r.state in ("draft", "sent")
                               and self.env["vctr.flow"]._find(r.company_id, "po"))
        result = super().button_confirm()
        for doc in orders:
            self.env["vctr.case"]._open(doc, "po")
        return result

    def _group_result(self, event, decision, note):
        if self.state != "to approve":
            raise ValidationError("The purchase order is no longer pending.")
        if decision == "approved":
            self.with_context(_vctr_final=_FINAL).button_approve()
        else:
            self.write({"state": "draft" if decision == "returned" else "cancel"})

    def _check_approval_allowed(self):
        for doc in self:
            if self.env["vctr.flow"]._find(doc.company_id, "po") and not doc._approval_allowed():
                raise AccessError("Review this purchase in Access & Approvals.")
        return super()._check_approval_allowed()


class Expense(models.Model):
    _inherit = "hr.expense"

    def _individual_routing(self):
        return not self.env["vctr.flow"]._find(self.company_id, "expense") and super()._individual_routing()

    def _vctr_notify(self, activity=None):
        if self._individual_routing():
            return super()._vctr_notify(activity)

    def update_activities_and_mails(self):
        native = self.filtered(lambda doc: doc.state != "submitted"
                               or not self.env["vctr.flow"]._find(doc.company_id, "expense"))
        if native:
            return super(Expense, native).update_activities_and_mails()

    def _can_be_autovalidated(self):
        return not self.env["vctr.flow"]._find(self.company_id, "expense") and super()._can_be_autovalidated()

    def action_submit(self):
        result = super().action_submit()
        for doc in self:
            if self.env["vctr.flow"]._find(doc.company_id, "expense"):
                self.env["vctr.case"]._open(doc, "expense")
        return result

    def _group_result(self, event, decision, note):
        if self.approval_state != "submitted":
            raise ValidationError("The expense is no longer pending.")
        doc = self.with_context(_vctr_final=_FINAL)
        if decision == "approved":
            doc._do_approve()
        elif decision == "returned":
            doc._do_reset_approval()
        else:
            doc._do_refuse(note)

    def _get_cannot_approve_reason(self):
        reasons = super()._get_cannot_approve_reason()
        for doc in self:
            if self.env["vctr.flow"]._find(doc.company_id, "expense"):
                reasons[doc.id] = False if self.env.context.get("_vctr_final") is _FINAL else "Use Access & Approvals."
        return reasons

    def write(self, vals):
        if {"employee_id", "company_id", "total_amount", "total_amount_currency", "currency_id",
            "currency_rate", "quantity", "price_unit", "tax_ids", "product_id", "date"} & vals.keys():
            for expense in self:
                if expense.approval_state == "approved" and self.env["vctr.flow"]._find(expense.company_id, "expense"):
                    raise AccessError("Reset the approved expense before editing it.")
        if vals.get("approval_state") in ("approved", "refused") and self.env.context.get("_vctr_final") is not _FINAL:
            if any(self.env["vctr.flow"]._find(d.company_id, "expense") for d in self):
                raise AccessError("Review this expense in Access & Approvals.")
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        docs = super().create(vals_list)
        if any(d.approval_state == "approved" and self.env["vctr.flow"]._find(d.company_id, "expense") for d in docs):
            raise AccessError("Submit expenses for group review first.")
        return docs


class Gate(models.AbstractModel):
    _name = "vctr.gate"
    _description = "Transaction approval prerequisite"

    def _gate_event(self):
        return False

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for doc in records:
            event = doc._gate_event()
            if event and self.env["vctr.flow"]._find(company_of(doc), event):
                raise ValidationError("Create the record in a preliminary state and request approval first.")
        return records

    def write(self, vals):
        # Payment posting may write paid twice while generating the same entry.
        # Consume approval only once, at the outermost transition.
        guard = self.env.context.get("_vctr_gate")
        if isinstance(guard, tuple) and len(guard) == 3 and guard[0] is _FINAL and guard[1] == self._name and set(self.ids) <= guard[2]:
            return super().write(vals)
        previous = {doc.id: doc._gate_event() for doc in self.sudo()}
        target = self.with_context(_vctr_gate=(_FINAL, self._name, frozenset(self.ids)))
        result = super(Gate, target).write(vals)
        for doc in self.sudo():
            event = doc._gate_event()
            if event and not previous[doc.id]:
                self.env["vctr.case"]._require(doc, event)
        return result


class Invoice(models.Model):
    _name = "account.move"
    _inherit = ["vctr.gate", "account.move"]

    def _gate_event(self):
        if self.state == "posted" and not self.origin_payment_id:
            return "bill" if self.is_purchase_document(True) else "invoice" if self.is_sale_document(True) else "journal"


class Payment(models.Model):
    _name = "account.payment"
    _inherit = ["vctr.gate", "account.payment"]

    def _gate_event(self):
        return "payment" if self.state in ("paid", "reconciled") else False


class Lead(models.Model):
    _name = "crm.lead"
    _inherit = ["vctr.gate", "crm.lead"]

    def _gate_event(self):
        return "won" if self.stage_id.is_won else False


class Leave(models.Model):
    _name = "hr.leave"
    _inherit = ["vctr.gate", "hr.leave"]

    def _process_auto_approve_activities(self):
        if self.env["vctr.flow"]._find(company_of(self), "leave"):
            self.sudo().add_follower(self.employee_id.id)
            self.sudo().activity_update()
            return
        return super()._process_auto_approve_activities()

    def _gate_event(self):
        return "leave" if self.state == "validate" else False


class Task(models.Model):
    _name = "project.task"
    _inherit = ["vctr.gate", "project.task"]

    def _gate_event(self):
        return "done" if self.state == "1_done" else False


class Employee(models.Model):
    _inherit = "hr.employee"

    def write(self, vals):
        if "active" in vals and not vals["active"] and not self.env.su:
            for employee in self.filtered("active"):
                self.env["vctr.case"]._require(employee, "archive")
        return super().write(vals)


class Terms(models.AbstractModel):
    _inherit = "vctr.order.routing"

    def _check_locked_terms(self):
        super()._check_locked_terms()
        for doc in self:
            if doc.state in ("purchase", "sale"):
                events = ("po",) if doc._name == "purchase.order" else ("order", "quote")
                if any(self.env["vctr.case"]._latest(doc, event).state == "approved" for event in events):
                    raise AccessError("Cancel and resubmit before changing approved commercial terms.")
