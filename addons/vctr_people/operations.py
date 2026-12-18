from datetime import timedelta

from odoo import api, fields, models
from markupsafe import escape

from .costs import HR


class Category(models.Model):
    _inherit = "vctr.category"

    job_ids = fields.Many2many("hr.job", string="Required for roles")


class Document(models.Model):
    _inherit = "vctr.document"

    sponsor = fields.Char()
    currency_id = fields.Many2one(related="company_id.currency_id")
    renewal_cost = fields.Monetary(copy=False)


class Task(models.Model):
    _inherit = "vctr.task"

    currency_id = fields.Many2one(related="company_id.currency_id")
    replacement_cost = fields.Monetary()
    condition_out = fields.Text("Condition on issue")
    condition_in = fields.Text("Condition on return")
    issued_photo = fields.Image(attachment=False, max_width=1280)
    return_photo = fields.Image(attachment=False, max_width=1280)
    receipt = fields.Binary("Receipt signature", attachment=False)
    issued_on = fields.Date()
    returned_on = fields.Date()


class History(models.Model):
    _name = "vctr.history"
    _inherit = "vctr.employee.record"
    _description = "Employment history"
    _order = "date desc, id desc"

    date = fields.Date(required=True, default=fields.Date.context_today)
    name = fields.Char("Event", required=True)
    note = fields.Text()


CLEARANCE = ["IT", "Finance", "HR", "Operations", "Line manager", "Management"]


class Employee(models.Model):
    _inherit = "hr.employee"

    people_history = fields.One2many("vctr.history", "employee_id", groups=HR)
    services = fields.One2many("vctr.service", "employee_id", groups=HR)
    clearance = fields.Char(compute="_clearance", groups=HR)

    @api.depends("job_id", "vctr_documents.files", "vctr_documents.expiry", "vctr_documents.active",
                 "vctr_documents.category_id", "vctr_tasks.done")
    def _missing(self):
        super()._missing()
        categories = self.env["vctr.category"].search([("job_ids", "!=", False), ("required", "=", False)])
        for emp in self:
            present = emp.vctr_documents.filtered(lambda d: d.status != "missing").category_id
            missing = categories.filtered(lambda c: emp.job_id and emp.job_id in c.job_ids) - present
            emp.vctr_missing = ", ".join(filter(None, [emp.vctr_missing, *missing.mapped("name")])) or False

    @api.depends("vctr_tasks.phase", "vctr_tasks.name", "vctr_tasks.done")
    def _clearance(self):
        for emp in self:
            tasks = emp.vctr_tasks.filtered(lambda t: t.phase in ("asset", "exit"))
            names = tasks.filtered(lambda t: t.phase == "exit" and t.done).mapped("name")
            if not tasks.filtered(lambda t: t.phase == "exit"):
                emp.clearance = "Not started"
            elif all("Sign-off · " + k in names for k in CLEARANCE) and all(tasks.mapped("done")):
                emp.clearance = "Cleared"
            else:
                emp.clearance = "Pending sign-offs or returns"

    def action_start_clearance(self):
        self.ensure_one()
        self.check_access("write")
        self.lock_for_update()
        self.with_context(phase="exit").action_vctr_checklist()
        existing = self.vctr_tasks.filtered(lambda t: t.phase == "exit").mapped("name")
        self.env["vctr.task"].create([dict(employee_id=self.id, name="Sign-off · " + name, phase="exit")
                                     for name in CLEARANCE if "Sign-off · " + name not in existing])

    def write(self, vals):
        tracked = {"parent_id": "Manager", "department_id": "Department", "job_id": "Position",
                   "active": "Active", "wage": "Wage", "contract_date_end": "Contract end",
                   "vctr_basic": "Basic pay", "vctr_probation": "Probation end"}
        keys = sorted(vals.keys() & tracked.keys())
        before = {e.id: {k: e[k] for k in keys} for e in self.sudo()} if keys else {}
        result = super().write(vals)
        for emp in self.sudo() if keys else []:
            changes = [tracked[k] for k in keys if before[emp.id][k] != emp[k]]
            if changes:
                self.env["vctr.history"].sudo().create(dict(employee_id=emp.id, name="Changed " + ", ".join(changes)))
        return result


class Company(models.Model):
    _inherit = "res.company"

    people_summary = fields.Html(compute="_people_summary", groups=HR)

    @api.depends_context("uid", "tz")
    def _people_summary(self):
        for company in self:
            employees = self.env["hr.employee"].search([("company_id", "=", company.id)])
            today = fields.Date.context_today(self)
            soon = today + timedelta(days=90)
            pending = self.env["vctr.service"].search_count([("company_id", "=", company.id), ("state", "=", "pending")])
            cards = [
                ("Active employees", len(employees)), ("On leave", len(employees.filtered("is_absent"))),
                ("Expired documents", sum(employees.mapped("vctr_expired"))),
                ("Expiring within 90 days", sum(employees.mapped("vctr_expiring"))),
                ("Missing requirements", len(employees.filtered("vctr_missing"))),
                ("Contracts ending in 90 days", sum(bool(e.contract_date_end and today <= e.contract_date_end <= soon) for e in employees)),
                ("Probation ending in 90 days", sum(bool(e.vctr_probation and today <= e.vctr_probation <= soon) for e in employees)),
                ("Pending HR services", pending),
            ]
            if self.env.su or self.env.user.has_group("hr.group_hr_manager"):
                cards.extend([
                    ("Monthly staff cost", f"{sum(employees.mapped('loaded_cost')):,.2f} {escape(company.currency_id.name)}"),
                    ("Missing hourly cost", len(employees.filtered(lambda e: not e.labour_rate))),
                ])
            company.people_summary = '<div class="row">' + ''.join(
                f'<div class="col-md-4 mb-3"><div class="border rounded p-3">{label}<h2>{value}</h2></div></div>'
                for label, value in cards) + '</div>'
