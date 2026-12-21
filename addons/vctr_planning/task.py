from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PlanningTask(models.Model):
    _name = "vctr.planning.task"
    _description = "Planning task"
    _order = "start_date, deadline, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    employee_id = fields.Many2one("hr.employee", required=True, check_company=True,
                                  ondelete="restrict", index=True)
    start_date = fields.Date(required=True, default=fields.Date.context_today)
    deadline = fields.Date(required=True)
    state = fields.Selection([
        ("planned", "Planned"), ("working", "In progress"),
        ("blocked", "Blocked"), ("done", "Done"),
    ], required=True, default="planned")
    notes = fields.Text()
    assigned_by_id = fields.Many2one("res.users", readonly=True, copy=False)
    can_return = fields.Boolean(compute="_compute_can_return")

    @api.depends_context("uid")
    @api.depends("assigned_by_id", "create_uid", "state")
    def _compute_can_return(self):
        for task in self:
            task.can_return = (task.state == "done" and
                               (task.assigned_by_id or task.create_uid) == self.env.user)

    def _notify_completion(self):
        self.ensure_one()
        manager = self.assigned_by_id or self.create_uid
        if manager.active and manager != self.env.user and self.company_id in manager.sudo().company_ids:
            self.env["mail.thread"].sudo().message_notify(
                model=self._name, res_id=self.id, partner_ids=manager.partner_id.ids,
                subject=f"Completed — {self.name}",
                body=f"{self.env.user.name} marked {self.name} done. "
                     "Open the assignment and choose Return for changes if anything is missing.",
            )

    _date_order = models.Constraint(
        "CHECK(deadline >= start_date)", "The deadline must be on or after the start date."
    )

    predecessor_id = fields.Many2one(
        "vctr.planning.task", string="Depends on", check_company=True,
        index=True, ondelete="restrict", copy=False,
    )
    original_deadline = fields.Date(readonly=True, copy=False)
    completed_on = fields.Date(readonly=True, copy=False)
    outcome = fields.Selection(
        [("early", "Finished early"), ("on_time", "On time"), ("late", "Finished late")],
        compute="_compute_outcome", store=True,
    )
    # Record the actual shift of each successor, including partial shifts.
    schedule_shifts = fields.Json(readonly=True, copy=False, groups="base.group_system")
    advanced_days = fields.Integer(readonly=True, copy=False)

    @api.depends("completed_on", "original_deadline", "deadline")
    def _compute_outcome(self):
        for task in self:
            due = task.original_deadline or task.deadline
            done = task.completed_on
            task.outcome = (False if not done else "early" if done < due else
                            "late" if done > due else "on_time")

    @api.constrains("predecessor_id", "state")
    def _validate_dependency(self):
        if self.sudo()._has_cycle("predecessor_id"):
            raise ValidationError("A task cannot depend on itself, even indirectly.")
        for task in self.sudo():
            if (task.predecessor_id and task.predecessor_id.state != "done"
                    and task.state in ("working", "done")):
                raise ValidationError("Finish the preceding task before starting this task.")

    @api.onchange("predecessor_id")
    def _align_start(self):
        parent = self.predecessor_id
        if parent:
            earliest = parent.completed_on or parent.deadline
            if not self.start_date or self.start_date < earliest:
                if self.deadline and self.start_date:
                    self.deadline = earliest + max(timedelta(), self.deadline - self.start_date)
                self.start_date = earliest

    def _check_schedule(self):
        for task in self.sudo():
            parent = task.predecessor_id
            if parent and task.start_date < (parent.completed_on or parent.deadline):
                raise ValidationError("A dependent task cannot start before its predecessor finishes.")

    def _check_inputs(self, vals):
        if {"assigned_by_id", "completed_on", "original_deadline", "advanced_days", "schedule_shifts", "outcome"} & vals.keys():
            raise ValidationError("Completion and scheduling history are managed automatically.")
        if vals.get("predecessor_id"):
            self.browse(vals["predecessor_id"]).check_access("read")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_inputs(vals)
            vals["assigned_by_id"] = self.env.uid
        tasks = super().create(vals_list)
        tasks._check_schedule()
        for task in tasks:
            super(PlanningTask, task).write({"original_deadline": task.deadline})
            if task.state == "done":
                task._finish()
        tasks._sync_todos()
        return tasks

    def write(self, vals):
        self._check_inputs(vals)
        finishing = self.filtered(lambda t: t.state != "done") if vals.get("state") == "done" else self.browse()
        reopening = self.filtered(lambda t: t.state == "done") if vals.get("state") and vals["state"] != "done" else self.browse()
        reassigned = self.browse()
        if "employee_id" in vals:
            reassigned = self.filtered(lambda task: task.employee_id.id != vals["employee_id"])
        if reassigned:
            super(PlanningTask, reassigned).write({"assigned_by_id": self.env.uid})
        result = super().write(vals)
        if reopening:
            for task in reopening:
                task._restore_schedule()
        for task in finishing:
            task._finish()
        if {"predecessor_id", "start_date"} & vals.keys():
            self._check_schedule()
        if "deadline" in vals:
            self.sudo().search([("predecessor_id", "in", self.ids),
                                ("state", "!=", "done")])._check_schedule()
        if {"name", "deadline", "employee_id", "company_id", "state"} & vals.keys():
            self._sync_todos()
        return result

    def _restore_schedule(self):
        shifts = self.sudo().schedule_shifts or {}
        super(PlanningTask, self.sudo()).write({
            "completed_on": False, "advanced_days": 0, "schedule_shifts": False,
        })
        # Traverse current links only. Detached tasks retain their own schedule.
        queue = [self.sudo()]
        seen = {self.id}
        while queue:
            parent = queue.pop()
            earliest = parent.completed_on or parent.deadline
            for child in self.sudo().search([("predecessor_id", "=", parent.id),
                                             ("company_id", "=", self.company_id.id)]):
                if child.id in seen:
                    continue
                seen.add(child.id)
                days = shifts.get(str(child.id), 0)
                if child.state != "done":
                    days = max(days, (earliest - child.start_date).days)
                if days:
                    delta = timedelta(days=days)
                    super(PlanningTask, child).write({
                        "start_date": child.start_date + delta,
                        "deadline": child.deadline + delta,
                    })
                    child._sync_todos()
                queue.append(child)

    def _finish(self):
        self._notify_completion()
        today = fields.Date.context_today(self)
        advance = max(0, (self.deadline - today).days)
        shifts = {}
        super(PlanningTask, self).write({
            "completed_on": today,
            "original_deadline": self.original_deadline or self.deadline,
            "advanced_days": advance,
        })
        if not advance:
            return
        # Successors may belong to different employees. Only move pending dates.
        queue = [(self.id, advance, today)]
        seen = {self.id}
        while queue:
            parent, days, earliest = queue.pop()
            children = self.sudo().search([
                ("predecessor_id", "=", parent), ("company_id", "=", self.company_id.id),
                ("state", "in", ["planned", "blocked"]),
            ])
            for child in children:
                shift = min(days, (child.start_date - earliest).days)
                if shift <= 0 or child.id in seen:
                    continue
                seen.add(child.id)
                shifts[str(child.id)] = shift
                delta = timedelta(days=shift)
                super(PlanningTask, child).write({
                    "original_deadline": child.original_deadline or child.deadline,
                    "start_date": child.start_date - delta,
                    "deadline": child.deadline - delta,
                })
                child._sync_todos()
                queue.append((child.id, shift, child.deadline))
        super(PlanningTask, self.sudo()).write({"schedule_shifts": shifts})

    @api.model
    def dashboard(self):
        counts = dict(self._read_group([("state", "=", "done")], ["outcome"], ["__count"]))
        return {
            "early": counts.get("early", 0),
            "on_time": counts.get("on_time", 0),
            "late": counts.get("late", 0),
            "overdue": self.search_count([
                ("state", "!=", "done"), ("deadline", "<", fields.Date.context_today(self)),
            ]),
        }

    def _delete_details(self):
        self.ensure_one()
        self.check_access("unlink")
        children = self.search([("predecessor_id", "=", self.id)], order="id")
        lines = [f'Delete "{self.name}" (#{self.id}) permanently?']
        if self.predecessor_id or children:
            lines.append("Warning: This task has dependencies.")
            if self.predecessor_id:
                parent = self.predecessor_id
                lines.append(f"Depends on: {parent.name} (#{parent.id})")
            if children:
                lines.append("These tasks will no longer depend on it:")
                lines.extend(f"• {child.name} (#{child.id})" for child in children)
            lines.append("Only this task will be deleted. Related tasks keep their current dates and status.")
        lines.append("This cannot be undone.")
        return children, "\n\n".join(lines)

    def action_request_delete(self):
        _, message = self._delete_details()
        wizard = self.env["vctr.planning.delete"].create({"task_id": self.id, "message": message})
        return {
            "type": "ir.actions.act_window", "name": "Confirm task deletion",
            "res_model": wizard._name, "res_id": wizard.id,
            "views": [(False, "form")], "target": "new",
        }

    @api.ondelete(at_uninstall=False)
    def _require_dependency_review(self):
        if self.predecessor_id or self.search_count([("predecessor_id", "in", self.ids)]):
            raise ValidationError("Open the task and choose Delete to review its dependencies first.")


class PlanningDelete(models.TransientModel):
    _name = "vctr.planning.delete"
    _description = "Confirm Planning task deletion"

    task_id = fields.Many2one("vctr.planning.task", required=True, readonly=True, ondelete="cascade")
    message = fields.Text(required=True, readonly=True)

    def action_confirm(self):
        self.ensure_one()
        self.check_access("read")
        task = self.task_id
        children, message = task._delete_details()
        if message != self.message:
            raise ValidationError("The task or its dependencies changed. Cancel and review deletion again.")
        if children:
            children.write({"predecessor_id": False})
        if task.predecessor_id:
            task.write({"predecessor_id": False})
        task.unlink()
        action = self.env["ir.actions.actions"]._for_xml_id("vctr_planning.action")
        action["target"] = "main"
        return action


class PlanningReturn(models.TransientModel):
    _name = "vctr.planning.return"
    _description = "Return assignment for changes"

    task_id = fields.Many2one("vctr.planning.task", required=True, readonly=True, ondelete="cascade")
    reason = fields.Text(required=True)

    def action_return(self):
        self.ensure_one()
        self.check_access("read")
        task = self.task_id
        task.check_access("write")
        if not task.can_return:
            raise ValidationError("Only the person who assigned this completed task can return it.")
        if not self.reason.strip():
            raise ValidationError("Explain what needs to change.")
        task.write({"state": "planned"})
        todo = self.env["project.task"].sudo().search([("planning_source_id", "=", task.id)])
        if not todo:
            raise ValidationError("Link an active internal login to this employee before returning the task.")
        todo.message_notify(
            partner_ids=todo.user_ids.partner_id.ids,
            subject=f"Returned for changes — {task.name}",
            body=f"{self.env.user.name} returned {task.name} for changes. {self.reason.strip()}",
        )
        return {"type": "ir.actions.act_window_close"}
