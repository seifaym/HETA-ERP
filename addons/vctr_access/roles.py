import hashlib
import json

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .policy import LIMITS, MODULES, ROLE_BATCH, ROLES, admin

OPTIONS = ("role", "scope", "view_ok", "create_ok", "edit_ok", "delete_ok", "export_ok", "approve_ok",
           "mode", "amount")
CAPS = [("default", "Group limit")] + LIMITS


def check_admin(records):
    if not admin(records.env):
        raise AccessError("Only Administrator can manage roles.")
    records.check_access("read")
    records.env.companies.sudo().lock_for_update()


def values(row):
    return {k: row[k] for k in OPTIONS}


def describe(data):
    flags = [k[:-3].title() for k in OPTIONS if k.endswith("_ok") and data[k]]
    return f"{data['role']} / {data['scope']} · {', '.join(flags) or 'No permissions'}"


def cap(data):
    return f"{data['amount']:,.2f}" if data["mode"] == "limited" else dict(CAPS)[data["mode"]]


class Role(models.Model):
    _name = "vctr.role"
    _inherit = "vctr.setting"
    _description = "Access role"
    _order = "priority,id"

    name = fields.Char(required=True)
    priority = fields.Integer(default=10, required=True, help="The lowest number wins. Earlier roles break ties.")
    line_ids = fields.One2many("vctr.role.line", "profile_id", copy=True)
    published = fields.Json(readonly=True, copy=False)
    revision = fields.Integer(readonly=True, copy=False)
    status = fields.Selection([("draft", "Draft"), ("live", "Published"), ("modified", "Unpublished edits")],
                              compute="_status")
    employee_ids = fields.Many2many("hr.employee", compute="_employees")
    _unique = models.Constraint("UNIQUE(company_id,name)", "Use a unique role name in this company.")

    def _employees(self):
        for role in self:
            role.employee_ids = self.env["vctr.grant"].search([("profile_id", "in", role.ids)]).employee_id

    def _draft(self):
        self.ensure_one()
        return dict(priority=self.priority, modules={
            line.module: dict(values(line), groups=sorted(line.group_ids.ids)) for line in self.line_ids
        })

    @api.depends("priority", "published", "line_ids", "line_ids.group_ids", *["line_ids." + k for k in OPTIONS])
    def _status(self):
        for role in self:
            role.status = "draft" if not role.published else "live" if role._draft() == role.published else "modified"

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([dict(vals, published=False, revision=0) for vals in vals_list])

    def write(self, vals):
        if {"published", "revision"} & vals.keys():
            raise AccessError("Use Preview changes to publish a role.")
        return super().write(vals)

    def action_assign(self):
        self.ensure_one()
        check_admin(self)
        return dict(type="ir.actions.act_window", name="Assign published role", target="new",
                    res_model="vctr.role.edit", views=[(False, "form")],
                    context={"include_role_id": self.id})

    def action_fill(self):
        self.ensure_one()
        check_admin(self)
        existing = self.line_ids.mapped("module")
        self.write({"line_ids": [Command.create(dict(module=k, company_id=self.company_id.id))
                                 for k, label in MODULES if k not in existing and
                                 any(self.env.ref(xid, raise_if_not_found=False) for xid in ROLES[k].values())]})
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def _publish(self, definition):
        super().write({"published": definition, "revision": self.revision + 1})

    def action_preview(self):
        self.ensure_one()
        check_admin(self)
        return self.env["vctr.role.preview"]._prepare(profile=self)


class Line(models.Model):
    _name = "vctr.role.line"
    _inherit = "vctr.permissions"
    _description = "Draft role permissions"
    _rec_name = "module"

    profile_id = fields.Many2one("vctr.role", required=True, ondelete="cascade", check_company=True)
    module = fields.Selection(MODULES, required=True)
    mode = fields.Selection(CAPS, required=True, default="default")
    group_ids = fields.Many2many("vctr.group", check_company=True)
    _unique = models.Constraint("UNIQUE(profile_id,module)", "Use one row per application.")

    @api.constrains("group_ids", "module", "role", "amount", "mode")
    def _check_line(self):
        for line in self:
            line._check_role(line.module)
            if any(g.module != line.module for g in line.group_ids):
                raise ValidationError("Select approval groups for this application only.")

    def unlink(self):
        self._guard()
        for line in self:
            self.env["vctr.audit"]._log(line.company_id, "Removed draft row", json.dumps(line._snapshot(), default=str))
        return super().unlink()


class Grant(models.Model):
    _name = "vctr.grant"
    _inherit = "vctr.permissions"
    _description = "Applied role permission"
    _order = "priority,profile_id,id"
    _rec_name = "profile_id"

    profile_id = fields.Many2one("vctr.role", required=True, ondelete="restrict", check_company=True)
    priority = fields.Integer(required=True)
    employee_id = fields.Many2one("hr.employee", required=True, check_company=True, ondelete="restrict")
    user_id = fields.Many2one("res.users", required=True, ondelete="restrict", index=True)
    module = fields.Selection(MODULES, required=True)
    mode = fields.Selection(CAPS, required=True)
    group_ids = fields.Many2many("vctr.group", check_company=True)
    _unique = models.Constraint("UNIQUE(employee_id,profile_id,module)", "Duplicate role permission.")

    def _rights(self):
        return self

    def _guard(self):
        if not self.env.su or self.env.context.get("_role_batch") is not ROLE_BATCH:
            raise AccessError("Apply roles through a confirmed preview.")
        super()._guard()

    def unlink(self):
        self._guard()
        return super().unlink()


class Member(models.Model):
    _inherit = "vctr.member"

    role_only = fields.Boolean("Added by role", readonly=True, copy=False)
    source_ids = fields.Many2many("vctr.role", compute="_sources", string="Included by roles")

    def _sources(self):
        for row in self:
            row.source_ids = self.env["vctr.grant"].sudo().search([
                ("employee_id", "in", row.employee_id.ids), ("group_ids", "in", row.group_id.ids),
            ]).profile_id

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("_role_batch") is not ROLE_BATCH:
            vals_list = [dict(v, role_only=False) for v in vals_list]
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get("_role_batch") is not ROLE_BATCH:
            if "role_only" in vals:
                raise AccessError("Role membership is managed by the role preview.")
            if "enabled" in vals:
                vals = dict(vals, role_only=False)
        return super().write(vals)

    def action_keep(self):
        check_admin(self)
        super().write({"role_only": False})

    def _effective_limit(self):
        if self.mode != "default":
            return self
        grant = self.env["vctr.grant"].sudo().search([
            ("employee_id", "=", self.employee_id.id), ("group_ids", "in", self.group_id.ids),
        ]).sorted(key=lambda g: (g.priority, g.profile_id.id))[:1]
        return grant if grant and grant.mode != "default" else self.group_id


class Employee(models.Model):
    _inherit = "hr.employee"

    assigned_roles = fields.Many2many("vctr.role", compute="_assigned_roles", groups="base.group_system")

    def _assigned_roles(self):
        for employee in self:
            employee.assigned_roles = self.env["vctr.grant"].search([("employee_id", "in", employee.ids)]).profile_id

    def action_edit_roles(self):
        self.ensure_one()
        check_admin(self)
        return dict(type="ir.actions.act_window", name="Manage roles", target="new",
                    res_model="vctr.role.edit", views=[(False, "form")],
                    context={"default_employee_id": self.id, "default_role_ids": self.assigned_roles.ids})


class Edit(models.TransientModel):
    _name = "vctr.role.edit"
    _description = "Employee role selection"

    employee_id = fields.Many2one("hr.employee", required=True)
    role_ids = fields.Many2many("vctr.role")
    company_id = fields.Many2one(related="employee_id.company_id")

    @api.onchange("employee_id")
    def _existing(self):
        self.role_ids = self.employee_id.assigned_roles
        if self.env.context.get("include_role_id"):
            self.role_ids |= self.env["vctr.role"].browse(self.env.context["include_role_id"])

    def action_preview(self):
        self.ensure_one()
        check_admin(self)
        return self.env["vctr.role.preview"]._prepare(employee=self.employee_id, roles=self.role_ids)


class Preview(models.TransientModel):
    _name = "vctr.role.preview"
    _description = "Confirm role changes"

    profile_id = fields.Many2one("vctr.role", readonly=True)
    employee_id = fields.Many2one("hr.employee", readonly=True)
    role_ids = fields.Many2many("vctr.role", readonly=True)
    summary = fields.Text(readonly=True)
    digest = fields.Char(readonly=True)
    applied = fields.Boolean(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("_role_batch") is not ROLE_BATCH:
            raise AccessError("Generate a role preview first.")
        return super().create(vals_list)

    def write(self, vals):
        raise AccessError("Previews cannot be edited.")

    def _prepare(self, profile=None, employee=None, roles=None):
        preview = self.sudo().with_context(_role_batch=ROLE_BATCH).create({
            "profile_id": profile.id if profile else False, "employee_id": employee.id if employee else False,
            "role_ids": [Command.set(roles.ids if roles else [])], "applied": False,
        })
        summary, digest, _plans = self.browse(preview.id)._plan()
        super(Preview, preview).write(dict(summary=summary, digest=digest))
        return dict(type="ir.actions.act_window", name="Review access changes", target="new",
                    res_model=self._name, views=[(False, "form")], res_id=preview.id)

    def _describe(self, module, rules, members, override):
        """Resolve both sides of the preview without changing memberships or user groups."""
        rows = sorted([(d["priority"], rid, d["modules"][module]) for rid, d in rules.items()
                       if module in d["modules"]])
        links = {}
        for _, rid, row in rows:
            for gid in row["groups"]:
                links.setdefault(gid, row)
        active = {m.group_id.id: m for m in members
                  if (m.role_only and m.group_id.id in links) or (not m.role_only and m.enabled)}
        disabled = {m.group_id.id for m in members if not m.role_only and not m.enabled}
        groups = self.env["vctr.group"].browse(sorted((set(active) | set(links)) - disabled))
        groups = groups.sorted(key=lambda g: (g.priority, g.id))
        custom = next((active[g.id] for g in groups if g.id in active and active[g.id].custom), None)
        if custom:
            text = "Individual · " + describe(values(custom))
        elif rows:
            text = self.env["vctr.role"].browse(rows[0][1]).name + " · " + describe(rows[0][2])
        elif groups:
            text = groups[0].name + " · " + describe(values(groups[0]))
        else:
            text = "Underlying Odoo permissions"
        if override:
            text += f" · Native role override: {override.role}"
        for g in groups:
            m = active.get(g.id)
            limit = values(m) if m and m.mode != "default" else links.get(g.id)
            if not limit or limit["mode"] == "default":
                limit = values(g)
            label = "direct" if m and not m.role_only else "from role"
            text += f"\n      {g.name} ({label}) · {cap(limit)}"
        for group in self.env["vctr.group"].browse(sorted(set(links) & disabled)):
            text += f"\n      {group.name} · disabled individually"
        native = (custom.role if custom else rows[0][2]["role"] if rows else
                  groups[0].role if groups else "existing")
        return text, native

    def _plan(self):
        self.ensure_one()
        check_admin(self)
        role = self.profile_id
        if bool(role) == bool(self.employee_id):
            raise ValidationError("Choose a role update or employee assignment.")
        company = (role or self.employee_id).company_id
        if company not in self.env.companies:
            raise AccessError("Switch to the employee's company first.")
        inputs = []
        summary = []
        plans = []
        if role:
            draft = role._draft()
            if not draft["modules"]:
                raise ValidationError("Add at least one application to the role.")
            if draft == role.published:
                raise ValidationError("This role has no unpublished changes.")
            inputs.append((role.id, role.revision, draft, role.published))
            employees = role.employee_ids
            summary.append(f"Publish {role.name} · priority {role.priority} · {len(employees)} employees")
            for key, label in MODULES:
                old = (role.published or {}).get("modules", {}).get(key)
                new = draft["modules"].get(key)
                if old != new:
                    summary.append("\n" + label)
                    for prefix, row in (("Before", old), ("After", new)):
                        if row:
                            groups = self.env["vctr.group"].browse(row["groups"])
                            summary.append(f"  {prefix}: {describe(row)} · {cap(row)} · "
                                           f"{', '.join(groups.mapped('name')) or 'No approval groups'}")
                        else:
                            summary.append(f"  {prefix}: No rule")
        else:
            employees = self.employee_id
            if any(r.company_id != company or not r.published for r in self.role_ids):
                raise ValidationError("Choose published roles from the employee's company.")
        for emp in employees.sorted("id"):
            user = emp.user_id
            grants = self.env["vctr.grant"].search([("employee_id", "=", emp.id)])
            if (not user or user.share or user.company_ids != company or any(g.user_id != user for g in grants)):
                raise ValidationError(f"Review the linked single-company account for {emp.name}.")
            before = grants.profile_id
            after = before if role else self.role_ids
            if not role and before == after:
                raise ValidationError("Add or remove a role before previewing.")
            if (not user.active or not emp.active) and after:
                raise ValidationError(f"Remove assigned roles from inactive employee {emp.name} first.")
            old = {r.id: r.published for r in before}
            new = {r.id: draft if role and r == role else r.published for r in after}
            summary.append(f"\n{emp.name} · {user.login} · {company.currency_id.name}")
            for label, items in (("Before", before), ("After", after)):
                summary.append(f"{label}: {', '.join(items.sorted('id').mapped('name')) or 'No roles'}")
            inputs.append((emp.id, user.id, sorted(user.group_ids.ids), old, new))
            members = self.env["vctr.member"].search([("employee_id", "=", emp.id)])
            groups = members.group_id | self.env["vctr.group"].browse(sorted({
                group for rules in new.values() for line in rules["modules"].values() for group in line["groups"]
            }))
            if any(g.company_id != company for g in groups):
                raise ValidationError("Approval groups must belong to the same company.")
            inputs.extend([members._snapshot(), groups._snapshot()])
            auth = self.env["vctr.authority"]
            assignment = auth._assignment(emp)
            modules = {m for definition in [*old.values(), *new.values()] for m in definition["modules"]}
            selection = {}
            for key, label in MODULES:
                if key not in modules:
                    continue
                rows = members.filtered(lambda m: m.module == key)
                override = auth._policy(assignment, key).filtered(lambda r: r.kind == "override")
                left, _current = self._describe(key, old, rows, override)
                right, selection[key] = self._describe(key, new, rows, override)
                summary.append(f"{label} · unchanged: {left}" if left == right else
                               f"{label}\n  Before: {left}\n  After: {right}")
            target, _changes = members._native_plan(user, selection)
            inputs.append(sorted(target.ids))
            actual = user.sudo().all_group_ids
            for label, delta in (("Gain", target.all_implied_ids - actual), ("Lose", actual - target.all_implied_ids)):
                if delta:
                    summary.append(label + " Odoo permissions: " + ", ".join(sorted(delta.mapped("display_name"))))
            plans.append((emp, grants, members, new, modules))
        text = "\n".join(summary)
        digest = hashlib.sha256(json.dumps([inputs, text], sort_keys=True, default=str).encode()).hexdigest()
        return text, digest, plans

    def _apply_employee(self, emp, grants, members, new, modules):
        batch = self.env["vctr.grant"].sudo().with_context(_role_batch=ROLE_BATCH)
        grants.with_env(batch.env).unlink()
        links = set()
        records = []
        for rid, definition in new.items():
            for module, row in definition["modules"].items():
                links.update(row["groups"])
                records.append(dict({k: row[k] for k in OPTIONS}, employee_id=emp.id, user_id=emp.user_id.id,
                                    module=module, profile_id=rid, priority=definition["priority"],
                                    company_id=emp.company_id.id, group_ids=[Command.set(row["groups"])]))
        if records:
            batch.create(records)
        member = self.env["vctr.member"].with_context(_role_batch=ROLE_BATCH)
        for entry in members.filtered("role_only"):
            enabled = entry.group_id.id in links
            if entry.enabled != enabled:
                entry.with_env(member.env).write({"enabled": enabled})
        for gid in sorted(links - set(members.group_id.ids)):
            member.create(dict(employee_id=emp.id, company_id=emp.company_id.id, group_id=gid, role_only=True))
        self.env["vctr.member"]._sync_pairs({(emp.user_id, module) for module in modules})

    def action_apply(self):
        self.ensure_one()
        check_admin(self)
        self.lock_for_update()
        if self.applied:
            raise ValidationError("Already applied.")
        summary, digest, plans = self._plan()
        if self.digest != digest:
            raise ValidationError("Roles, permissions or members changed. Generate a fresh preview.")
        if self.profile_id:
            self.profile_id._publish(self.profile_id._draft())
        for plan in plans:
            self._apply_employee(*plan)
        self.env["hr.employee"].invalidate_model(["assigned_roles", "vctr_matrix"])
        self.env["vctr.role"].invalidate_model(["employee_ids"])
        self.env["vctr.member"].invalidate_model(["source_ids"])
        self.env["vctr.audit"]._log((self.profile_id or self.employee_id).company_id, "Role changes applied", summary)
        super(Preview, self.sudo()).write({"applied": True})
        return {"type": "ir.actions.client", "tag": "soft_reload"}


class Authority(models.Model):
    _inherit = "vctr.authority"

    def _apply(self):
        super()._apply()
        if self.kind not in ("override", "inherit", "assignment", "template"):
            return
        domain = [("company_id", "=", self.company_id.id)]
        if self.module:
            domain.append(("module", "=", self.module))
        if self.kind != "template":
            domain.append(("employee_id", "=", self.employee_id.id))
        grants = self.env["vctr.grant"].sudo().search(domain)
        pairs = {(g.user_id, g.module) for g in grants if g.employee_id.active and g.user_id.active}
        if pairs:
            self.env["vctr.member"]._sync_pairs(pairs)
