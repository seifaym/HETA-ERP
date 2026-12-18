from math import isfinite

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class Service(models.Model):
    _name = "vctr.service"
    _inherit = "vctr.employee.record"
    _description = "HR service request"
    _order = "id desc"

    employee_id = fields.Many2one(default=lambda s: s.env.user.employee_id)
    name = fields.Char("Subject", required=True)
    kind = fields.Selection([
        ("salary", "Salary certificate"), ("letter", "Employment letter"),
        ("advance", "Salary advance"), ("travel", "Business travel"),
        ("overtime", "Overtime"), ("ticket", "Flight ticket"), ("training", "Training"),
        ("equipment", "Equipment"), ("visa", "Visa renewal"), ("raise", "Salary increment"),
        ("promotion", "Promotion"), ("exit", "Resignation"),
    ], required=True)
    details = fields.Text()
    date = fields.Date(required=True, default=fields.Date.context_today)
    currency_id = fields.Many2one(related="company_id.currency_id")
    amount = fields.Monetary()
    hours = fields.Float()
    state = fields.Selection([(k, k.title()) for k in ("draft", "pending", "returned", "approved", "rejected")],
                             default="draft", required=True, readonly=True, copy=False)
    decision_note = fields.Text(readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(employee_id=self.env.user.employee_id.id, state="draft", decision_note=False)
        return super().create(vals_list)

    def write(self, vals):
        self.check_access("write")
        self.lock_for_update()
        if set(vals) - {"kind", "date", "details", "name", "hours", "amount"} or any(
                r.state not in ("draft", "returned") for r in self):
            raise AccessError("Only draft and returned request details can be edited.")
        return super().write(vals)

    def action_submit(self):
        self.ensure_one()
        self.check_access("write")
        self.lock_for_update()
        if self.employee_id.user_id != self.env.user or self.state not in ("draft", "returned", "pending"):
            raise AccessError("Only the employee can submit an open request.")
        if (not all(isfinite(v) and v >= 0 for v in (self.amount, self.hours))
                or (self.kind == "overtime" and not self.hours)):
            raise ValidationError("Check amounts and enter positive hours for overtime.")
        case = self.env["vctr.case"]._open(self, "people")
        super().write(dict(state="pending", decision_note=False))
        return dict(type="ir.actions.act_window", res_model="vctr.case", views=[(False, "form")], res_id=case.id)

    def _group_result(self, event, decision, note):
        if event != "people" or self.state != "pending":
            raise ValidationError("This request is no longer pending.")
        super(Service, self.sudo()).write(dict(state=decision, decision_note=note))
