from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCurrency(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.env.company.write({"vctr_manager_id": cls.admin.id, "vctr_allow_self_approval": True})
        cls.Order = cls.env["sale.order"].with_user(cls.admin)
        cls.usd, cls.aed, cls.eur, cls.egp = (
            cls.env.ref(f"base.{code}") for code in ("USD", "AED", "EUR", "EGP")
        )
        cls.partner = cls.env["res.partner"].create({"name": "Customer"})
        cls.product = cls.env["product.product"].create({
            "name": "Service", "type": "service", "invoice_policy": "order",
            "list_price": 100, "standard_price": 25, "taxes_id": [],
        })
        cls.today = fields.Date.today()
        # Artificial rates only in the rolled-back test transaction.
        for currency, rate in ((cls.aed, 4), (cls.eur, 0.8), (cls.egp, 50)):
            cls.env["res.currency.rate"].create({
                "currency_id": currency.id, "name": cls.today - timedelta(days=2), "rate": rate,
            })

    def _quote(self, **line):
        return self.Order.create({
            "partner_id": self.partner.id,
            "order_line": [Command.create({"product_id": self.product.id, **line})],
        })

    def test_defaults_and_stock_prices(self):
        order = self._quote()
        self.assertEqual(order.currency_id, self.aed)
        self.assertEqual(order.amount_total, 400)
        for currency, amount in ((self.usd, 100), (self.eur, 80), (self.egp, 5000), (self.aed, 400)):
            order.currency_id = currency
            self.assertEqual(order.amount_total, amount)
            self.assertEqual(order.margin, amount * 0.75)
            self.assertEqual(order.order_line.currency_id, currency)
            html = order.env["ir.actions.report"]._render_qweb_html(
                "sale.action_report_saleorder", order.ids,
            )[0]
            self.assertIn(currency.name.encode(), html)
        self.assertEqual(self.env.company.currency_id, self.usd)

    def test_manual_pricing_and_tax(self):
        tax = self.env["account.tax"].create({"name": "Test 5%", "amount": 5})
        order = self._quote(price_unit=312.40, product_uom_qty=2, discount=10, tax_ids=[Command.set(tax.ids)])
        order.currency_id = self.usd
        self.assertAlmostEqual(order.order_line.price_unit, 78.10)
        self.assertEqual(order.order_line.discount, 10)
        self.assertAlmostEqual(order.amount_untaxed, 140.58)
        self.assertAlmostEqual(order.amount_tax, 7.03)
        self.assertAlmostEqual(order.amount_total, 147.61)
        self.assertAlmostEqual(order.margin, 90.58)

    def test_form_repeated_switches(self):
        form = Form(self.Order)
        form.partner_id = self.partner
        self.assertEqual(form.currency_id, self.aed)
        with form.order_line.new() as line:
            line.product_id = self.product
            line.price_unit = 240
        form.currency_id = self.usd
        self.assertAlmostEqual(form.order_line.edit(0).price_unit, 60)
        form.currency_id = self.eur
        self.assertAlmostEqual(form.order_line.edit(0).price_unit, 48)
        order = form.save()
        self.assertAlmostEqual(order.amount_total, 48)
        with Form(order) as saved:
            saved.currency_id = self.egp
            self.assertAlmostEqual(saved.order_line.edit(0).price_unit, 3000)
            saved.currency_id = self.usd
        self.assertAlmostEqual(order.amount_total, 60)

    def test_missing_or_future_rate(self):
        order = self.Order.create({"partner_id": self.partner.id, "currency_id": self.usd.id})
        order.date_order = fields.Datetime.now() - timedelta(days=10)
        order.write({"order_line": [Command.create({"product_id": self.product.id})]})
        with self.assertRaisesRegex(ValidationError, "AED"):
            order.currency_id = self.aed
        self.assertEqual(order.currency_id, self.usd)
        with self.assertRaises(ValidationError):
            self.Order.create({"partner_id": self.partner.id, "currency_id": self.env.ref("base.GBP").id})

    def test_latest_rate_on_quotation_date(self):
        self.env["res.currency.rate"].create({"currency_id": self.aed.id, "name": self.today, "rate": 3})
        order = self._quote()
        self.assertEqual(order.amount_total, 300)
        self.assertEqual(order.currency_rate, 3)
        self.assertEqual(order._get_product_catalog_default_prices(self.product)[self.product.id], 300)
        self.assertEqual(order.margin, 225)
        order.currency_id = self.usd
        self.assertEqual(order.amount_total, 100)

    def test_unconfigured_form(self):
        self.aed.rate_ids.unlink()
        form = Form(self.Order)
        form.partner_id = self.partner
        self.assertIn("AED", form.vctr_rate_warning)
        with self.assertRaisesRegex(ValidationError, "AED"):
            self._quote()
        form.currency_id = self.usd
        self.assertFalse(form.vctr_rate_warning)
        with form.order_line.new() as line:
            line.product_id = self.product
        self.assertEqual(form.save().amount_total, 100)

    def test_currency_rounding(self):
        order = self._quote(price_unit=9.99)
        order.currency_id = self.usd
        self.assertEqual(order.order_line.price_unit, 2.50)

    def test_lock_and_invoice(self):
        order = self._quote()
        order.action_request_quotation()
        with self.assertRaises(UserError):
            order.currency_id = self.eur
        order.action_approve_quotation()
        with self.assertRaises(UserError):
            order.currency_id = self.eur
        action = order.action_revise_quotation()
        wizard = order.env[action["res_model"]].browse(action["res_id"])
        wizard.note = "Change currency to EUR"
        wizard.action_return()
        order.currency_id = self.eur
        order.action_request_quotation()
        order.action_approve_quotation()
        order.vctr_po = "UE8="
        order.action_request_order()
        with self.assertRaises(UserError):
            order.currency_id = self.usd
        order.action_confirm()
        with self.assertRaises(UserError):
            order.currency_id = self.usd
        invoice = order._create_invoices()
        self.assertEqual(invoice.currency_id, self.eur)
        self.assertEqual(invoice.amount_total, 80)
        html = invoice.env["ir.actions.report"]._render_qweb_html("account.account_invoices", invoice.ids)[0]
        self.assertIn(b"EUR", html)
