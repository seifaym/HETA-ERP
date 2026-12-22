from math import isfinite

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError

DIRECTOR = "heta_employee.group_director"
PERMISSION_KINDS = {"assignment", "template", "override", "inherit", "delegate"}
ROLES = {
    "sale": {"user": "sales_team.group_sale_salesman", "supervisor": "sales_team.group_sale_salesman_all_leads",
             "approver": "sales_team.group_sale_salesman_all_leads", "manager": "sales_team.group_sale_manager"},
    "purchase": {"user": "purchase.group_purchase_user", "approver": "purchase.group_purchase_user",
                 "manager": "purchase.group_purchase_manager"},
    "expense": {"approver": "hr_expense.group_hr_expense_team_approver",
                "supervisor": "hr_expense.group_hr_expense_user", "manager": "hr_expense.group_hr_expense_manager"},
    "account": {"viewer": "account.group_account_readonly", "user": "account.group_account_invoice",
                "manager": "account.group_account_manager"},
    "hr": {"user": "hr.group_hr_user", "manager": "hr.group_hr_manager"},
    "stock": {"user": "stock.group_stock_user", "manager": "stock.group_stock_manager"},
    "project": {"user": "project.group_project_user", "manager": "project.group_project_manager"},
    "leave": {"user": "hr_holidays.group_hr_holidays_user", "manager": "hr_holidays.group_hr_holidays_manager"},
}
MODULES = [("sale", "Sales / CRM"), ("purchase", "Purchase"), ("expense", "Expenses"),
           ("account", "Accounting"), ("hr", "Employees (confidential HR)"), ("stock", "Inventory"),
           ("project", "Projects"), ("leave", "Time Off")]
FINANCE = ("sale", "purchase", "expense")
KINDS = [("assignment", "Approve position and reporting line"), ("template", "Position template"),
         ("override", "Employee override"), ("inherit", "Restore position default"),
         ("delegate", "Temporary delegation"), ("depart", "Schedule departure"),
         ("enable", "Enable financial routing for company"), ("disable", "Disable financial routing for company")]


class Authority(models.Model):
    _name = "vctr.authority"
    _description = "Authority change"
    _order = "id desc"
    _check_company_auto = True
    _rec_name = "kind"

    company_id = fields.Many2one("res.company", required=True, default=lambda s: s.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    kind = fields.Selection(KINDS, required=True, default="assignment")
    employee_id = fields.Many2one("hr.employee", check_company=True, ondelete="restrict")
    job_id = fields.Many2one("hr.job", check_company=True, ondelete="restrict")
    manager_id = fields.Many2one("hr.employee", check_company=True, ondelete="restrict")
    user_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    module = fields.Selection(MODULES)
    role = fields.Selection([(r, r.title()) for r in
                             ("none", "viewer", "user", "supervisor", "approver", "manager")], default="none", required=True)
    mode = fields.Selection([("none", "No approval"), ("limit", "Up to limit"),
                             ("unlimited", "Unlimited")], required=True, default="none")
    amount = fields.Monetary("Approval limit")
    approver_id = fields.Many2one("hr.employee", string="Alternate approver / delegate",
                                  check_company=True, ondelete="restrict")
    start = fields.Date()
    end = fields.Date()
    departure = fields.Datetime("Revoke access at")
    notes = fields.Text("Reason / handover")
    state = fields.Selection([(s, s.title()) for s in ("pending", "approved", "rejected", "superseded", "completed")],
                             readonly=True, default="pending", required=True, index=True, copy=False)
    prior_id = fields.Many2one("vctr.authority", readonly=True, copy=False, ondelete="restrict")
    reviewer_id = fields.Many2one("res.users", readonly=True, copy=False, ondelete="restrict")
    reviewed = fields.Datetime(readonly=True, copy=False)
    rejection = fields.Text("Rejection reason", copy=False)

    @api.onchange("employee_id", "kind")
    def _position(self):
        if self.kind == "assignment":
            self.job_id = self.employee_id.job_id
            self.manager_id = self.employee_id.parent_id

    def _prior(self):
        self.ensure_one()
        kinds = {"enable": ["enable", "disable"], "disable": ["enable", "disable"],
                 "override": ["override", "inherit"], "inherit": ["override", "inherit"]}
        domain = [("company_id", "=", self.company_id.id), ("state", "=", "approved"),
                  ("kind", "in", kinds.get(self.kind, [self.kind]))]
        if self.kind == "template":
            domain.append(("job_id", "=", self.job_id.id))
        else:
            domain.append(("employee_id", "=", self.employee_id.id))
        if self.module:
            domain.append(("module", "=", self.module))
        return self.search(domain, limit=1)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create([dict(vals, state="pending", prior_id=False, user_id=False,
                                       reviewer_id=False, reviewed=False, rejection=False) for vals in vals_list])
        for r in records:
            r._validate_request()
            snapshot = dict(user_id=r.employee_id.user_id.id, prior_id=r._prior().id)
            if r.kind == "depart":
                snapshot["manager_id"] = r._assignment(r.employee_id).manager_id.id
            super(Authority, r).write(snapshot)
        return records

    @api.onchange("kind", "module")
    def _reset_role(self):
        if self.kind not in ("override", "template"):
            self.role = "none"
        if self.kind not in ("override", "template") or self.module not in FINANCE:
            self.mode = "none"
        if self.kind not in ("override", "template", "delegate", "depart"):
            self.approver_id = False
        if self.kind in ("enable", "disable", "template"):
            self.employee_id = False
        if self.kind in ("enable", "disable", "assignment", "depart"):
            self.module = False

    def _validate_request(self):
        emp = self.employee_id
        policy = self.kind in ("template", "override")
        if bool(emp) != (self.kind not in ("template", "enable", "disable")):
            raise ValidationError("Select an employee only for individual changes.")
        if emp and (not emp.active or emp.company_id != self.company_id):
            raise ValidationError("Choose an active employee in this company.")
        if bool(self.module) != (policy or self.kind in ("inherit", "delegate")):
            raise ValidationError("Choose a module for rules, overrides and delegation only.")
        if self.kind in ("assignment", "template") and not self.job_id:
            raise ValidationError("Select a position.")
        if self.kind == "assignment":
            manager = self.manager_id
            visited = {emp.id}
            while manager:
                if manager.id in visited or manager.company_id != self.company_id:
                    raise ValidationError("Approved reporting lines must be acyclic and in the same company.")
                visited.add(manager.id)
                manager = self._assignment(manager).manager_id
        if self.kind == "assignment" and (not emp.user_id or emp.user_id.share or not emp.user_id.active
                                          or emp.job_id != self.job_id or emp.parent_id != self.manager_id):
            raise ValidationError("Link an active internal user and submit the current position and manager.")
        if policy and self.role != "none":
            xid = ROLES[self.module].get(self.role)
            if not xid or not self.env.ref(xid, raise_if_not_found=False):
                options = ", ".join(ROLES[self.module])
                raise ValidationError(f"Check that the app is installed. Supported roles in addition to None: {options}.")
        if self.mode != "none" and (not policy or self.module not in FINANCE or
                                    self.role not in ("approver", "manager") or
                                    (self.mode == "limit" and (not isfinite(self.amount) or self.amount <= 0))):
            raise ValidationError("Choose a financial approver or manager and a positive limit or unlimited authority.")
        if self.approver_id and (not self.approver_id.active or self.approver_id == emp or self.approver_id.company_id != self.company_id):
            raise ValidationError("Choose a different approver in this company.")
        if self.kind == "delegate" and (not self.approver_id or self.module not in FINANCE
                                         or not self.start or not self.end or self.start > self.end):
            raise ValidationError("Select a financial module, delegate and valid date range.")
        if self.kind == "depart" and self.approver_id and not self._assignment(self.approver_id):
            raise ValidationError("The handover recipient needs an approved assignment.")
        if self.kind == "depart" and (not self.departure or not self.notes or not emp.user_id
                                     or len(emp.user_id.company_ids) != 1 or emp.user_id._is_admin() or emp.user_id.has_group(DIRECTOR)):
            raise ValidationError("Provide a departure time and handover. Protected accounts require administrator review.")

    can_review = fields.Boolean(compute="_compute_can_review")

    def _review_allowed(self):
        self.ensure_one()
        if self.kind in PERMISSION_KINDS:
            return self.env.user == self.env.ref("base.user_admin") and self.env.user.has_group("base.group_system")
        return self.env.user.has_group(DIRECTOR) and self.create_uid != self.env.user

    @api.depends_context("uid")
    @api.depends("kind", "create_uid", "state")
    def _compute_can_review(self):
        for request in self:
            request.can_review = request.state == "pending" and request._review_allowed()

    def write(self, vals):
        if set(vals) != {"rejection"} or any(
                r.state != "pending" or not r._review_allowed() for r in self):
            raise AccessError("Submit a new request to change authority.")
        return super().write(vals)

    def _decide(self, approve):
        self.ensure_one()
        self.check_access("write")
        if not self._review_allowed():
            if self.kind in PERMISSION_KINDS:
                raise AccessError("Only the Administrator account can review employee permissions.")
            raise AccessError("The Managing Director must review a proposal submitted by someone else.")
        self.company_id.sudo().lock_for_update()
        self.lock_for_update()
        if self.state != "pending":
            raise ValidationError("This proposal was already reviewed.")
        if not approve and not self.rejection:
            raise ValidationError("Enter a rejection reason.")
        if approve:
            self._validate_request()
            if self._prior() != self.prior_id or self.user_id != self.employee_id.user_id:
                raise ValidationError("The previous policy or linked account changed. Submit again.")
            if self.prior_id:
                super(Authority, self.prior_id).write({"state": "superseded"})
        super().write(dict(state="approved" if approve else "rejected", reviewer_id=self.env.uid,
                           reviewed=fields.Datetime.now()))
        if approve:
            self.sudo()._apply()
            self.env["hr.employee"].invalidate_model(["vctr_matrix"])

    def action_approve(self):
        self._decide(True)

    def action_reject(self):
        self._decide(False)

    @api.model
    def _active(self, company, kind, **keys):
        return self.search([("company_id", "=", company.id), ("state", "=", "approved"),
                            ("kind", "=", kind)] + [(k, "=", v) for k, v in keys.items()])

    def _assignment(self, emp):
        return self._active(emp.company_id, "assignment", employee_id=emp.id)[:1]

    def _policy(self, assignment, module):
        if not assignment:
            return self.browse()
        return (self._active(assignment.company_id, "override", employee_id=assignment.employee_id.id, module=module)
                or self._active(assignment.company_id, "template", job_id=assignment.job_id.id, module=module))[:1]

    def _summary(self, emp):
        a = self._assignment(emp)
        user = a.user_id or emp.user_id
        if not user:
            return "No internal account linked."
        lines = [f"{a.job_id.name} · Reports to {a.manager_id.name or '—'} · {user.name}" if a else
                 "No approved assignment. Existing Odoo permissions remain in effect."]
        if a and (emp.job_id != a.job_id or emp.parent_id != a.manager_id or emp.user_id != a.user_id):
            lines.append("Profile differs from approved assignment. Submit an updated assignment.")
        for module, label in MODULES:
            rule = self._policy(a, module)
            actual = [role for role, xid in ROLES[module].items()
                      if (group := self.env.ref(xid, raise_if_not_found=False)) and group in user.all_group_ids]
            access = "/".join(actual) or "no managed group"
            if rule:
                cap = f"{rule.amount:,.2f} {rule.currency_id.name}" if rule.mode == "limit" else rule.mode
                lines.append(f"{label} · {rule.role} ({rule.kind}) · Approval: {cap} · "
                             f"{(rule.approver_id or a.manager_id).name or '—'} · Odoo: {access}")
            else:
                lines.append(f"{label} · Odoo: {access} · No approval")
        return "\n".join(lines)

    def _apply(self):
        if self.kind == "depart" and self.departure <= fields.Datetime.now():
            self._depart()
            return
        if self.kind == "template":
            assignments = self._active(self.company_id, "assignment", job_id=self.job_id.id)
        elif self.kind in ("assignment", "override", "inherit"):
            assignments = self._assignment(self.employee_id)
        else:
            return
        for a in assignments:
            if not a.employee_id.active or a.user_id != a.employee_id.user_id:
                raise ValidationError("Review the employee's linked user before applying permissions.")
            if self.kind == "assignment" and self.prior_id and self.prior_id.user_id != a.user_id:
                raise ValidationError("Reconcile the previous user before changing accounts.")
            for module in ([self.module] if self.module else ROLES):
                rule = self._policy(a, module)
                previous = self._policy(self.prior_id, module) if self.kind == "assignment" else self.prior_id
                if rule or previous:
                    self._sync(a.user_id, module, rule.role or "none")

    def _sync(self, user, module, role):
        if len(user.company_ids) != 1 or self.company_id not in user.company_ids:
            raise ValidationError("Odoo groups are global. Use a dedicated single-company account.")
        roles = ROLES[module]
        groups = self.env["res.groups"]
        for xid in set(roles.values()):
            groups |= self.env.ref(xid, raise_if_not_found=False) or self.env["res.groups"]
        target = self.env.ref(roles[role]) if role != "none" else self.env["res.groups"]
        commands = [Command.unlink(g.id) for g in (user.group_ids & groups) - target]
        if target:
            commands.append(Command.link(target.id))
        user.write({"group_ids": commands})
        if (user.all_group_ids & groups) != (target.all_implied_ids & groups):
            raise ValidationError("Another Odoo group grants conflicting permissions. Resolve the conflict first.")

    def _complete(self):
        super().write({"state": "completed"})
