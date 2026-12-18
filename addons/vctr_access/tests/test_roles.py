from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, HttpCase, TransactionCase, tagged, new_test_user


@tagged("post_install", "-at_install")
class TestRoles(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.env = cls.env(user=cls.admin.id, su=False)
        cls.roles = cls.env["vctr.role"]
        cls.group = cls.env["vctr.group"].create(dict(name="Sales board", module="sale", amount=300))
        cls.staff = []
        for login in ("director_1", "director_2"):
            user = new_test_user(cls.env(su=True), login=login, groups="base.group_user")
            cls.staff.append(cls.env["hr.employee"].create(dict(name=login, user_id=user.id)))
        cls.emp, cls.other = cls.staff
        cls.user = cls.emp.user_id

    def role(self, name="Board", priority=10, **changes):
        data = dict(module="sale", role="manager", group_ids=[Command.link(self.group.id)],
                    mode="limited", amount=200, export_ok=False)
        data.update(changes)
        role = self.roles.create(dict(name=name, priority=priority, line_ids=[Command.create(data)]))
        self.preview(role).action_apply()
        return role

    def preview(self, source):
        return self.env["vctr.role.preview"].browse(source.action_preview()["res_id"])

    def edit(self, employee, roles):
        return self.preview(self.env["vctr.role.edit"].create(dict(
            employee_id=employee.id, role_ids=[Command.set(roles.ids)])))

    def test_assign_and_remove(self):
        role = self.role()
        preview = self.edit(self.emp, role)
        self.assertIn("Board", preview.summary)
        self.assertFalse(self.user.has_group("sales_team.group_sale_manager"))
        preview.action_apply()
        self.assertTrue(self.user.has_group("sales_team.group_sale_manager"))
        member = self.group.member_ids
        self.assertTrue(member.enabled)
        self.assertEqual(member.source_ids, role)
        self.assertEqual(member._effective_limit().amount, 200)
        with self.assertRaises(AccessError):
            self.env["sale.order"].with_user(self.user).export_data(["name"])
        with self.assertRaises(ValidationError):
            preview.action_apply()
        self.edit(self.emp, self.roles).action_apply()
        self.assertFalse(member.enabled)
        self.assertFalse(self.user.has_group("sales_team.group_sale_manager"))
        self.assertFalse(self.emp.assigned_roles)

    def test_priority_and_shared_group(self):
        board = self.role()
        seller = self.role("Secondary", priority=20, role="user", amount=50)
        self.edit(self.emp, board | seller).action_apply()
        member = self.group.member_ids
        self.assertEqual(member._effective_limit().amount, 200)
        self.edit(self.emp, seller).action_apply()
        self.assertTrue(member.enabled)
        self.assertEqual(member._effective_limit().amount, 50)
        self.assertTrue(self.user.has_group("sales_team.group_sale_salesman"))
        self.assertFalse(self.user.has_group("sales_team.group_sale_manager"))
        member.action_keep()
        self.edit(self.emp, self.roles).action_apply()
        self.assertTrue(member.enabled)
        self.assertEqual(member._effective_limit(), self.group)

    def test_publish_and_stale(self):
        role = self.role()
        for emp in self.staff:
            self.edit(emp, role).action_apply()
        role.line_ids.role = "user"
        p = self.preview(role)
        for emp in self.staff:
            self.assertIn(emp.name, p.summary)
            self.assertTrue(emp.user_id.has_group("sales_team.group_sale_manager"))
        role.line_ids.amount = 1000
        with self.assertRaises(ValidationError):
            p.action_apply()
        self.preview(role).action_apply()
        for emp in self.staff:
            self.assertFalse(emp.user_id.has_group("sales_team.group_sale_manager"))
            self.assertTrue(emp.user_id.has_group("sales_team.group_sale_salesman"))

    def test_individual(self):
        direct = self.env["vctr.member"].create(dict(employee_id=self.emp.id, group_id=self.group.id,
                                                     role="user", custom=True, mode="limited", amount=15))
        role = self.role()
        self.edit(self.emp, role).action_apply()
        self.assertEqual(direct._effective_limit().amount, 15)
        self.assertFalse(self.user.has_group("sales_team.group_sale_manager"))
        self.edit(self.emp, self.roles).action_apply()
        self.assertTrue(direct.enabled)
        self.assertTrue(self.user.has_group("sales_team.group_sale_salesman"))

    def test_admin_only(self):
        role = self.role()
        p = self.edit(self.emp, role)
        with self.assertRaises(AccessError):
            p.with_user(self.user).action_apply()
        with self.assertRaises(AccessError):
            role.write({"published": {}})
        with self.assertRaises(AccessError):
            p.write(dict(digest="bad"))
        with self.assertRaises(AccessError):
            role.with_user(self.user).action_preview()

    def test_matrix_form(self):
        with Form(self.roles) as form:
            form.name = "Operations"
            with form.line_ids.new() as line:
                line.module = "purchase"
                line.role = "user"
        role = form.record
        self.preview(role).action_apply()
        action = role.action_assign()
        with Form(self.env["vctr.role.edit"].with_context(action["context"])) as wizard:
            wizard.employee_id = self.emp
        self.preview(wizard.record).action_apply()
        self.assertTrue(self.user.has_group("purchase.group_purchase_user"))

    def test_multiple_modules_and_fill(self):
        role = self.roles.create(dict(name="Board Member"))
        role.action_fill()
        self.assertIn("sale", role.line_ids.mapped("module"))
        self.assertIn("purchase", role.line_ids.mapped("module"))
        role.line_ids.filtered(lambda l: l.module in ("sale", "purchase")).write({"role": "manager"})
        self.preview(role).action_apply()
        preview = self.edit(self.emp, role)
        self.assertIn("Gain Odoo", preview.summary)
        preview.action_apply()
        self.assertTrue(self.user.has_group("purchase.group_purchase_manager"))
        self.assertTrue(self.user.has_group("sales_team.group_sale_manager"))
        profile = self.emp.action_edit_roles()
        with Form(self.env["vctr.role.edit"].with_context(profile["context"])) as form:
            self.assertEqual(len(form.role_ids), 1)
            form.role_ids.clear()
        preview = self.preview(form.record)
        self.assertIn("Lose Odoo", preview.summary)
        preview.action_apply()
        self.assertFalse(self.user.has_group("purchase.group_purchase_manager"))

    def test_stale_preview_after_other_assignment(self):
        role = self.role()
        p = self.edit(self.emp, role)
        self.edit(self.emp, self.role("Additional", priority=5)).action_apply()
        with self.assertRaises(ValidationError):
            p.action_apply()


    def test_role_routes_real_quotation(self):
        board = self.role()
        self.edit(self.emp, board).action_apply()
        self.env["vctr.flow"].create(dict(group_id=self.group.id, event="quote", enabled=True))
        product = self.env["product.product"].create(dict(name="Review item", list_price=75))
        order = self.env["sale.order"].create(dict(
            currency_id=self.env.company.currency_id.id, partner_id=self.admin.partner_id.id,
            order_line=[Command.create(dict(product_id=product.id))]))
        order.action_request_quotation()
        case = self.env["vctr.case"]._latest(order, "quote")
        self.assertEqual(case.waiting_ids, self.user)
        case.with_user(self.user).action_approve()
        self.assertEqual(order.vctr_stage, "approved")
        self.edit(self.emp, self.roles).action_apply()
        self.assertFalse(self.group.member_ids.enabled)

    def test_position_override(self):
        hr = new_test_user(self.env(su=True), login="roles_hr", groups="hr.group_hr_user")
        job = self.env["hr.job"].create(dict(name="Commercial"))
        self.emp.job_id = job
        def approve(kind, **kw):
            proposal = self.env["vctr.authority"].with_user(hr).create(
                dict(kind=kind, employee_id=self.emp.id, **kw))
            proposal.with_user(self.admin).action_approve()
        approve("assignment", job_id=job.id, manager_id=self.emp.parent_id.id)
        self.edit(self.emp, self.role()).action_apply()
        approve("override", module="sale", role="user")
        self.assertFalse(self.user.has_group("sales_team.group_sale_manager"))
        approve("inherit", module="sale")
        self.assertTrue(self.user.has_group("sales_team.group_sale_manager"))


@tagged("post_install", "-at_install")
class TestRoleUI(HttpCase):
    def test_preview_publish(self):
        role = self.env["vctr.role"].with_user(self.env.ref("base.user_admin")).create(dict(
            name="Board", line_ids=[Command.create(dict(module="sale", role="manager"))]))
        action = self.env.ref("vctr_access.roles")
        self.browser_js(f"/odoo/action-{action.id}/{role.id}", """
            (async () => {
                async function waitFor(selector) {
                    for(let i=0; i<100; i++) {
                        const node = [...document.querySelectorAll(selector)].find(n => n.offsetWidth);
                        if(node) return node;
                        await new Promise(r=>setTimeout(r,100));
                    }
                    throw new Error(selector + document.body.innerText.slice(-650));
                }
                (await waitFor("button[name=action_preview]")).click();
                await waitFor(".modal [name=summary]");
                (await waitFor(".modal button[name=action_apply]")).click();
                await waitFor("button[name=action_assign]");
                console.log("test successful");
            })();
        """, login="admin")
