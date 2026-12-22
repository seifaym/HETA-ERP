from datetime import timedelta
from odoo.exceptions import AccessError, ValidationError
from psycopg2.errors import CheckViolation

from odoo import fields
from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestPlanning(HttpCase):
    def setUp(self):
        super().setUp()
        self.owner = new_test_user(self.env, login="planner", groups="base.group_user")
        self.worker = new_test_user(self.env, login="worker", groups="base.group_user")
        employee = self.env["hr.employee"].create({"name": "Worker", "user_id": self.worker.id})
        self.task = self.env["vctr.planning.task"].with_user(self.owner).create({
            "name": "Inspection", "employee_id": employee.id,
            "start_date": "2026-12-18", "deadline": "2026-12-18",
        })

    def test_visibility(self):
        outsider = new_test_user(self.env, login="outsider", groups="base.group_user")
        self.assertFalse(self.task.with_user(outsider).search([("id", "=", self.task.id)]))
        self.task.with_user(self.worker).write({"state": "done"})
        self.assertEqual(self.task.state, "done")

    @mute_logger("odoo.sql_db")
    def test_invalid_deadline(self):
        with self.assertRaises(CheckViolation), self.cr.savepoint():
            self.task.write({"deadline": "2026-12-17"})
            self.task.flush_recordset()

    def test_chart(self):
        today = fields.Date.today()
        self.task.write({"start_date": today, "deadline": today})
        self.task.create({
            "name": "Follow-up", "employee_id": self.task.employee_id.id,
            "start_date": today, "deadline": today, "predecessor_id": self.task.id,
        })
        self.browser_js("/odoo/action-heta_planning.action", """
            (async () => {
                async function find(selector) {
                    for (let i = 0; i < 120; i++) {
                        const el = document.querySelector(selector);
                        if (el) return el;
                        await new Promise(resolve => setTimeout(resolve, 100));
                    }
                    throw new Error("Missing " + selector + document.body.innerText.slice(-400));
                }
                await find(".vp_summary b");
                if (!(await find(".vp_info small.text-truncate")).textContent.includes("Inspection")) {
                    throw new Error("Missing predecessor");
                }
                (await find(".vp_bar")).click();
                await find(".o_form_view .o_field_widget[name=deadline]");
                await find(".o_field_widget[name=predecessor_id] input");
                console.log("test successful");
            })();
        """, login="worker", timeout=45)

    def test_chain(self):
        today = fields.Date.context_today(self.task)
        def day(n):
            return today + timedelta(days=n)

        def schedule(name, parent, offset):
            return self.task.create({
                "name": name, "employee_id": self.task.employee_id.id,
                "start_date": day(offset), "deadline": day(offset + 2),
                "predecessor_id": parent.id,
            })

        first = schedule("First", self.task.browse(), 0)
        second = schedule("Second", first, 3)
        third = schedule("Third", second, 6)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            first.predecessor_id = third
        with self.assertRaises(ValidationError), self.cr.savepoint():
            second.state = "working"
        linked = self.env["project.task"].search([("planning_source_id", "=", second.id)])
        with self.assertRaises(ValidationError), self.cr.savepoint():
            linked.with_user(self.worker).write({"state": "1_done"})
        first.with_user(self.worker).state = "done"
        self.assertEqual((second.start_date, second.deadline), (day(1), day(3)))
        self.assertEqual((third.start_date, third.deadline), (day(4), day(6)))
        self.assertEqual(linked.date_deadline.date(), day(3))
        self.assertEqual(second.original_deadline, day(5))
        first.state = "working"
        self.assertEqual((second.start_date, second.deadline), (day(3), day(5)))
        self.assertEqual((third.start_date, third.deadline), (day(6), day(8)))
        self.assertEqual(linked.date_deadline.date(), day(5))
        self.assertFalse(first.completed_on)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            second.start_date = day(1)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            schedule("Invalid", first, 1)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            first.deadline = day(4)
        first.state = "done"
        self.assertEqual(second.start_date, day(1))
        self.assertEqual(first.dashboard()["early"], 1)

    def test_dashboard(self):
        today = fields.Date.context_today(self.task)
        for offset in (-1, 0, 1):
            date = today + timedelta(days=offset)
            self.task.create({"name": "Report", "employee_id": self.task.employee_id.id,
                              "start_date": date, "deadline": date, "state": "done"})
        yesterday = today - timedelta(days=1)
        self.task.write({"start_date": yesterday, "deadline": yesterday})
        self.assertEqual(self.task.dashboard(), dict(early=1, on_time=1, late=1, overdue=1))

    def test_dashboard_lists(self):
        today = fields.Date.context_today(self.task)
        self.task.write({"start_date": today, "deadline": today, "state": "done"})
        for offset, name in [(1, "Early delivery"), (-1, "Late delivery"), (-1, "Still open")]:
            date = today + timedelta(days=offset)
            self.task.create({"name": name, "employee_id": self.task.employee_id.id,
                              "start_date": date, "deadline": date,
                              "state": "planned" if name == "Still open" else "done"})
        self.browser_js("/odoo/action-heta_planning.action", """
            (async () => {
                async function find(selector) {
                    for (let i = 0; i < 100; i++) {
                        const el = document.querySelector(selector);
                        if (el) return el;
                        await new Promise(resolve => setTimeout(resolve, 80));
                    }
                    throw new Error(selector + document.body.innerText.slice(-450));
                }
                const names = ["Early delivery", "Inspection", "Late delivery", "Still open"];
                for (const [i, name] of names.entries()) {
                    const row = await find("button.vp_grid");
                    if (!row.innerText.includes("Still open") || document.querySelectorAll("button.vp_grid").length !== 1) {
                        throw new Error("Unexpected tasks on chart");
                    }
                    document.querySelectorAll(".vp_summary button")[i].click();
                    const result = await find(".o_data_row");
                    if (!result.innerText.includes(name) || document.querySelectorAll(".o_data_row").length !== 1) {
                        throw new Error("Wrong result for " + name + result.innerText);
                    }
                    if (i === 3) {
                        result.querySelector(".o_data_cell[name=name]").click();
                        await find(".o_form_view .o_field_widget[name=deadline]");
                    } else {
                        (await find(".breadcrumb-item a")).click();
                    }
                }
                console.log("test successful");
            })();
        """, login="worker", timeout=60)

    def test_old_reopened_schedule(self):
        from pathlib import Path
        from runpy import run_path

        self.task.write({"deadline": "2026-12-21"})
        child = self.task.create({
            "name": "Successor", "employee_id": self.task.employee_id.id,
            "start_date": "2026-12-22", "deadline": "2026-12-23",
            "predecessor_id": self.task.id,
        })
        self.env.flush_all()
        self.env.cr.execute("UPDATE vctr_planning_task SET advanced_days=3 WHERE id=%s",
                            (self.task.id,))
        self.env.cr.execute("""
            UPDATE vctr_planning_task SET start_date=start_date-3, deadline=deadline-3
            WHERE id=%s
        """, (child.id,))
        self.env.invalidate_all()
        migration = Path(__file__).parents[1] / "migrations/1.3/post-migrate.py"
        run_path(str(migration))["migrate"](self.env.cr, "1.2")
        self.assertEqual(str(child.start_date), "2026-12-22")
        self.assertEqual(str(child.deadline), "2026-12-23")
        self.assertEqual(self.task.advanced_days, 0)

    def test_select_dependency(self):
        self.task.deadline = "2026-12-25"
        draft = self.task.new({"start_date": "2026-12-19", "deadline": "2026-12-21",
                               "predecessor_id": self.task.id})
        draft._align_start()
        self.assertEqual(str(draft.start_date), "2026-12-25")
        self.assertEqual(str(draft.deadline), "2026-12-27")

    def test_delete_warning(self):
        admin = self.env.ref("base.user_admin")
        task = self.task.with_user(admin)
        with self.assertRaises(AccessError):
            self.task.action_request_delete()
        child = task.copy({"name": "Next", "predecessor_id": task.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            task.unlink()
        def request():
            action = task.action_request_delete()
            return task.env[action["res_model"]].browse(action["res_id"])
        wizard = request()
        self.assertIn("Next", wizard.message)
        self.assertTrue(task.exists())
        child.name = "Updated"
        with self.assertRaises(ValidationError):
            wizard.action_confirm()
        dates = child.start_date, child.deadline
        request().action_confirm()
        self.assertFalse(task.exists())
        self.assertFalse(child.predecessor_id)
        self.assertEqual((child.start_date, child.deadline), dates)

    def test_delete_completed_successor(self):
        task = self.task.with_user(self.env.ref("base.user_admin"))
        task.state = "done"
        child = task.copy({"name": "Completed", "predecessor_id": task.id,
                           "start_date": task.completed_on, "deadline": task.completed_on,
                           "state": "done"})
        action = child.action_request_delete()
        wizard = task.env[action["res_model"]].browse(action["res_id"])
        self.assertIn("Inspection", wizard.message)
        wizard.action_confirm()
        self.assertTrue(task.exists())
        self.assertFalse(child.exists())

    def test_delete_dialog(self):
        child = self.task.copy({"name": "Keep this task", "predecessor_id": self.task.id})
        self.browser_js("/odoo/action-heta_planning.action", """
            (async () => {
                async function find(selector) {
                    for (let i = 0; i < 100; i++) {
                        const el = document.querySelector(selector);
                        if (el) return el;
                        await new Promise(resolve => setTimeout(resolve, 80));
                    }
                    throw new Error(selector + document.body.innerText.slice(-450));
                }
                (await find("button.vp_grid")).click();
                (await find("button[name=action_request_delete]")).click();
                const warning = await find(".modal [name=message]");
                if (!warning.textContent.includes("Keep this task")) throw new Error("Missing warning");
                (await find(".modal button[name=action_confirm]")).click();
                const row = await find("button.vp_grid");
                if (!row.innerText.includes("Keep this task")) throw new Error("Wrong task");
                console.log("test successful");
            })();
        """, login="admin", timeout=45)
        self.assertFalse(self.task.exists())
        self.assertTrue(child.exists())

    def test_assignment_todo(self):
        todos = self.env["project.task"]
        domain = [("planning_source_id", "=", self.task.id)]
        todo = todos.search(domain)
        self.assertEqual(todo.user_ids, self.worker)
        self.assertFalse(todo.project_id)
        self.assertEqual(todo.date_deadline.date(), self.task.deadline)
        self.task.write({"name": "Updated", "deadline": "2026-12-22"})
        self.assertEqual(todos.search(domain), todo)
        self.assertEqual(todo.name, "Updated")
        self.assertEqual(todo.date_deadline.date(), self.task.deadline)
        mine = todo.with_user(self.worker)
        mine.write({"state": "1_done"})
        self.assertEqual(self.task.state, "done")
        mine.write({"state": "01_in_progress"})
        self.assertEqual(self.task.state, "planned")
        self.task.write({"state": "done"})
        self.assertEqual(todo.state, "1_done")
        self.task.write({"state": "planned"})
        other = self.env["hr.employee"].create({"name": "Other", "user_id": self.owner.id})
        self.task.write({"employee_id": other.id})
        self.assertFalse(todo.active)
        self.assertFalse(todo.planning_source_id)
        self.assertEqual(todos.search(domain).user_ids, self.owner)
        self.task.sudo().unlink()
        self.assertFalse(todos.search(domain))

    def test_employee_without_login(self):
        employee = self.env["hr.employee"].create({"name": "New starter"})
        self.task.write({"employee_id": employee.id})
        domain = [("planning_source_id", "=", self.task.id)]
        todos = self.env["project.task"]
        self.assertFalse(todos.search(domain))
        employee.user_id = self.owner
        self.assertEqual(todos.search(domain).user_ids, self.owner)

    def test_return_assignment(self):
        todo = self.env["project.task"].search([("planning_source_id", "=", self.task.id)])
        mine = todo.with_user(self.worker)
        mine.write({"state": "1_done"})
        messages = self.env["mail.message"].sudo()
        domain = [("model", "=", self.task._name), ("res_id", "=", self.task.id),
                  ("message_type", "=", "user_notification")]
        self.assertEqual(messages.search(domain).partner_ids, self.owner.partner_id)
        self.assertTrue(self.task.can_return)
        self.assertFalse(self.task.with_user(self.worker).can_return)
        wizard = self.env["vctr.planning.return"]
        vals = {"task_id": self.task.id, "reason": "Attach the inspection photos."}
        with self.assertRaises(ValidationError), self.cr.savepoint():
            wizard.with_user(self.worker).create(vals).action_return()
        wizard.with_user(self.owner).create(vals).action_return()
        self.assertEqual(todo.state, "01_in_progress")
        self.assertFalse(self.task.completed_on)
        feedback = messages.search([("model", "=", "project.task"), ("res_id", "=", todo.id),
                                    ("body", "ilike", "inspection photos")])
        self.assertEqual(feedback.partner_ids, self.worker.partner_id)
        mine.write({"state": "1_done"})
        self.assertEqual(messages.search_count(domain), 2)

    def test_reassignment_reviewer(self):
        employee = self.env["hr.employee"].create({"name": "Planner", "user_id": self.owner.id})
        reviewer = self.task.with_user(self.worker)
        reviewer.write({"employee_id": employee.id})
        self.task.write({"state": "done"})
        reviewer.check_access("write")
        self.assertTrue(reviewer.can_return)
        self.assertFalse(self.task.can_return)
        message = self.env["mail.message"].sudo().search([
            ("model", "=", self.task._name), ("res_id", "=", self.task.id),
            ("message_type", "=", "user_notification"),
        ])
        self.assertEqual(message.notification_ids.res_partner_id, self.worker.partner_id)
