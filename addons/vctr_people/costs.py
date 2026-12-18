from math import isfinite

from odoo import api, fields, models
from odoo.exceptions import ValidationError

HR = "hr.group_hr_user"
TEAMS = [("office", "Office staff"), ("site", "Site team")]
PROVISIONS = ["insurance", "visa", "permit", "flight", "gratuity"]


class Version(models.Model):
    _inherit = "hr.version"

    workforce = fields.Selection(TEAMS, groups=HR)
    insurance = fields.Monetary("Monthly insurance provision", groups=HR)
    visa = fields.Monetary("Monthly visa provision", groups=HR)
    permit = fields.Monetary("Monthly work permit provision", groups=HR)
    flight = fields.Monetary("Monthly flight provision", groups=HR)
    gratuity = fields.Monetary("Monthly gratuity provision", groups=HR)
    budget_days = fields.Float("Working days / month", groups=HR)
    budget_hours = fields.Float("Working hours / day", groups=HR)
    loaded_cost = fields.Monetary("Monthly staff cost", compute="_cost", groups="hr.group_hr_manager")
    daily_cost = fields.Monetary(compute="_cost", groups="hr.group_hr_manager")
    labour_rate = fields.Float("Hourly cost", compute="_cost", groups="hr.group_hr_manager", digits=(16, 4))

    @api.constrains("budget_days", "budget_hours", *PROVISIONS)
    def _check_budget(self):
        for rec in self:
            if (any(not isfinite(rec[k]) or rec[k] < 0 for k in PROVISIONS + ["budget_days", "budget_hours"])
                    or rec.budget_days > 31 or rec.budget_hours > 24):
                raise ValidationError("Check monthly provisions, days (0–31) and hours (0–24).")

    @api.depends("vctr_total", "wage", "budget_days", "budget_hours", *PROVISIONS)
    def _cost(self):
        for rec in self:
            rec.loaded_cost = (rec.vctr_total or rec.wage) + sum(rec[k] for k in PROVISIONS)
            rec.daily_cost = rec.loaded_cost / rec.budget_days if rec.budget_days else 0
            rec.labour_rate = rec.daily_cost / rec.budget_hours if rec.budget_hours else 0


class Labour(models.Model):
    _name = "vctr.labour"
    _description = "Labour allocation"
    _order = "date desc, id desc"
    _check_company_auto = True
    _rec_name = "date"

    company_id = fields.Many2one("res.company", required=True, default=lambda s: s.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True, default=fields.Date.context_today)
    stage = fields.Selection([("estimate", "Estimate"), ("actual", "Actual")], required=True, default="estimate")
    project_id = fields.Many2one("project.project", check_company=True, ondelete="restrict")
    order_id = fields.Many2one("sale.order", check_company=True, ondelete="restrict")
    employee_id = fields.Many2one("hr.employee", check_company=True, ondelete="restrict")
    supplier_id = fields.Many2one("res.partner", "Subcontractor", check_company=True, ondelete="restrict")
    team = fields.Selection(TEAMS + [("external", "Subcontracted manpower")], readonly=True)
    workers = fields.Integer(required=True, default=1)
    hours = fields.Float("Hours per person", required=True)
    rate = fields.Float("Hourly rate", digits=(16, 4))
    total = fields.Monetary(compute="_compute_total", store=True)

    @api.depends("workers", "hours", "rate", "currency_id")
    def _compute_total(self):
        for line in self:
            line.total = line.currency_id.round(line.workers * line.hours * line.rate) if line.currency_id else 0

    @api.constrains("project_id", "order_id", "stage", "workers", "hours", "rate", "employee_id", "supplier_id", "team")
    def _validate(self):
        for line in self:
            if not (line.project_id or line.order_id) or (line.stage == "actual" and not line.project_id):
                raise ValidationError("Choose a project or quotation. Actual hours require a project.")
            if bool(line.employee_id) == bool(line.supplier_id) or not line.team:
                raise ValidationError("Choose one employee with a workforce type or one subcontractor.")
            if line.workers < 1 or (line.employee_id and line.workers != 1):
                raise ValidationError("Use one worker per employee or a positive crew size.")
            if not all(isfinite(v) and v > 0 for v in (line.hours, line.rate)):
                raise ValidationError("Enter positive hours and a rate. Check employee compensation and working hours.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(self._add_missing_default_values(vals))
            emp = self.env["hr.employee"].browse(vals.get("employee_id"))
            if emp:
                vals.update(team=emp.workforce, rate=emp.labour_rate)
            else:
                vals["team"] = "external"
        return super().create(vals_list)

    def write(self, vals):
        if {"team", "employee_id", "supplier_id", "company_id", "rate"} & vals.keys():
            raise ValidationError("Create a replacement allocation to change the worker or rate.")
        return super().write(vals)


def labour_action(record, key):
    record.ensure_one()
    record.check_access("read")
    action = record.env["ir.actions.actions"]._for_xml_id("vctr_people.labour")
    action.update(domain=[(key, "=", record.id)], context={"group_by": ["stage"], "default_" + key: record.id,
                  "default_company_id": (record.company_id or record.env.company).id})
    return action


class Project(models.Model):
    _inherit = "project.project"

    def action_labour(self):
        return labour_action(self, "project_id")


class Sale(models.Model):
    _inherit = "sale.order"

    def action_labour(self):
        return labour_action(self, "order_id")
