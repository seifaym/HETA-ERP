from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, new_test_user


class TestRequests(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = new_test_user(cls.env, login="pr_staff", groups="base.group_user,base.group_user_regular")
        cls.manager = new_test_user(cls.env, login="pr_manager", groups="purchase.group_purchase_manager")
        cls.product = cls.env["product.product"].create({"name": "Desk"})
        cls.vendors = cls.env["res.partner"].create([{"name": "Supplier A"}, {"name": "Supplier B"}])

    def request(self, user):
        return self.env["vctr.pr"].with_user(user).create({
            "needed": fields.Date.today(), "justification": "Office", "state": "approved",
            "line_ids": [Command.create({"product_id": self.product.id, "quantity": 2, "unit_cost": 50})],
        })

    def test_sourcing(self):
        req = self.request(self.employee)
        self.assertEqual(req.state, "draft")
        self.assertEqual(req.estimate, 100)
        req.action_submit()
        with self.assertRaises(UserError):
            req.line_ids.write({"quantity": 10})
        with self.assertRaises(AccessError):
            req.write({"state": "approved"})
        buyer = req.with_user(self.manager)
        buyer.action_approve()
        buyer.vendor_ids = self.vendors
        buyer.action_source()
        self.assertEqual(len(buyer.order_ids), 2)
        self.assertEqual(buyer.order_ids.order_line.mapped("product_qty"), [2, 2])
        self.assertEqual(set(buyer.action_compare()["domain"][0][2]), set(buyer.order_ids.ids))
        with self.assertRaises(UserError):
            buyer.action_source()
        self.assertGreaterEqual(self.env.ref("vctr_procurement.board").with_user(self.manager).quotes, 2)

    def test_self_approval_and_privacy(self):
        req = self.request(self.manager)
        req.action_submit()
        with self.assertRaises(AccessError):
            req.action_approve()
        with self.assertRaises(AccessError):
            req.with_user(self.employee).check_access("read")

    def test_return(self):
        req = self.request(self.employee)
        req.action_submit()
        req.with_user(self.manager).action_return()
        req.line_ids.quantity = 1
        req.action_cancel()
        self.assertEqual(req.state, "cancel")

    def test_order_confirmation(self):
        req = self.request(self.employee)
        req.action_submit()
        buyer = req.with_user(self.manager)
        buyer.action_approve()
        buyer.vendor_ids = self.vendors[:1]
        with self.assertRaises(AccessError):
            self.env["purchase.order"].with_user(self.manager).create({
                "partner_id": self.vendors[0].id, "vctr_pr_id": req.id,
            })
        buyer.action_source()
        order = buyer.order_ids
        self.assertEqual(order.state, "draft")
        self.assertEqual(order.origin, req.name)
        order.button_confirm()
        self.assertEqual(order.state, "purchase")
        self.assertEqual(req.order_status, "ordered")

    def test_employee_form(self):
        with Form(self.env["vctr.pr"].with_user(self.employee)) as form:
            form.needed = fields.Date.today()
            form.justification = "Replacement"
            with form.line_ids.new() as line:
                line.product_id = self.product
                line.unit_cost = 30
        req = form.save()
        self.assertEqual(req.estimate, 30)
        req.action_submit()

    def test_authority_routing(self):
        req = self.request(self.employee)
        authority = type(self.env["vctr.authority"])
        with patch.object(authority, "_enabled", return_value=True), patch.object(authority, "_route") as route:
            route.return_value = self.env["res.users"]
            with self.assertRaises(UserError):
                req.action_submit()
            self.assertEqual(req.state, "draft")
            route.return_value = self.manager
            req.action_submit()
            route.assert_called_with(req.company_id, "purchase", self.employee, 100)
            self.assertEqual(req.approver_id, self.manager)
            req.with_user(self.manager).action_approve()
            self.assertEqual(req.state, "approved")
