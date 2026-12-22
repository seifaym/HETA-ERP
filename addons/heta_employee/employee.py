from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

HR = "hr.group_hr_user"


class Version(models.Model):
    _inherit = "hr.version"

    vctr_basic = fields.Monetary("Basic salary", groups=HR)
    vctr_housing = fields.Monetary("Housing", groups=HR)
    vctr_transport = fields.Monetary("Transport", groups=HR)
    vctr_other = fields.Monetary("Other allowances", groups=HR)
    vctr_total = fields.Monetary("Monthly package", compute="_package", groups=HR)
    vctr_probation = fields.Date("Probation ends", groups=HR)
    vctr_number = fields.Char("Employee number", groups=HR)

    @api.depends("vctr_basic", "vctr_housing", "vctr_transport", "vctr_other")
    def _package(self):
        for version in self:
            version.vctr_total = sum((version.vctr_basic, version.vctr_housing,
                                      version.vctr_transport, version.vctr_other))


class Employee(models.Model):
    _inherit = "hr.employee"

    vctr_documents = fields.One2many("vctr.document", "employee_id", groups=HR)
    vctr_tasks = fields.One2many("vctr.task", "employee_id", groups=HR)
    vctr_reviews = fields.One2many("vctr.review", "employee_id", groups=HR)
    vctr_requests = fields.One2many("vctr.authority", "employee_id", groups=HR)
    vctr_matrix = fields.Text(compute="_matrix", groups=HR)
    vctr_missing = fields.Char(compute="_missing", groups=HR)

    vctr_expired = fields.Integer("Expired", compute="_missing", groups=HR)
    vctr_expiring = fields.Integer("Expiring", compute="_missing", groups=HR)
    vctr_open = fields.Integer("Open tasks", compute="_missing", groups=HR)
    vctr_incomplete = fields.Integer("Missing files", compute="_missing", groups=HR)

    @api.depends("vctr_documents.files", "vctr_documents.expiry", "vctr_documents.active",
                 "vctr_documents.category_id", "vctr_tasks.done")
    def _missing(self):
        required = self.env["vctr.category"].search([("required", "=", True)])
        for emp in self:
            emp.vctr_expired = sum(d.status == "expired" for d in emp.vctr_documents)
            emp.vctr_expiring = sum(d.status == "expiring" for d in emp.vctr_documents)
            emp.vctr_open = sum(not t.done for t in emp.vctr_tasks)
            emp.vctr_incomplete = sum(d.status == "missing" for d in emp.vctr_documents)
            present = emp.vctr_documents.filtered(lambda d: d.status != "missing").category_id
            emp.vctr_missing = ", ".join((required - present).mapped("name")) or False

    def _matrix(self):
        for emp in self:
            emp.vctr_matrix = self.env["vctr.authority"].sudo()._summary(emp.sudo())

    def action_vctr_checklist(self):
        self.ensure_one()
        self.check_access("write")
        phase = self.env.context.get("phase", "join")
        names = {
            "join": ["Collect required documents", "Approve access and manager",
                     "Issue equipment", "Complete induction"],
            "exit": ["Transfer pending approvals and duties", "Recover equipment",
                     "Schedule access revocation", "Complete final settlement"],
        }[phase]
        existing = self.vctr_tasks.filtered(lambda t: t.phase == phase).mapped("name")
        self.env["vctr.task"].create([
            dict(employee_id=self.id, name=name, phase=phase) for name in names if name not in existing
        ])


class EmployeeRecord(models.AbstractModel):
    _name = "vctr.employee.record"
    _description = "Company employee record"

    employee_id = fields.Many2one("hr.employee", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="employee_id.company_id", store=True, index=True)


class Category(models.Model):
    _name = "vctr.category"
    _description = "Employee document category"

    name = fields.Char(required=True)
    required = fields.Boolean("Required for all employees")


class Document(models.Model):
    _name = "vctr.document"
    _inherit = ["vctr.employee.record", "mail.thread", "mail.activity.mixin"]
    _description = "Private employee document"
    _rec_name = "category_id"

    category_id = fields.Many2one("vctr.category", required=True, ondelete="restrict")
    number = fields.Char()
    issued = fields.Date()
    expiry = fields.Date(index=True)
    files = fields.One2many("vctr.file", "document_id", copy=False)
    status = fields.Selection([(s, s.title()) for s in ("missing", "expired", "expiring", "valid")],
                              compute="_status", search="_search_status")
    active = fields.Boolean(default=True)
    previous_id = fields.Many2one("vctr.document", readonly=True, copy=False, ondelete="restrict")

    @api.constrains("issued", "expiry")
    def _check_dates(self):
        for doc in self:
            if doc.issued and doc.expiry and doc.issued > doc.expiry:
                raise ValidationError("Issue date must precede expiry.")

    @api.depends("files", "expiry")
    def _status(self):
        today = fields.Date.today()
        for doc in self:
            doc.status = ("missing" if not doc.files else "expired" if doc.expiry and doc.expiry < today
                          else "expiring" if doc.expiry and doc.expiry <= today + timedelta(days=90)
                          else "valid")

    def _search_status(self, operator, value):
        if operator not in ("in", "not in"):
            return NotImplemented
        today = fields.Date.today()
        limit = today + timedelta(days=90)
        D = fields.Domain
        present = D("files", "!=", False)
        domains = {
            "missing": ~present,
            "expired": present & D("expiry", "<", today),
            "expiring": present & D("expiry", ">=", today) & D("expiry", "<=", limit),
            "valid": present & (D("expiry", "=", False) | D("expiry", ">", limit)),
        }
        domain = D.OR(domains[k] for k in value if k in domains)
        return domain if operator == "in" else ~domain

    def write(self, vals):
        if "employee_id" in vals and any(r.employee_id.id != vals["employee_id"] for r in self):
            raise AccessError("Documents cannot be moved between employees.")
        if "previous_id" in vals or any(not r.active for r in self):
            raise AccessError("Archived document history cannot be changed.")
        return super().write(vals)

    def action_renew(self):
        self.ensure_one()
        self.check_access("write")
        self.lock_for_update()
        if not self.active:
            raise ValidationError("Renew the current document.")
        new = self.copy({"previous_id": self.id, "issued": False, "expiry": False, "number": False})
        self.action_archive()
        return dict(type="ir.actions.act_window", res_model=self._name, res_id=new.id, views=[(False, "form")])

    @api.model
    def _remind(self):
        today = fields.Date.today()
        for doc in self.search([("expiry", "in", [today + timedelta(days=n) for n in (90, 60, 30, 7)])]):
            for user in self.env.ref(HR).all_user_ids.filtered(
                lambda u: u.active and doc.company_id in u.company_ids and not u._is_superuser()
            ):
                summary = f"{doc.employee_id.name} · {doc.category_id.name} expires {doc.expiry}"
                if not doc.activity_ids.filtered(lambda a: a.user_id == user and a.summary == summary
                                                 and a.date_deadline == today):
                    doc.activity_schedule("mail.mail_activity_data_todo", user_id=user.id,
                                          date_deadline=today, summary=summary)


class File(models.Model):
    _name = "vctr.file"
    _description = "Confidential document file"

    document_id = fields.Many2one("vctr.document", required=True, ondelete="restrict")
    company_id = fields.Many2one(related="document_id.company_id", store=True)
    name = fields.Char(required=True)
    content = fields.Binary(required=True, attachment=False)

    @api.constrains("document_id")
    def _current_document(self):
        for record in self:
            if not record.document_id.active:
                raise ValidationError("Files cannot be added to an archived document.")

    def action_preview(self):
        self.ensure_one()
        self.check_access("read")
        return dict(type="ir.actions.act_url", target="new",
                    url=f"/web/content/vctr.file/{self.id}/content?filename_field=name")


class Task(models.Model):
    _name = "vctr.task"
    _inherit = "vctr.employee.record"
    _description = "Employee lifecycle task"

    name = fields.Char(required=True)
    phase = fields.Selection([("join", "Onboarding"), ("exit", "Offboarding"),
                              ("asset", "Asset")], required=True, default="join")
    equipment_id = fields.Many2one("maintenance.equipment", check_company=True)
    owner_id = fields.Many2one("res.users", required=True, default=lambda s: s.env.user)
    deadline = fields.Date()
    done = fields.Boolean("Completed / returned")
    _check_company_auto = True


    def write(self, vals):
        if not self.env.user.has_group(HR) and not self.env.su and set(vals) - {"done"}:
            raise AccessError("Only HR can change task assignments.")
        return super().write(vals)


class Review(models.Model):
    _name = "vctr.review"
    _inherit = "vctr.employee.record"
    _description = "Employee performance review"

    name = fields.Char("Review period", required=True)
    reviewer_id = fields.Many2one("res.users", required=True, default=lambda s: s.env.user)
    objectives = fields.Text()
    assessment = fields.Text()
    rating = fields.Selection([(str(n), str(n)) for n in range(1, 6)])
    development = fields.Text("Development actions")

    def write(self, vals):
        if not self.env.user.has_group(HR) and set(vals) - {"assessment", "rating", "development"}:
            raise AccessError("Only HR can change review assignments and objectives.")
        return super().write(vals)
