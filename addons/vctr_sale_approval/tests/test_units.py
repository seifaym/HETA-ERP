from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, HttpCase, TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestProductUnits(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.env.company.vctr_manager_id = cls.admin
        cls.manager = new_test_user(cls.env, login="catalog", groups="product.group_product_manager")
        cls.seller = new_test_user(cls.env, login="sales", groups="sales_team.group_sale_salesman")
        cls.Units = cls.env["uom.uom"].with_user(cls.manager)
        cls.unit = cls.Units.create({"name": "Site call", "vctr_allow_fractions": False})
        cls.other = cls.Units.create({"name": "Machine shift"})
        cls.product = cls.env["product.product"].with_user(cls.manager).create({
            "name": "Assessment", "type": "service", "invoice_policy": "order",
            "uom_id": cls.unit.id, "list_price": 120, "taxes_id": [],
        })
        cls.Order = cls.env["sale.order"].with_user(cls.seller)
        cls.partner = cls.env["res.partner"].create({"name": "Client"})
        cls.values = {"currency_id": cls.env.ref("base.USD").id, "partner_id": cls.partner.id}

    def _quote(self, qty=2, **extra):
        return self.Order.create({
            **self.values,
            "order_line": [Command.create({
                "product_id": self.product.id, "product_uom_qty": qty, **extra,
            })],
        })

    def test_management(self):
        menu = self.env.ref("vctr_sale_approval.menu_sales_units")
        for user in (self.admin, self.manager):
            self.assertIn(menu.id, menu.with_user(user)._visible_menu_ids())
        self.assertNotIn(menu.id, menu.with_user(self.seller)._visible_menu_ids())
        self.assertTrue(self.seller.has_group("uom.group_uom"))
        with Form(self.Units) as form:
            form.name = "Custom billing period"
            form.vctr_allow_fractions = False
        unit = form.record
        self.assertTrue(unit.active)
        self.assertFalse(unit.vctr_allow_fractions)
        unit.name = "Billing cycle"
        unit.action_archive()
        self.assertNotIn(unit, self.Units.search([]))
        with self.assertRaises(ValidationError):
            self.product.uom_id = unit
        unit.action_unarchive()
        self.product.uom_id = unit
        self.assertEqual(self._quote().order_line.vctr_unit_label, "Billing cycle")

    def test_permissions(self):
        with self.assertRaises(AccessError):
            self.Units.with_user(self.seller).create({"name": "Forbidden"})
        with self.assertRaises(AccessError):
            self.unit.with_user(self.seller).name = "Unauthorized"
        with self.assertRaises(AccessError):
            self.other.with_user(self.seller).action_archive()
        with self.assertRaises(AccessError):
            self.product.with_user(self.seller).uom_id = self.other
        order = self._quote(product_uom_id=self.other.id)
        self.assertEqual(order.order_line.product_uom_id, self.other)
        order.order_line.product_uom_id = self.unit
        self.other.action_archive()
        with self.assertRaises(ValidationError):
            self._quote(product_uom_id=self.other.id)
        with self.assertRaises(ValidationError):
            order.order_line.product_uom_id = self.other
        with self.assertRaises(UserError):
            order.order_line.vctr_whole_only = False

    def test_quantity_and_total(self):
        with self.assertRaises(ValidationError):
            self._quote(1.5)
        quote = self._quote()
        self.assertEqual(quote.amount_total, 240)
        self.assertEqual(quote.order_line.product_uom_id, self.unit)
        with self.assertRaises(ValidationError):
            quote.order_line.product_uom_qty = 2.25
        self.unit.vctr_allow_fractions = True
        self.assertEqual(self._quote(1.5).amount_total, 180)
        with self.assertRaises(ValidationError):
            quote.order_line.product_uom_qty = 1.5

    def test_form(self):
        template = self.product.product_tmpl_id
        with Form(template) as product_form:
            product_form.uom_id = self.other
        self.assertEqual(self.product.uom_id, self.other)
        with Form(template) as product_form:
            product_form.uom_id = self.unit
        view = etree.fromstring(self.Order.get_view(view_type="form")["arch"])
        self.assertTrue(view.xpath("//column[@name='sol_uom']/field[@name='vctr_unit_label']"))
        with Form(self.Order) as form:
            form.currency_id = self.env.ref("base.USD")
            form.partner_id = self.partner
            with form.order_line.new() as line:
                line.product_id = self.product
                self.assertEqual(line.vctr_unit_label, "Site call")
                line.product_uom_qty = 3
        self.assertEqual(form.record.order_line.product_uom_id, self.unit)
        self.assertEqual(form.record.amount_total, 360)

    def test_quote_line_editor(self):
        remarks = "Inspect motor\nBring tools & <gloves>"
        self.product.description_sale = "Assessment\nOn site"
        with Form(self.Order) as form:
            form.currency_id = self.env.ref("base.USD")
            form.partner_id = self.partner
            with form.order_line.new() as line:
                line.product_id = self.product
                self.assertEqual(line.product_uom_id, self.unit)
                self.assertEqual(line.vctr_description, "On site")
                line.price_unit = 12233
                line.vctr_remarks = remarks
                line.product_uom_id = self.other
                self.assertEqual(line.price_unit, 12233)
                line.product_uom_qty = 1.5
        order = form.record
        self.assertEqual(order.amount_total, 18349.5)
        self.assertEqual(order.order_line.vctr_remarks, remarks)
        self.assertEqual(order.order_line.vctr_unit_label, "Machine shift")
        self.assertEqual(self.product.uom_id, self.unit)
        with self.assertRaises(ValidationError):
            order.order_line.product_uom_id = self.unit
        with Form(order) as form:
            with form.order_line.edit(0) as line:
                line.product_uom_qty = 2
                line.product_uom_id = self.unit
                self.assertEqual(line.price_unit, 12233)
        self.assertEqual(order.amount_total, 24466)
        report = self.env["ir.actions.report"]._render_qweb_html(
            "sale.action_report_saleorder", order.ids,
        )[0]
        cell = etree.HTML(report).xpath("//td[@name='td_product_name']")[0]
        content = "".join(cell.itertext())
        self.assertEqual(content.count("Assessment"), 1)
        self.assertIn("On site", content)
        self.assertIn(remarks, content)
        portal = self.env["ir.ui.view"]._render_template(
            "sale.sale_order_portal_content", {"sale_order": order.sudo()},
        )
        self.assertEqual(str(portal).count("Bring tools &amp; &lt;gloves&gt;"), 2)

    def test_unit_does_not_reprice(self):
        pack = self.Units.create({
            "name": "Bundle", "relative_uom_id": self.unit.id, "relative_factor": 6,
        })
        order = self._quote(discount=10)
        line = order.order_line
        line.product_uom_id = pack
        self.assertEqual(line.price_unit, 120)
        self.assertEqual(order.amount_total, 216)
        line.product_uom_qty = 3
        self.assertEqual(line.price_unit, 120)
        self.assertEqual(self._quote(product_uom_id=pack.id).amount_total, 240)

    def test_line_approval_and_invoice(self):
        order = self._quote(vctr_remarks="First version")
        review = order.with_user(self.admin)
        line = order.order_line

        def check_locked():
            with self.assertRaises(UserError):
                line.vctr_remarks = "Unauthorized change"
            with self.assertRaises(UserError):
                line.product_uom_id = self.unit if line.product_uom_id == self.other else self.other

        order.action_request_quotation()
        check_locked()
        review.action_approve_quotation()
        check_locked()
        order.action_revise_quotation()
        self.assertFalse(order.vctr_quote_by)
        line.write({"product_uom_id": self.other.id, "vctr_remarks": "Revised terms"})
        order.action_request_quotation()
        review.action_approve_quotation()
        order.vctr_po = "UE8="
        order.action_request_order()
        check_locked()
        review.action_confirm()
        check_locked()
        self.assertEqual(line.vctr_remarks, "Revised terms")
        invoice = review._create_invoices()
        self.assertEqual(invoice.invoice_line_ids.product_uom_id, self.other)
        self.assertEqual(invoice.amount_total, order.amount_total)
        html = self.env["ir.actions.report"]._render_qweb_html("account.account_invoices", invoice.ids)[0]
        self.assertNotIn(b"Revised terms", html)

    def test_history_and_invoice(self):
        order = self._quote()
        order.action_request_quotation()
        review = order.with_user(self.admin)
        review.action_approve_quotation()
        self.unit.name = "Site attendance"
        self.product.uom_id = self.other
        self.assertEqual(order.order_line.product_uom_id, self.unit)
        self.assertEqual(order.order_line.vctr_unit_label, "Site call")
        self.assertEqual(self._quote(1.5).order_line.vctr_unit_label, "Machine shift")
        order.vctr_po = "UE8="
        order.action_request_order()
        review.action_confirm()
        invoice = review._create_invoices()
        line = invoice.invoice_line_ids
        self.assertEqual(line.product_uom_id, self.unit)
        self.assertEqual(line.vctr_unit_label, "Site call")
        with self.assertRaises(ValidationError):
            line.quantity = 0.5
        with self.assertRaises(ValidationError):
            line.product_uom_id = self.other
        for report, record in (("sale.action_report_saleorder", review), ("account.account_invoices", invoice)):
            html = record.env["ir.actions.report"]._render_qweb_html(report, record.ids)[0]
            self.assertIn(b"Site call", html)
            self.assertNotIn(b"Machine shift", html)
            self.assertNotIn(b"Site attendance", html)

    def test_in_use_unit(self):
        with self.assertRaises(UserError):
            self.unit.action_archive()
        with self.assertRaises(UserError):
            self.unit.unlink()
        quote = self._quote()
        self.product.uom_id = self.other
        self.unit.action_archive()
        with self.assertRaises(UserError):
            self.unit.unlink()
        self.assertEqual(quote.order_line.vctr_unit_label, "Site call")


@tagged("post_install", "-at_install")
class TestQuotationLineUI(HttpCase):
    def test_product_and_unit_dropdown(self):
        seller = new_test_user(self.env, login="quote_editor", groups="sales_team.group_sale_salesman")
        unit = self.env["uom.uom"].create({"name": "Site visit"})
        product = self.env["product.product"].create({"name": "Inspector", "type": "service"})
        order = self.env["sale.order"].with_user(seller).create({
            "partner_id": self.env.user.partner_id.id,
            "currency_id": self.env.ref("base.USD").id,
            "order_line": [Command.create({"product_id": product.id, "price_unit": 12233})],
        })
        self.browser_js(
            f"/odoo/sales/{order.id}",
            """
            (async () => {
                const waitFor = async (getValue) => {
                    for (let i = 0; i < 150; i++) {
                        const value = getValue();
                        if (value) return value;
                        await new Promise(resolve => setTimeout(resolve, 100));
                    }
                    throw new Error("Missing " + getValue + " in " + document.body.innerText.slice(-900));
                };
                const find = selector => document.querySelector(selector);
                const row = await waitFor(() => find(".o_sale_order_line_o2m tr.o_data_row"));
                if (row.innerText.split("Inspector").length !== 2) {
                    throw new Error("Expected one product name in " + row.innerText);
                }
                row.querySelector("td[name=vctr_remarks]").click();
                const notes = await waitFor(() => find("[name=vctr_remarks] textarea"));
                notes.value = "Mechanical inspection";
                notes.dispatchEvent(new Event("input", {bubbles: true}));
                const input = await waitFor(() => find("[name=product_uom_id] input"));
                input.focus();
                input.value = "Site visit";
                input.dispatchEvent(new Event("input", {bubbles: true}));
                const choice = await waitFor(() => [...document.querySelectorAll(".o-autocomplete--dropdown-item")]
                    .find(el => el.innerText.trim() === "Site visit"));
                choice.click();
                await waitFor(() => input.value === "Site visit" && !choice.isConnected);
                find(".o_form_button_save").click();
                await waitFor(() => {
                    const text = find("tr.o_data_row")?.innerText || "";
                    return text.includes("Site visit") && text.includes("Mechanical inspection");
                });
                console.log("test successful");
            })().catch(error => console.error(error.message));
            """,
            login=seller.login,
        )
        self.assertEqual(order.order_line.product_uom_id, unit)
        self.assertEqual(order.order_line.vctr_remarks, "Mechanical inspection")
        self.assertEqual(order.order_line.price_unit, 12233)
