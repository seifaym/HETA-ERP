from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestPeople(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="staff_people", groups="base.group_user")
        cls.emp = cls.env["hr.employee"].create(dict(name="Staff", user_id=cls.user.id,
            workforce="site", vctr_basic=3000, vctr_housing=800, insurance=200, budget_days=20, budget_hours=8))
        cls.admin = cls.env.ref("base.user_admin")

    def test_snapshot(self):
        project = self.env["project.project"].create({"name": "Fit out"})
        lines = self.env["vctr.labour"].with_context(default_project_id=project.id)
        staff = lines.create(dict(employee_id=self.emp.id, hours=4, rate=1))
        self.assertEqual(staff.total, 100)
        self.emp.vctr_basic = 4000
        self.assertEqual(staff.rate, 25)
        crew = lines.create(dict(supplier_id=self.env.company.partner_id.id, hours=8, workers=4, rate=15, stage="actual"))
        self.assertEqual(crew.total, 480)
        with self.assertRaises(AccessError):
            crew.with_user(self.user).read(["rate"])
        with self.assertRaises(ValidationError), self.cr.savepoint():
            lines.create(dict(employee_id=self.emp.id, hours=-1))

    def test_clearance(self):
        self.emp.action_start_clearance()
        self.emp.action_start_clearance()
        self.assertEqual(len(self.emp.vctr_tasks), 10)
        asset = self.env["vctr.task"].create(dict(employee_id=self.emp.id, name="Phone", phase="asset"))
        (self.emp.vctr_tasks - asset).write(dict(done=True))
        self.assertNotEqual(self.emp.clearance, "Cleared")
        asset.done = True
        self.assertEqual(self.emp.clearance, "Cleared")
        self.assertIn("Monthly staff cost", self.env.company.with_user(self.admin).people_summary)

    def test_documents(self):
        job = self.env["hr.job"].create(dict(name="Test engineer"))
        self.env["vctr.category"].create(dict(name="Engineer licence", job_ids=[Command.link(job.id)]))
        self.emp.job_id = job
        self.assertIn("Engineer licence", self.emp.vctr_missing)
        self.assertTrue(self.emp.people_history)

    def test_requests(self):
        request = self.env["vctr.service"].with_user(self.user).create(dict(name="Letter", kind="letter", state="approved"))
        self.assertEqual(request.state, "draft")
        with self.assertRaises(AccessError):
            request.state = "approved"
        with self.assertRaises(ValidationError):
            request.action_submit()
        reviewer = new_test_user(self.env, login="people_reviewer", groups="hr.group_hr_user")
        emp = self.env["hr.employee"].create(dict(name="Reviewer", user_id=reviewer.id))
        group = self.env["vctr.group"].with_user(self.admin).create(dict(name="HR managers", module="hr", mode="unlimited"))
        self.env["vctr.member"].with_user(self.admin).create(dict(group_id=group.id, employee_id=emp.id))
        self.env["vctr.flow"].with_user(self.admin).create(dict(group_id=group.id, event="people", enabled=True))
        case = self.env["vctr.case"].browse(request.action_submit()["res_id"])
        with self.assertRaises(AccessError):
            request.amount = 100
        case.with_user(reviewer).action_approve()
        self.assertEqual(request.state, "approved")

    def test_hr_visibility(self):
        hr = new_test_user(self.env, login="people_officer", groups="hr.group_hr_user")
        overview = self.env.ref("heta_people.overview").with_user(hr).run()
        self.assertEqual(overview["res_id"], self.env.company.id)
        self.assertNotIn("Monthly staff cost", self.env.company.with_user(hr).people_summary)
        with self.assertRaises(AccessError):
            self.emp.with_user(hr).read(["labour_rate"])

    def test_scan(self):
        from ..scan import suggestions
        values = suggestions("Passport No: AB12345\nDate of expiry 12/01/2030\nIssued: 31/02/2022")
        self.assertEqual(values["number"], "AB12345")
        self.assertEqual(str(values["expiry"]), "2030-01-12")
        self.assertNotIn("issued", values)
