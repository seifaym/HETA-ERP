from datetime import datetime, time

import pytz

from odoo import SUPERUSER_ID, Command, api, fields, models
from odoo.exceptions import ValidationError


class PlanningTask(models.Model):
    _inherit = "vctr.planning.task"

    def _sync_todos(self):
        # Drop caller defaults before creating private tasks with elevated rights.
        todos = self.env["project.task"].sudo().with_context(
            {}, active_test=False, tracking_disable=True, mail_create_nosubscribe=True,
        )
        existing = {t.planning_source_id.id: t for t in todos.search([
            ("planning_source_id", "in", self.ids),
        ])}
        for source in self.sudo():
            user = source.employee_id.user_id
            todo = existing.get(source.id)
            eligible = user.active and not user.share and source.company_id in user.company_ids
            if todo and (not eligible or todo.user_ids != user or todo.company_id != source.company_id):
                # Never transfer personal notes or followers to another employee.
                todo.write({"active": False, "planning_source_id": False})
                todo.flush_recordset(["planning_source_id"])
                todo = False
            if not eligible or (not todo and source.state == "done"):
                continue
            zone = pytz.timezone(user.tz or "UTC")
            due = zone.localize(datetime.combine(source.deadline, time(23, 59)))
            vals = {
                "name": source.name,
                "date_deadline": due.astimezone(pytz.UTC).replace(tzinfo=None),
                "state": "1_done" if source.state == "done" else "01_in_progress",
            }
            if todo:
                todo.write({k: v for k, v in vals.items() if todo[k] != v})
            else:
                # Odoo adds the creator to private tasks unless created by the system.
                todos.with_user(SUPERUSER_ID).create(dict(vals, planning_source_id=source.id,
                                  company_id=source.company_id.id, project_id=False,
                                  user_ids=[Command.set(user.ids)]))

    def unlink(self):
        self.check_access("unlink")
        self.env["project.task"].sudo().with_context(active_test=False).search([
            ("planning_source_id", "in", self.ids),
        ]).write({"active": False, "planning_source_id": False})
        return super().unlink()


class ProjectTask(models.Model):
    _inherit = "project.task"

    planning_source_id = fields.Many2one(
        "vctr.planning.task", copy=False, readonly=True, groups="base.group_no_one",
        ondelete="restrict",
    )
    _unique_planning_source = models.Constraint(
        "UNIQUE(planning_source_id)", "A Planning assignment already has a to-do.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and (self.env.context.get("default_planning_source_id")
                                or any(v.get("planning_source_id") for v in vals_list)):
            raise ValidationError("Only Planning can link assignments.")
        return super().create(vals_list)

    def write(self, vals):
        if self.env.su:
            return super().write(vals)
        if "planning_source_id" in vals:
            raise ValidationError("Only Planning can link assignments.")
        managed = {"name", "date_deadline", "user_ids", "company_id", "project_id",
                   "parent_id", "active", "is_template"}
        if not (managed | {"state"}) & vals.keys():
            return super().write(vals)
        self.check_access("write")
        sources = self.sudo().planning_source_id
        if sources and (managed & vals.keys() or vals.get("state") == "1_canceled"):
            raise ValidationError("Ask your planner to change or cancel this assignment.")
        result = super().write(vals)
        if "state" in vals:
            for source in sources:
                if source.employee_id.user_id != self.env.user or source.company_id not in self.env.companies:
                    raise ValidationError("Only the assigned employee can complete this to-do.")
                done = vals["state"] == "1_done"
                if done != (source.state == "done"):
                    source.with_context({}, tz=self.env.user.tz).write({"state": "done" if done else "planned"})
        return result

    @api.ondelete(at_uninstall=False)
    def _protect_planning_todos(self):
        if not self.env.su and self.sudo().planning_source_id:
            raise ValidationError("Ask your planner to remove this assignment.")


class Employee(models.Model):
    _inherit = "hr.employee"

    def write(self, vals):
        result = super().write(vals)
        if "user_id" in vals:
            self.env["vctr.planning.task"].sudo().search([
                ("employee_id", "in", self.ids),
            ])._sync_todos()
        return result
