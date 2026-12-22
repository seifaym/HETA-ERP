import logging

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .authority import DIRECTOR, ROLES

_logger = logging.getLogger(__name__)
SALE_ACTIVITY = "vctr_sale_approval.review_activity"
PO_ACTIVITY = "vctr_employee.po_review"


class Routing(models.Model):
    _inherit = "vctr.authority"

    def _enabled(self, company):
        return bool(self.sudo()._active(company, "enable"))

    def _eligible(self, emp, module, amount, requester):
        assignment = self._assignment(emp)
        user = assignment.user_id
        rule = self._policy(assignment, module)
        return (emp.active and user and user.active and user != requester and user == emp.user_id
                and emp.company_id in user.company_ids and rule.mode in ("limit", "unlimited")
                and user.has_group(ROLES[module]["approver"])
                and (rule.mode == "unlimited" or rule.currency_id.compare_amounts(amount, rule.amount) <= 0))

    def _route(self, company, module, requester, amount):
        self = self.sudo()
        today = fields.Date.today()
        assignment = self._active(company, "assignment", user_id=requester.id)[:1]
        if not assignment or assignment.employee_id.user_id != requester or not assignment.employee_id.active:
            return self.env["res.users"]
        candidate = self._policy(assignment, module).approver_id or assignment.manager_id
        seen = {assignment.employee_id.id}
        while candidate and candidate.id not in seen and candidate.company_id == company:
            seen.add(candidate.id)
            if not candidate.active:
                handover = self.search([("kind", "=", "depart"), ("state", "=", "completed"),
                                        ("company_id", "=", company.id), ("employee_id", "=", candidate.id)], limit=1)
                candidate = handover.approver_id or handover.manager_id
                continue
            if self._eligible(candidate, module, abs(amount), requester):
                delegation = self._active(company, "delegate", employee_id=candidate.id, module=module)[:1]
                if not delegation or not delegation.start <= today <= delegation.end:
                    return candidate.user_id
                delegate = delegation.approver_id
                if delegate.company_id == company and self._eligible(delegate, module, abs(amount), requester):
                    return delegate.user_id
            candidate = self._assignment(candidate).manager_id
        return self.env["res.users"]

    def _responsible(self, company, user):
        if user:
            return user
        directors = self.env.ref(DIRECTOR).sudo().all_user_ids.filtered(
            lambda u: u.active and company in u.company_ids)
        if not directors:
            raise ValidationError("No eligible approver. Configure a Managing Director for this company.")
        return directors[:1]

    @api.model
    def _refresh(self):
        for req in self.search([("kind", "=", "depart"), ("state", "=", "approved"),
                                ("departure", "<=", fields.Datetime.now())]):
            try:
                with self.env.cr.savepoint():
                    req._depart()
            except Exception:
                _logger.exception("Unable to complete departure %s", req.id)
        for company in self._active_companies():
            for model, domain, activity in [
                ("sale.order", [("vctr_stage", "in", ["quote_review", "order_review"])], SALE_ACTIVITY),
                ("purchase.order", [("state", "=", "to approve")], PO_ACTIVITY),
                ("hr.expense", [("approval_state", "=", "submitted")], None),
            ]:
                for record in self.env[model].search(domain + [("company_id", "=", company.id)]):
                    try:
                        with self.env.cr.savepoint():
                            record._vctr_notify(activity)
                    except Exception:
                        _logger.exception("Cannot route %s %s", model, record.id)

    def _active_companies(self):
        return self.search([("kind", "=", "enable"), ("state", "=", "approved")]).company_id

    def _depart(self):
        self.lock_for_update()
        if self.state != "approved":
            return
        if (self.user_id._is_admin() or self.user_id.has_group(DIRECTOR) or len(self.user_id.company_ids) != 1
                or self.company_id not in self.user_id.company_ids):
            raise ValidationError("Protected accounts require administrative review.")
        if self.user_id != self.employee_id.user_id:
            raise ValidationError("Recheck the departing account.")
        self.user_id.write({"active": False})
        self.employee_id.action_archive()
        policies = self.search([
            ("state", "=", "approved"), ("company_id", "=", self.company_id.id),
            ("kind", "in", ["assignment", "override", "delegate"]),
            "|", ("employee_id", "=", self.employee_id.id),
            "&", ("kind", "=", "delegate"), ("approver_id", "=", self.employee_id.id),
        ])
        (policies | self)._complete()
        if self.approver_id.active and self.approver_id.user_id.active:
            self.env["vctr.task"].search([("owner_id", "=", self.user_id.id), ("done", "=", False),
                                         ("company_id", "=", self.company_id.id)]).write(
                {"owner_id": self.approver_id.user_id.id})


class OrderRouting(models.AbstractModel):
    _name = "vctr.order.routing"
    _description = "Financial routing"

    def _vctr_notify(self, activity):
        routing = self.env["vctr.authority"]
        user = self._vctr_user()
        owner = routing._responsible(self.company_id, user)
        summary = "Review transaction" if user else "Blocked approval — check HETA authority"
        pending = self.sudo().activity_ids.filtered(lambda a: a.activity_type_id == self.env.ref(activity))
        if not pending:
            self.sudo().activity_schedule(activity, user_id=owner.id, summary=summary)
        elif pending.user_id != owner or any(a.summary != summary for a in pending):
            pending.write({"user_id": owner.id, "summary": summary})

    def _check_locked_terms(self):
        for order in self:
            if order.state in ("purchase", "sale") and self.env["vctr.authority"]._enabled(order.company_id):
                raise AccessError("Cancel and resubmit before changing an approved transaction.")

    def _amount(self):
        return self.currency_id._convert(self.amount_total, self.company_id.currency_id,
                                         self.company_id, fields.Date.to_date(self.date_order))


class Sale(models.Model):
    _name = "sale.order"
    _inherit = ["sale.order", "vctr.order.routing"]

    def _vctr_user(self, submit=False):
        requester = self.env.user if submit else self.vctr_requester_id
        return self.env["vctr.authority"]._route(self.company_id, "sale", requester, self._amount())

    def write(self, vals):
        if {"order_line", "currency_id", "partner_id", "company_id", "pricelist_id", "date_order"} & vals.keys():
            self._check_locked_terms()
        return super().write(vals)

    def _review_manager(self, manager_only):
        routing = self.env["vctr.authority"]
        if not routing._enabled(self.company_id):
            return super()._review_manager(manager_only)
        user = self._vctr_user(submit=not manager_only)
        if manager_only and user.id != self.env.uid:
            raise AccessError("Only the eligible approver may review this transaction.")
        return routing._responsible(self.company_id, user)

    def _compute_can_review(self):
        super()._compute_can_review()
        for order in self:
            if order.vctr_requester_id and self.env["vctr.authority"]._enabled(order.company_id):
                order.vctr_can_review = order._vctr_user().id == self.env.uid


class Purchase(models.Model):
    _name = "purchase.order"
    _inherit = ["purchase.order", "vctr.order.routing"]

    def _vctr_user(self):
        return self.env["vctr.authority"]._route(self.company_id, "purchase", self.create_uid, self._amount())

    vctr_reviewer = fields.Boolean(compute="_compute_reviewer")

    @api.depends_context("uid")
    def _compute_reviewer(self):
        for order in self:
            order.vctr_reviewer = (self.env["vctr.authority"]._enabled(order.company_id)
                                   and order._approval_allowed())

    def write(self, vals):
        if {"order_line", "currency_id", "partner_id", "company_id", "date_order", "fiscal_position_id"} & vals.keys():
            self._check_locked_terms()
            if vals.get("state") == "purchase" and any(
                self.env["vctr.authority"]._enabled(po.company_id) for po in self
            ):
                raise AccessError("Review the submitted terms separately from approving them.")
        result = super().write(vals)
        if vals.get("state") in ("cancel", "draft", "sent"):
            self.activity_unlink([PO_ACTIVITY])
        return result

    def _approval_allowed(self):
        if self.env["vctr.authority"]._enabled(self.company_id):
            return self.state == "to approve" and self._vctr_user().id == self.env.uid
        return super()._approval_allowed()

    def _check_approval_allowed(self):
        for po in self:
            if self.env["vctr.authority"]._enabled(po.company_id) and not po._approval_allowed():
                raise AccessError("Purchase approval requires the assigned approver.")
        return super()._check_approval_allowed()

    def button_confirm(self):
        result = super().button_confirm()
        for po in self:
            if po.state == "to approve" and self.env["vctr.authority"]._enabled(po.company_id):
                po._vctr_notify(PO_ACTIVITY)
        return result

    def button_approve(self, force=False):
        self.filtered(lambda po: self.env["vctr.authority"]._enabled(po.company_id))._check_approval_allowed()
        result = super().button_approve(force=force)
        self.filtered(lambda p: p.state == "purchase").activity_feedback([PO_ACTIVITY])
        return result


class Expense(models.Model):
    _inherit = "hr.expense"

    def _individual_routing(self):
        return self.env["vctr.authority"]._enabled(self.company_id)

    def _vctr_user(self):
        return self.env["vctr.authority"]._route(self.company_id, "expense",
                                                 self.employee_id.sudo().user_id, self.total_amount)

    def _vctr_notify(self, activity=None):
        owner = self.env["vctr.authority"]._responsible(self.company_id, self._vctr_user())
        if self.manager_id != owner:
            self.sudo().manager_id = owner.id
            if self.approval_state == "submitted":
                self.sudo().activity_unlink(["hr_expense.mail_act_expense_approval"])
                self.sudo().update_activities_and_mails()

    def _can_be_autovalidated(self):
        return not self._individual_routing() and super()._can_be_autovalidated()

    def action_submit(self):
        for expense in self:
            if expense._individual_routing():
                expense._vctr_notify()
        return super().action_submit()

    def _get_cannot_approve_reason(self):
        reasons = super()._get_cannot_approve_reason()
        for expense in self:
            if expense._individual_routing() and expense._vctr_user().id != self.env.uid:
                reasons[expense.id] = "Only the assigned expense approver may approve."
        return reasons

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for expense in records:
            if expense.approval_state == "approved" and expense._individual_routing():
                raise AccessError("Submit the expense before approval.")
        return records

    def write(self, vals):
        if {"employee_id", "company_id", "total_amount", "total_amount_currency", "currency_id",
            "currency_rate", "quantity", "price_unit", "tax_ids", "product_id", "date"} & vals.keys():
            for expense in self:
                if expense.approval_state == "approved" and expense._individual_routing():
                    raise AccessError("Reset this expense before changing its financial terms.")
        if vals.get("approval_state") == "approved" or vals.get("state") == "approved":
            for expense in self:
                if expense._individual_routing() and (
                    expense.approval_state != "submitted" or expense._vctr_user().id != self.env.uid
                    or set(vals) - {"approval_state", "manager_id", "approval_date"}
                ):
                    raise AccessError("Only the assigned approver can approve a submitted expense.")
        return super().write(vals)


class FinancialLine(models.AbstractModel):
    _name = "vctr.financial.line"
    _description = "Approved financial line protection"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        products = lines.filtered(lambda line: not line.display_type and not getattr(line, "is_downpayment", False))
        products.order_id._check_locked_terms()
        return lines

    def write(self, vals):
        if {"order_id", "product_id", "price_unit", "discount", "tax_ids", "tax_id", "product_qty",
            "product_uom_qty", "product_uom_id", "uom_id", "price_subtotal", "price_total"} & vals.keys():
            orders = self.order_id
            if vals.get("order_id"):
                orders |= orders.browse(vals["order_id"])
            orders._check_locked_terms()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _check_financial_deletion(self):
        self.order_id._check_locked_terms()


class SaleLine(models.Model):
    _name = "sale.order.line"
    _inherit = ["vctr.financial.line", "sale.order.line"]


class PurchaseLine(models.Model):
    _name = "purchase.order.line"
    _inherit = ["vctr.financial.line", "purchase.order.line"]
