import json
from math import isfinite

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.vctr_employee.authority import MODULES, ROLES

ROLE_BATCH = object()
METHODS = [("any", "Any one"), ("all", "All eligible"), ("sequence", "Sequential")]
LIMITS = [("limited", "Up to limit"), ("unlimited", "Unlimited")]
TRANSACTIONS = {
    "sale": [("quote", "Quotation"), ("order", "Sales order"), ("discount", "Discount"),
             ("cost", "Below cost"), ("cancel", "Sales cancellation"), ("won", "CRM opportunity won")],
    "purchase": [("po", "Purchase order")],
    "expense": [("expense", "Expense")],
    "account": [("invoice", "Customer invoice"), ("bill", "Vendor bill"), ("journal", "Journal entry"), ("payment", "Payment")],
    "hr": [("archive", "Archive employee"), ("people", "HR service request")],
    "leave": [("leave", "Time off validation")],
    "project": [("done", "Task completion")],
    "stock": [("transfer", "Inventory transfer")],
}
EVENTS = [pair for events in TRANSACTIONS.values() for pair in events]
MODULE = {key: app for app, events in TRANSACTIONS.items() for key, label in events}


def admin(env):
    return env.user == env.ref("base.user_admin") and env.user.has_group("base.group_system")


class Audit(models.Model):
    _name = "vctr.audit"
    _description = "Access and approval log"
    _order = "id desc"

    company_id = fields.Many2one("res.company", required=True)
    user_id = fields.Many2one("res.users", required=True)
    name = fields.Char(required=True)
    details = fields.Text()
    case_id = fields.Many2one("vctr.case")

    def _log(self, company, name, details="", case=None):
        self.sudo().create(dict(company_id=company.id, user_id=self.env.uid, name=name,
                                details=details, case_id=case and case.id or False))


class Setting(models.AbstractModel):
    _name = "vctr.setting"
    _description = "Administrator setting"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", default=lambda s: s.env.company, required=True)
    currency_id = fields.Many2one(related="company_id.currency_id")

    def _guard(self):
        if not admin(self.env):
            raise AccessError("Only Administrator can change access and approval settings.")
        self.env.companies.sudo().lock_for_update()

    def _snapshot(self):
        return {r.id: {k: r[k].ids if f.relational else r[k] for k, f in r._fields.items()
                       if f.store and k not in ("id", "write_date", "write_uid", "create_uid", "create_date") and not f.related} for r in self}

    def _changed(self, before=None):
        for r in self:
            delta = {"before": (before or {}).get(r.id), "after": r._snapshot()[r.id]}
            self.env["vctr.audit"]._log(r.company_id, f"{self._description} #{r.id}",
                                        json.dumps(delta, default=str))
        if self._name in ("vctr.group", "vctr.member"):
            rows = self.member_ids if self._name == "vctr.group" else self
            rows._sync_roles()

    @api.model_create_multi
    def create(self, vals_list):
        self._guard()
        records = super().create(vals_list)
        records._changed()
        return records

    def write(self, vals):
        self._guard()
        if self._name == "vctr.flow" and ({"enabled", "event"} & vals.keys()):
            for flow in self.filtered("enabled"):
                events = [k for k, name in TRANSACTIONS[flow.module]] if flow.event == "default" else [flow.event]
                if self.env["vctr.case"].sudo().search_count([("state", "=", "pending"),
                        ("company_id", "=", flow.company_id.id), ("event", "in", events)]):
                    raise ValidationError("Resolve outstanding approvals before changing this workflow.")
        if any(k in vals for k in ("company_id", "module", "group_id", "employee_id")):
            raise ValidationError("Deactivate this entry and create a new one to change its identity.")
        before = self._snapshot()
        result = super().write(vals)
        self._changed(before)
        return result


class Permissions(models.AbstractModel):
    _name = "vctr.permissions"
    _inherit = "vctr.setting"
    _description = "Application permissions"

    role = fields.Selection([("existing", "Keep Odoo role")] + [(k, k.title()) for k in
        ("none", "viewer", "user", "supervisor", "approver", "manager")], required=True, default="existing")
    view_ok = fields.Boolean("View", default=True)
    create_ok = fields.Boolean("Create", default=True)
    edit_ok = fields.Boolean("Edit", default=True)
    delete_ok = fields.Boolean("Delete", default=True)
    export_ok = fields.Boolean("Export", default=True)
    approve_ok = fields.Boolean("Approve", default=True)
    scope = fields.Selection([("own", "Own"), ("team", "Team"), ("all", "All permitted")],
                             default="all", required=True)
    amount = fields.Monetary("Limit")

    def _check_role(self, module):
        if self.role not in ("existing", "none"):
            xid = ROLES[module].get(self.role)
            if not xid or not self.env.ref(xid, raise_if_not_found=False):
                raise ValidationError("Select an installed role for this application: " + ", ".join(ROLES[module]))
        if self.mode == "limited" and (self.amount <= 0 or not isfinite(self.amount)):
            raise ValidationError("Enter a positive approval limit.")


class Group(models.Model):
    _name = "vctr.group"
    _inherit = "vctr.permissions"
    _description = "Approval group"
    _order = "priority,id"

    name = fields.Char(required=True)
    module = fields.Selection(MODULES, required=True)
    priority = fields.Integer(default=10, help="Smaller numbers win. Oldest group wins a tie.")
    method = fields.Selection(METHODS, default="any", required=True)
    mode = fields.Selection(LIMITS, required=True, default="limited")
    self_ok = fields.Boolean("Allow self-approval")
    reminder = fields.Integer("Remind every (hours)", required=True, default=24)
    escalation = fields.Selection([("block", "Block"), ("group", "Higher group"),
                                   ("manager", "Designated manager")], required=True, default="block")
    higher_id = fields.Many2one("vctr.group", check_company=True)
    manager_id = fields.Many2one("hr.employee", check_company=True)
    member_ids = fields.One2many("vctr.member", "group_id")
    flow_ids = fields.One2many("vctr.flow", "group_id")

    @api.constrains("role", "module", "mode", "amount", "reminder", "escalation", "higher_id", "manager_id")
    def _validate(self):
        for g in self:
            g._check_role(g.module)
            if g.reminder < 1:
                raise ValidationError("The reminder interval must be at least one hour.")
            if g.escalation == "manager" and not g.manager_id.user_id:
                raise ValidationError("Choose a manager with a linked account.")
            seen = set()
            node = g
            while node.escalation == "group":
                if node.id in seen or not node.higher_id or node.higher_id.module != g.module:
                    raise ValidationError("Choose a higher group in this application without creating a loop.")
                seen.add(node.id)
                node = node.higher_id


class Member(models.Model):
    _name = "vctr.member"
    _inherit = "vctr.permissions"
    _description = "Group membership"
    _order = "sequence,id"
    _rec_name = "employee_id"

    group_id = fields.Many2one("vctr.group", required=True, check_company=True)
    module = fields.Selection(related="group_id.module", store=True)
    employee_id = fields.Many2one("hr.employee", required=True, check_company=True, ondelete="restrict")
    user_id = fields.Many2one("res.users", readonly=True, required=True, ondelete="restrict")
    enabled = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    mode = fields.Selection([("default", "Group limit")] + LIMITS, default="default", required=True)
    self_rule = fields.Selection([("default", "Group"), ("yes", "Allow"), ("no", "Forbid")],
                                 required=True, default="default")
    custom = fields.Boolean("Override permissions")
    delegate_id = fields.Many2one("hr.employee", check_company=True)
    start = fields.Date()
    end = fields.Date()
    _unique = models.Constraint("UNIQUE(group_id,employee_id)", "Edit the existing membership.")

    @api.model_create_multi
    def create(self, vals_list):
        self._guard()
        for vals in vals_list:
            emp = self.env["hr.employee"].browse(vals.get("employee_id") or self.env.context.get("default_employee_id"))
            if not emp.user_id or emp.user_id.share or not emp.user_id.active or len(emp.user_id.company_ids) != 1:
                raise ValidationError("Use an active internal account assigned to this company only.")
            vals["user_id"] = emp.user_id.id
        return super().create(vals_list)

    def write(self, vals):
        if "user_id" in vals:
            raise AccessError("The linked account is fixed.")
        return super().write(vals)

    @api.constrains("group_id", "employee_id", "mode", "amount", "custom", "role", "delegate_id", "start", "end")
    def _validate(self):
        for m in self:
            if m.company_id != m.employee_id.company_id or m.company_id not in m.user_id.company_ids:
                raise ValidationError("Employee and membership companies must match.")
            m._check_role(m.group_id.module)
            if m.delegate_id and (m.delegate_id == m.employee_id or not m.start or not m.end or m.start > m.end
                                  or m.delegate_id not in m.group_id.member_ids.filtered("enabled").employee_id):
                raise ValidationError("Select another member and a valid inclusive delegation period.")

    def _winner(self, user, module):
        rows = self.sudo().search([("user_id", "=", user.id), ("module", "=", module), ("enabled", "=", True)])
        first = rows.sorted(key=lambda m: (not m.custom, m.group_id.priority, m.group_id.id))[:1]
        if first.custom:
            return first
        return self.env["vctr.grant"].sudo().search([
            ("user_id", "=", user.id), ("module", "=", module),
        ]).sorted(key=lambda g: (g.priority, g.profile_id.id))[:1] or first

    def _rights(self):
        return self if self.custom else self.group_id

    def _sync_roles(self):
        if self.env.context.get("_role_batch") is ROLE_BATCH:
            return
        self._sync_pairs({(m.user_id, m.module) for m in self})

    def _native_plan(self, user, selection):
        """Calculate the native groups for all modules together, including implied permissions."""
        auth = self.env["vctr.authority"].sudo()
        snapshots = self.env["vctr.baseline"].sudo()
        emp = user.sudo().with_company(user.company_id).employee_id
        assignment = auth._assignment(emp) if emp else auth.browse()
        target = user.sudo().group_ids
        changes = []
        for module, requested in sorted(selection.items()):
            base = snapshots.search([("user_id", "=", user.id), ("module", "=", module)], limit=1)
            if requested == "existing" and not base:
                continue
            if user._is_admin():
                raise ValidationError("Keep the existing role on administrator accounts.")
            if len(user.company_ids) != 1 or user.company_id not in self.env.companies:
                raise ValidationError("Use a dedicated account in the membership company.")
            managed = self.env["res.groups"].sudo()
            for xid in set(ROLES[module].values()):
                managed |= self.env.ref(xid, raise_if_not_found=False) or self.env["res.groups"]
            policy = auth._policy(assignment, module)
            native = policy.role if policy and (policy.kind == "override" or requested == "existing") else requested
            if native == "existing":
                wanted = base.group_ids
            elif native == "none":
                wanted = self.env["res.groups"]
            else:
                wanted = self.env.ref(ROLES[module][native])
            changes.append((module, requested, base, managed, wanted))
            target = (target - managed) | wanted
        for module, requested, base, managed, wanted in changes:
            if requested != "existing" and (target.all_implied_ids & managed) != (wanted.all_implied_ids & managed):
                raise ValidationError(f"Another role implies conflicting {module} permissions. Review the roles together.")
        return target, changes

    def _sync_pairs(self, pairs):
        for user in {u for u, module in pairs}:
            selection = {}
            for account, module in pairs:
                if user != account:
                    continue
                winner = self._winner(user, module)
                if winner and user._is_admin() and (winner._rights().scope != "all" or not winner._rights().view_ok):
                    raise ValidationError("Preserve Administrator visibility.")
                selection[module] = winner._rights().role if winner else "existing"
            target, changes = self._native_plan(user, selection)
            for module, requested, base, managed, wanted in changes:
                if requested == "existing":
                    base.unlink()
                elif not base:
                    self.env["vctr.baseline"].sudo().create(dict(user_id=user.id, module=module,
                        group_ids=[Command.set((user.group_ids & managed).ids)]))
            if target != user.group_ids:
                user.sudo().write({"group_ids": [Command.set(target.ids)]})
                if user.sudo().all_group_ids != target.all_implied_ids:
                    raise ValidationError("Odoo resolved different permissions. Review the access configuration.")
        self.env["hr.employee"].invalidate_model(["vctr_matrix"])


class Baseline(models.Model):
    _name = "vctr.baseline"
    _description = "Original application groups"

    user_id = fields.Many2one("res.users", required=True)
    module = fields.Selection(MODULES, required=True)
    group_ids = fields.Many2many("res.groups")
    _unique = models.Constraint("UNIQUE(user_id,module)", "One baseline per account and application.")


class Flow(models.Model):
    _name = "vctr.flow"
    _inherit = "vctr.setting"
    _description = "Approval workflow"

    group_id = fields.Many2one("vctr.group", required=True, check_company=True)
    module = fields.Selection(related="group_id.module", store=True)
    event = fields.Selection([("default", "Application default")] + EVENTS, default="default", required=True)
    enabled = fields.Boolean(default=False)
    _rec_name = "event"

    @api.constrains("event", "group_id", "enabled")
    def _validate(self):
        for f in self:
            if f.enabled and not f.group_id.member_ids.filtered("enabled"):
                raise ValidationError("Add active members before enabling this workflow.")
            if f.enabled and f.group_id.module == "stock" and "stock.picking" not in self.env:
                raise ValidationError("Install Inventory before enabling transfer approvals.")
            if f.event != "default" and MODULE[f.event] != f.group_id.module:
                raise ValidationError("Select an event belonging to the group's application.")
            if f.enabled and f._find(f.company_id, f.event, f.group_id.module, exact=True) - f:
                raise ValidationError("Disable the existing workflow for this event first.")

    def _find(self, company, event, module=None, exact=False):
        domain = [("company_id", "=", company.id), ("enabled", "=", True),
                  ("module", "=", module or MODULE[event])]
        found = self.sudo().search(domain + [("event", "=", event)])
        if not found and not exact and event not in ("discount", "cost", "cancel"):
            found = self.sudo().search(domain + [("event", "=", "default")])
        return found


class Employee(models.Model):
    _inherit = "hr.employee"

    access_memberships = fields.One2many("vctr.member", "employee_id", groups="base.group_system")
