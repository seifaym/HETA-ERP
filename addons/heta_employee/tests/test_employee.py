from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestEmployee(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.hr = new_test_user(cls.env, login="vctr_hr", groups="hr.group_hr_user")
        cls.md = new_test_user(cls.env, login="vctr_md", groups="heta_employee.group_director")
        cls.requests = cls.env["vctr.authority"].with_user(cls.hr)
        cls.staff = []
        parent = False
        for name in ("Head", "Lead", "Rep"):
            user = new_test_user(cls.env, login="vctr_" + name, groups="base.group_user")
            job = cls.env["hr.job"].create({"name": name})
            emp = cls.env["hr.employee"].create(dict(name=name, user_id=user.id, job_id=job.id, parent_id=parent))
            cls.staff.append(emp)
            cls.approve(kind="assignment", employee_id=emp.id, job_id=job.id, manager_id=parent)
            parent = emp.id
        cls.head, cls.lead, cls.rep = cls.staff
        cls.approve(kind="enable")

    @classmethod
    def approve(cls, **vals):
        request = cls.requests.create(vals)
        reviewer = cls.md if request.kind in ("depart", "enable", "disable") else cls.admin
        request.with_user(reviewer).action_approve()
        return request

    def test_admin_created_permission(self):
        request = self.requests.with_user(self.admin).create(dict(
            kind="override", employee_id=self.rep.id, module="sale", role="manager"))
        self.assertTrue(request.can_review)
        self.assertFalse(request.with_user(self.hr).can_review)
        request.action_approve()
        self.assertEqual(request.reviewer_id, request.create_uid)
        self.assertTrue(self.rep.user_id.has_group("sales_team.group_sale_manager"))
        switch = self.requests.with_user(self.admin).create(dict(kind="disable"))
        with self.assertRaises(AccessError):
            switch.action_approve()

    def test_documents(self):
        category = self.env.ref("heta_employee.category_0")
        category.required = True
        self.assertIn(category.name, self.rep.vctr_missing)
        doc = self.env["vctr.document"].with_user(self.hr).create(dict(
            employee_id=self.rep.id, category_id=category.id, expiry=fields.Date.today() + timedelta(days=7),
            files=[Command.create(dict(name="id.pdf", content="YWJj"))]))
        self.assertEqual(doc.status, "expiring")
        self.assertIn(doc, doc.search([("status", "=", "expiring")]))
        for user in (self.rep.user_id, self.lead.user_id):
            for record in (doc, doc.files):
                with self.assertRaises(AccessError):
                    record.with_user(user).read()
        self.assertTrue(doc.files.with_user(self.md).read(["content"]))
        doc.sudo()._remind()
        doc.sudo()._remind()
        self.assertEqual(len(doc.activity_ids.filtered(lambda a: a.user_id == self.hr)), 1)
        new = doc.browse(doc.action_renew()["res_id"])
        self.assertFalse(doc.active)
        self.assertEqual(new.previous_id, doc)
        self.assertEqual(new.status, "missing")

    def test_approval(self):
        proposal = self.requests.create(dict(kind="override", employee_id=self.rep.id, module="sale",
                                             role="user", state="approved"))
        self.assertEqual(proposal.state, "pending")
        with self.assertRaises(AccessError):
            proposal.action_approve()
        with self.assertRaises(AccessError):
            proposal.write({"state": "approved"})
        self.assertFalse(self.rep.user_id.has_group("sales_team.group_sale_salesman"))
        with self.assertRaises(AccessError):
            proposal.with_user(self.md).action_approve()
        proposal.with_user(self.admin).action_approve()
        self.assertTrue(self.rep.user_id.has_group("sales_team.group_sale_salesman"))
        reset = self.approve(kind="inherit", employee_id=self.rep.id, module="sale")
        self.assertEqual(reset.prior_id, proposal)
        self.assertFalse(self.rep.user_id.has_group("sales_team.group_sale_salesman"))

    def test_limits_and_sale(self):
        for emp, amount in [(self.lead, 100), (self.head, 500)]:
            self.approve(kind="template", job_id=emp.job_id.id, module="sale", role="approver",
                         mode="limit", amount=amount)
        user = self.rep.user_id
        self.approve(kind="template", job_id=self.rep.job_id.id, module="sale", role="user")
        for amount, expected in [(99, self.lead), (100, self.lead), (101, self.head), (501, False)]:
            route = self.requests._route(self.env.company, "sale", user, amount)
            self.assertEqual(route.id, expected and expected.user_id.id)
        order = self.env["sale.order"].with_user(user).create({
            "currency_id": self.env.company.currency_id.id,
            "partner_id": self.env["res.partner"].create({"name": "Customer"}).id,
            "order_line": [Command.create({"product_id": self.env["product.product"].create(
                {"name": "Equipment", "list_price": 125}).id})],
        })
        order.action_request_quotation()
        with self.assertRaises(AccessError):
            order.with_user(self.lead.user_id).action_approve_quotation()
        order.with_user(self.head.user_id).action_approve_quotation()
        self.assertEqual(order.vctr_stage, "approved")
        order.write({"vctr_po": "UE8=", "vctr_po_name": "PO.txt"})
        order.action_request_order()
        order.with_user(self.head.user_id).action_confirm()
        self.assertEqual(order.state, "sale")
        with self.assertRaises(AccessError):
            order.order_line.price_unit = 1000
        today = fields.Date.today()
        self.approve(kind="delegate", employee_id=self.lead.id, module="sale",
                     approver_id=self.head.id, start=today, end=today)
        self.assertEqual(self.requests._route(self.env.company, "sale", user, 50), self.head.user_id)

    def test_lifecycle(self):
        self.rep.action_vctr_checklist()
        self.rep.action_vctr_checklist()
        self.assertEqual(len(self.rep.vctr_tasks), 4)
        self.rep.write({"vctr_basic": 1000, "vctr_housing": 300})
        self.assertEqual(self.rep.vctr_total, 1300)
        account = self.rep.user_id
        self.approve(kind="depart", employee_id=self.rep.id, notes="Transferred duties",
                     departure=fields.Datetime.now())
        self.requests.sudo()._refresh()
        self.assertFalse(account.active)
        self.assertFalse(self.rep.active)

    def test_purchase(self):
        self.approve(kind="override", employee_id=self.rep.id, module="purchase", role="user")
        self.approve(kind="override", employee_id=self.lead.id, module="purchase", role="approver",
                     mode="unlimited")
        po = self.env["purchase.order"].with_user(self.rep.user_id).create({
            "partner_id": self.env["res.partner"].create({"name": "Vendor"}).id,
            "order_line": [Command.create({"product_id": self.env["product.product"].create(
                {"name": "Part"}).id, "product_qty": 1, "price_unit": 100})],
        })
        po.button_confirm()
        self.assertEqual(po.state, "to approve")
        with self.assertRaises(AccessError):
            po.write({"state": "purchase"})
        po.with_user(self.lead.user_id).button_approve()
        self.assertEqual(po.state, "purchase")
        with self.assertRaises(AccessError):
            po.order_line.price_unit = 1000

    def test_expense(self):
        self.approve(kind="override", employee_id=self.lead.id, module="expense", role="approver",
                     mode="unlimited")
        product = self.env["product.product"].create({
            "name": "Taxi", "type": "service", "can_be_expensed": True,
        })
        expense = self.env["hr.expense"].with_user(self.rep.user_id).create({
            "employee_id": self.rep.id, "product_id": product.id, "name": "Trip",
            "total_amount_currency": 50, "date": fields.Date.today(),
        })
        expense.action_submit()
        self.assertEqual(expense.manager_id, self.lead.user_id)
        with self.assertRaises(AccessError):
            expense.write({"approval_state": "approved"})
        self.assertTrue(expense.with_user(self.lead.user_id).can_approve)
        expense.with_user(self.lead.user_id).action_approve()
        self.assertEqual(expense.approval_state, "approved")

    def test_rejection_and_scope(self):
        proposal = self.requests.create(dict(kind="disable"))
        decision = proposal.with_user(self.md)
        with self.assertRaises(ValidationError):
            decision.action_reject()
        decision.rejection = "Keep routing"
        decision.action_reject()
        self.assertTrue(proposal._enabled(self.env.company))
        self.assertEqual(proposal.reviewer_id, self.md)
        other = self.env["res.company"].create({"name": "Second company"})
        emp = self.env["hr.employee"].create({"name": "Foreign", "company_id": other.id})
        doc = self.env["vctr.document"].create(dict(employee_id=emp.id,
                                                   category_id=self.env.ref("heta_employee.category_0").id))
        with self.assertRaises(AccessError):
            doc.with_user(self.hr).read(["number"])

    def test_proposal_form(self):
        from odoo.tests import Form
        form = Form(self.requests)
        form.employee_id = self.rep.with_user(self.hr)
        self.assertEqual(form.manager_id, self.lead)
        self.assertEqual(form.job_id, self.rep.job_id)
        self.assertEqual(form.save().state, "pending")
        employee = Form(self.rep.with_user(self.hr), view="hr.view_employee_form")
        self.assertIn("Lead", employee.vctr_matrix)

    def test_performance(self):
        review = self.env["vctr.review"].with_user(self.hr).create(dict(
            name="Q1", employee_id=self.rep.id, reviewer_id=self.lead.user_id.id))
        review.with_user(self.lead.user_id).rating = "4"
        with self.assertRaises(AccessError):
            review.with_user(self.rep.user_id).read(["rating"])
        with self.assertRaises(AccessError):
            review.with_user(self.lead.user_id).employee_id = self.head

    def test_handover(self):
        for emp in (self.head, self.lead):
            self.approve(kind="override", employee_id=emp.id, module="purchase", role="approver",
                         mode="unlimited")
        task = self.env["vctr.task"].create(dict(name="Receive stock", employee_id=self.rep.id,
                                                 owner_id=self.lead.user_id.id))
        self.assertEqual(task.with_user(self.lead.user_id).name, "Receive stock")
        with self.assertRaises(AccessError):
            task.with_user(self.rep.user_id).read(["name"])
        self.approve(kind="depart", employee_id=self.lead.id, approver_id=self.head.id,
                     notes="Transfer to head", departure=fields.Datetime.now())
        self.assertEqual(task.owner_id, self.head.user_id)
        self.assertEqual(self.requests._route(self.env.company, "purchase", self.rep.user_id, 5000),
                         self.head.user_id)

    def test_delegation_expiry_and_override(self):
        self.approve(kind="override", employee_id=self.lead.id, module="purchase", role="approver",
                     mode="limit", amount=100)
        self.approve(kind="override", employee_id=self.head.id, module="purchase", role="approver",
                     mode="unlimited")
        yesterday = fields.Date.today() - timedelta(days=1)
        self.approve(kind="delegate", employee_id=self.lead.id, module="purchase",
                     approver_id=self.head.id, start=yesterday, end=yesterday)
        route = self.requests._route
        self.assertEqual(route(self.env.company, "purchase", self.rep.user_id, 50), self.lead.user_id)
        self.approve(kind="override", employee_id=self.rep.id, module="purchase", role="user",
                     approver_id=self.head.id)
        self.assertEqual(route(self.env.company, "purchase", self.rep.user_id, 50), self.head.user_id)
        self.assertFalse(route(self.env.company, "purchase", self.head.user_id, 10))

    def test_stale_rule(self):
        rule = dict(kind="template", job_id=self.rep.job_id.id, module="sale", role="user")
        stale = self.requests.create(rule)
        self.approve(**rule)
        with self.assertRaises(ValidationError):
            stale.with_user(self.admin).action_approve()


@tagged("post_install", "-at_install")
class TestEmployeeUI(HttpCase):
    def test_employee_tabs(self):
        employee = self.env["hr.employee"].create({"name": "Profile check"})
        self.browser_js(f"/odoo/employees/{employee.id}", """
            (async () => {
                async function find(selector, text = "") {
                    for (let i = 0; i < 120; i++) {
                        const node = [...document.querySelectorAll(selector)].find(
                            el => el.offsetWidth && el.textContent.includes(text));
                        if (node) return node;
                        await new Promise(resolve => setTimeout(resolve, 100));
                    }
                    throw new Error("Missing " + selector + text + document.body.innerText.slice(-600));
                }
                for (const [name, field] of [
                    ["Documents", "vctr_documents"], ["Access & Authority", "vctr_matrix"],
                    ["Compensation", "vctr_total"], ["Lifecycle & Assets", "vctr_tasks"],
                    ["Performance", "vctr_reviews"]
                ]) {
                    (await find(".o_notebook .nav-link", name)).click();
                    await find(".o_field_widget[name=" + field + "]");
                }
                console.log("test successful");
            })();
        """, login="admin", timeout=90)
