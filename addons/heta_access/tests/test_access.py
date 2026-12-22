from odoo import Command, fields
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import new_test_user
from odoo.exceptions import AccessError, ValidationError


@tagged("post_install", "-at_install")
class TestGroups(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.groups = cls.env["vctr.group"].with_user(cls.admin)
        cls.cases = cls.env["vctr.case"]
        cls.emps = []
        for login in ("author", "first", "second"):
            user = new_test_user(cls.env, login="app_"+login, groups="sales_team.group_sale_salesman_all_leads,purchase.group_purchase_user,hr_expense.group_hr_expense_user")
            cls.emps.append(cls.env["hr.employee"].create(dict(name=login, user_id=user.id)))
        cls.rep, cls.first, cls.second = cls.emps
        cls.partner = cls.env["res.partner"].create({"name": "Test Client"})
        cls.product = cls.env["product.product"].create(dict(name="Service", list_price=150,
                                                             type="service", can_be_expensed=True))

    def group(self, method="any", module="sale", people=None, event="default", **kw):
        g = self.groups.create(dict(name="Managers", method=method, module=module, mode="unlimited", **kw))
        for emp in people or [self.first, self.second]:
            self.env["vctr.member"].with_user(self.admin).create(dict(group_id=g.id, employee_id=emp.id))
        if event:
            self.env["vctr.flow"].with_user(self.admin).create(dict(group_id=g.id, event=event, enabled=True))
        return g

    def order(self):
        doc = self.env["sale.order"].with_user(self.rep.user_id).create(dict(
            currency_id=self.env.company.currency_id.id, partner_id=self.partner.id,
            order_line=[Command.create({"product_id": self.product.id})]))
        doc.action_request_quotation()
        return doc, self.cases._latest(doc, "quote")

    def test_sequence_votes(self):
        self.group("sequence")
        doc, case = self.order()
        self.assertEqual(case.waiting_ids, self.first.user_id)
        with self.assertRaises(AccessError):
            case.with_user(self.second.user_id).action_approve()
        with self.assertRaises(AccessError):
            doc.with_user(self.first.user_id).action_approve_quotation()
        case.with_user(self.first.user_id).action_approve()
        self.assertEqual(doc.vctr_stage, "quote_review")
        case.with_user(self.second.user_id).action_approve()
        self.assertEqual(doc.vctr_stage, "approved")
        doc.write({"vctr_po": "UE8=", "vctr_po_name": "PO.txt"})
        doc.action_request_order()
        case = self.cases._latest(doc, "order")
        for e in (self.first, self.second):
            case.with_user(e.user_id).action_approve()
        self.assertEqual(doc.state, "sale")

    def test_all_and_return(self):
        self.group("all")
        doc, case = self.order()
        case.with_user(self.second.user_id).action_approve()
        self.assertEqual(case.waiting_ids, self.first.user_id)
        with self.assertRaises(ValidationError):
            case.with_user(self.first.user_id)._decide("returned", " ")
        case.with_user(self.first.user_id)._decide("returned", "Update price")
        self.assertEqual(doc.vctr_stage, "draft")
        doc.action_request_quotation()
        other = self.cases._latest(doc, "quote")
        self.assertNotEqual(other, case)
        other.with_user(self.first.user_id)._decide("rejected", "Not available")
        self.assertEqual(other.state, "rejected")
        self.assertIn("Not available", other.history)

    def test_limits_and_escalation(self):
        higher = self.group(people=[self.second], event=None)
        group = self.group(people=[self.first], escalation="group", higher_id=higher.id)
        group.member_ids.write(dict(mode="limited", amount=1))
        doc, case = self.order()
        self.assertTrue(case.escalated)
        self.assertEqual(case.waiting_ids, self.second.user_id)
        self.assertFalse(case.with_user(self.first.user_id).has_access("read"))
        case.with_user(self.second.user_id).action_approve()
        self.assertEqual(doc.vctr_stage, "approved")

    def test_self_and_reminder(self):
        g = self.group(people=[self.rep])
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.order()
        g.member_ids.self_rule = "yes"
        doc, case = self.order()
        case.next_reminder = fields.Datetime.now()
        self.cases._reminders()
        self.assertTrue(case.overdue)
        case.with_user(self.rep.user_id).action_approve()
        self.assertIn("self-approval", case.history)

    def test_access(self):
        g = self.group(people=[self.first], event=None, priority=20, export_ok=False, scope="own")
        user = self.first.user_id
        sales = self.env["sale.order"].with_user(user)
        with self.assertRaises(AccessError):
            sales.export_data(["name"])
        with self.assertRaises(AccessError):
            g.with_user(user).write({"role": "manager"})
        higher = self.group(people=[self.first], event=None, priority=1, create_ok=False)
        self.assertFalse(sales.has_access("create"))
        g.member_ids.write({"custom": True, "role": "manager"})
        self.assertTrue(user.has_group("sales_team.group_sale_manager"))
        self.assertTrue(sales.has_access("create"))
        g.member_ids.enabled = False
        self.assertFalse(user.has_group("sales_team.group_sale_manager"))
        self.assertFalse(sales.has_access("create"))
        higher.member_ids.enabled = False
        self.assertTrue(sales.has_access("create"))

    def test_purchase(self):
        self.group(module="purchase")
        po = self.env["purchase.order"].with_user(self.rep.user_id).create(dict(
            partner_id=self.partner.id, order_line=[Command.create(dict(product_id=self.product.id,
                                                                         price_unit=80, product_qty=1))]))
        po.button_confirm()
        self.assertEqual(po.state, "to approve")
        with self.assertRaises(AccessError):
            po.write({"state": "purchase"})
        case = self.cases._latest(po, "po")
        case.with_user(self.first.user_id).action_approve()
        self.assertEqual(po.state, "purchase")

    def test_expense(self):
        self.group(module="expense")
        doc = self.env["hr.expense"].with_user(self.rep.user_id).create(dict(
            name="Trip", employee_id=self.rep.id, product_id=self.product.id, total_amount_currency=50,
            date=fields.Date.today()))
        doc.action_submit()
        case = self.cases._latest(doc, "expense")
        case.with_user(self.second.user_id).action_approve()
        self.assertEqual(doc.approval_state, "approved")

    def test_crm(self):
        self.group(module="sale", event="won")
        lead = self.env["crm.lead"].with_user(self.rep.user_id).create(dict(name="CRM test", type="opportunity"))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            lead.action_set_won()
        case = self.cases.with_user(self.rep.user_id)._open(lead, "won")
        case.with_user(self.first.user_id).action_approve()
        lead.action_set_won()
        self.assertTrue(lead.stage_id.is_won)

    def test_project(self):
        g = self.group(module="project", role="manager")
        self.group(module="project", people=[self.rep], event=None, role="user")
        project = self.env["project.project"].create(dict(name="Delivery", privacy_visibility="employees"))
        task = self.env["project.task"].with_user(self.rep.user_id).create(dict(name="Signoff", project_id=project.id))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            task.state = "1_done"
        case = self.cases.with_user(self.rep.user_id)._open(task, "done")
        case.with_user(self.first.user_id).action_approve()
        task.state = "1_done"
        self.assertTrue(case.used)

    def test_employee(self):
        self.group(module="hr", role="user")
        doc = self.rep.with_user(self.admin)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            doc.action_archive()
        case = self.cases.with_user(self.admin)._open(doc, "archive")
        case.with_user(self.first.user_id).action_approve()
        doc.action_archive()
        self.assertFalse(doc.active)

    def test_leave(self):
        self.group(module="leave", role="manager")
        kind = self.env["hr.work.entry.type"].create(dict(
            name="Group leave", code="HETA", requires_allocation=False, request_unit="day",
            unit_of_measure="day", leave_validation_type="hr"))
        doc = self.env["hr.leave"].with_user(self.admin).create(dict(
            name="Leave", employee_id=self.rep.id, work_entry_type_id=kind.id,
            request_date_from="2027-03-08", request_date_to="2027-03-08"))
        case = self.cases.with_user(self.admin)._open(doc, "leave")
        case.with_user(self.first.user_id).action_approve()
        doc.action_approve()
        self.assertTrue(case.used)

    def test_journal(self):
        self.group(module="account", role="manager")
        accounts = self.env["account.account"].search([("account_type","in",["income","expense"])], limit=2)
        if len(accounts) < 2:
            accounts = self.env["account.account"].create([
                dict(name="Group revenue", code="790012", account_type="income"),
                dict(name="Group cost", code="690012", account_type="expense")])
        journal = self.env["account.journal"].create(dict(name="Entry review", code="GREV", type="general"))
        doc = self.env["account.move"].with_user(self.admin).create(dict(
            journal_id=journal.id, line_ids=[Command.create(dict(account_id=accounts[0].id,debit=30)),
                                            Command.create(dict(account_id=accounts[1].id,credit=30))]))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            doc.action_post()
        case = self.cases.with_user(self.admin)._open(doc, "journal")
        case.with_user(self.first.user_id).action_approve()
        doc.action_post()
        self.assertTrue(case.used)

    def test_delegation_and_override(self):
        g = self.group()
        g.member_ids[0].write(dict(delegate_id=self.second.id, start=fields.Date.today(), end=fields.Date.today()))
        doc, case = self.order()
        self.assertEqual(case.waiting_ids, self.second.user_id)
        specific = self.group(event="quote", people=[self.first])
        with self.assertRaises(ValidationError):
            case.with_user(self.second.user_id).action_approve()
        fresh = self.cases.with_user(self.rep.user_id)._open(doc, "quote")
        self.assertEqual(fresh.group_id, specific)
        self.assertEqual(case.state, "superseded")

    def test_routing_loop(self):
        g = self.group()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            g.write(dict(escalation="group", higher_id=g.id))

    def test_group_config_form(self):
        from odoo.tests import Form
        form = Form(self.groups)
        form.name = "Sales"
        form.module = "sale"
        form.amount = 50000
        g = form.save()
        with Form(g) as form:
            with form.member_ids.new() as member:
                member.employee_id = self.first.with_user(self.admin)
        self.assertEqual(g.member_ids.employee_id, self.first)
        with Form(g) as form:
            with form.flow_ids.new() as flow:
                flow.enabled = True
        self.assertTrue(g.flow_ids.enabled)

    def test_actions(self):
        self.group()
        order, case = self.order()
        reason = self.env["vctr.reason"].with_user(self.first.user_id).create(dict(
            case_id=case.id, decision="returned", reason="Correct product"))
        reason.action_apply()
        self.assertEqual(case.state, "returned")
        self.assertTrue(self.env["mail.mail"].search_count([("subject","ilike",case.name)]))


    def test_withdraw(self):
        self.group()
        order, case = self.order()
        with self.assertRaises(AccessError):
            case.with_user(self.first.user_id).action_withdraw()
        case.with_user(self.rep.user_id).action_withdraw()
        self.assertEqual(order.vctr_stage, "draft")
        self.assertEqual(case.state, "superseded")

    def test_payment(self):
        self.group(module="account", role="manager")
        bank = self.env["account.journal"].search([("type", "=", "bank")], limit=1)
        if not bank:
            bank = self.env["account.journal"].create(dict(name="Group bank", code="GBNK", type="bank"))
        payment = self.env["account.payment"].with_user(self.admin).create(dict(
            payment_type="inbound", partner_type="customer", partner_id=self.partner.id,
            amount=100, journal_id=bank.id))
        case = self.cases.with_user(self.admin)._open(payment, "payment")
        case.with_user(self.first.user_id).action_approve()
        payment.action_post()
        self.assertTrue(case.used)

    def test_discount(self):
        self.group()
        self.group(event="discount", people=[self.second])
        doc = self.env["sale.order"].with_user(self.rep.user_id).create(dict(
            currency_id=self.env.company.currency_id.id, partner_id=self.partner.id,
            order_line=[Command.create(dict(product_id=self.product.id, discount=20))]))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            doc.action_request_quotation()
        case = self.cases.with_user(self.rep.user_id)._open(doc, "discount")
        case.with_user(self.second.user_id).action_approve()
        doc.action_request_quotation()
        self.assertTrue(case.used)
        self.assertEqual(doc.vctr_stage, "quote_review")


@tagged("post_install", "-at_install")
class TestApprovalUI(HttpCase):
    def test_group_page(self):
        group = self.env["vctr.group"].with_user(self.env.ref("base.user_admin")).create(dict(
            name="Sales Managers", module="sale", method="sequence", amount=50000))
        action = self.env.ref("heta_access.groups")
        self.browser_js(f"/odoo/action-{action.id}/{group.id}", """
            (async () => {
                for (let i=0; i<100; ++i) {
                    if (document.querySelector('[name=member_ids] .o_field_x2many_list_row_add')) {
                        const tab = [...document.querySelectorAll('.o_notebook .nav-link')].find(
                            el => el.textContent.includes("Permissions"));
                        tab.click();
                        await new Promise(r=>setTimeout(r,250));
                        if (!document.querySelector('[name=approve_ok] input')) throw new Error('Missing checkboxes');
                        console.log("test successful");
                        return;
                    }
                    await new Promise(r=>setTimeout(r,100));
                }
                throw new Error(document.body.innerText.slice(-500));
            })();
        """, login="admin")
