import base64

from lxml import etree

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestApproval(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env.ref("base.user_admin")
        cls.env.company.vctr_manager_id = cls.manager
        cls.seller = new_test_user(cls.env, login="seller", groups="sales_team.group_sale_salesman")
        cls.product = cls.env["product.product"].create({"name": "Inspection", "list_price": 500})
        cls.order = cls.env["sale.order"].with_user(cls.seller).create({
            "partner_id": cls.env["res.partner"].create({"name": "Client"}).id,
            "currency_id": cls.env.ref("base.USD").id,
            "order_line": [
                Command.create({"display_type": "line_note", "name": "Notes"}),
                Command.create({"product_id": cls.product.id}),
            ],
        })
        cls.review = cls.order.with_user(cls.manager)

    def test_catalog(self):
        line = self.order.order_line[-1]
        with self.assertRaises(ValidationError):
            line.product_id = False
        with self.assertRaises(ValidationError):
            self.order.write({"order_line": [Command.create({
                "name": "Free text", "product_uom_id": self.product.uom_id.id,
            })]})
        self.product.sale_ok = False
        with self.assertRaises(ValidationError):
            self.order.action_request_quotation()

    def test_two_reviews(self):
        with self.assertRaises(UserError):
            self.order.action_quotation_send()
        with self.assertRaises(UserError):
            self.review.action_confirm()
        self.order.action_request_quotation()
        self.assertEqual(self.review.activity_ids.user_id, self.manager)
        with self.assertRaises(AccessError):
            self.order.action_approve_quotation()
        self.review.action_approve_quotation()
        self.assertTrue(self.order.action_quotation_send())
        self.order.action_quotation_sent()
        self.order.sudo()._validate_order()
        self.assertEqual(self.order.state, "sent")
        with self.assertRaises(UserError):
            self.order.action_request_order()
        self.order.write({"vctr_po": base64.b64encode(b"PO #42").decode(), "vctr_po_name": "po.txt"})
        with self.assertRaises(UserError):
            self.review.action_confirm()
        self.order.action_request_order()
        with self.assertRaises(AccessError):
            self.order.action_confirm()
        with self.assertRaises(UserError):
            self.order.vctr_po = False
        self.review.action_confirm()
        self.assertEqual(self.order.state, "sale")
        self.assertEqual(self.order.vctr_order_by, self.manager)
        self.assertFalse(self.review.activity_ids)
        self.assertFalse(self.review.copy().vctr_po)

    def _return_wizard(self):
        action = self.review.action_return_review()
        self.assertEqual(action["target"], "new")
        return self.review.env[action["res_model"]].browse(action["res_id"])

    def test_revisions(self):
        self.order.action_request_quotation()
        wizard = self._return_wizard()
        wizard.note = "Check the rate"
        wizard.action_return()
        self.assertEqual(self.order.vctr_return_note, wizard.note)
        self.assertEqual(self.order.activity_ids.user_id, self.seller)
        self.order.action_request_quotation()
        self.assertFalse(self.order.vctr_return_note)
        self.assertEqual(self.review.activity_ids.user_id, self.manager)
        self.review.action_approve_quotation()
        with self.assertRaises(UserError):
            self.order.order_line[-1].price_unit = 1
        with self.assertRaises(UserError):
            self.order.order_line[-1].unlink()
        with self.assertRaises(UserError):
            self.order.note = "New terms"
        self.order.vctr_po = base64.b64encode(b"PO").decode()
        self.order.action_request_order()
        wizard = self._return_wizard()
        wizard.note = "Please attach the signed PO"
        wizard.action_return()
        self.assertEqual(self.order.vctr_stage, "approved")
        self.assertEqual(self.order.vctr_quote_by, self.manager)
        self.assertEqual(self.order.activity_ids.user_id, self.seller)
        self.assertIn("PO returned", self.order.activity_ids.summary)
        self.assertEqual(self.order.vctr_return_note, wizard.note)
        self.order.vctr_po = base64.b64encode(b"Signed PO").decode()
        self.order.action_request_order()
        self.assertFalse(self.order.vctr_return_note)
        self.assertEqual(self.review.activity_ids.user_id, self.manager)
        self.order.action_revise_quotation()
        self.assertFalse(self.order.vctr_quote_by)
        self.order.order_line[-1].price_unit = 200

    def test_return_notification(self):
        self.seller.write({"email": False, "notification_type": "email"})
        self.order.action_request_quotation()
        self.order.message_subscribe(partner_ids=self.order.partner_id.ids)
        wizard = self._return_wizard()
        self.assertEqual(wizard.recipient_id, self.seller)
        self.assertEqual(self.order.vctr_stage, "quote_review")
        self.assertEqual(self.review.activity_ids.user_id, self.manager)
        wizard.note = "  Check margin\n<private> & pricing  "
        wizard.action_return()
        self.assertEqual(self.order.vctr_stage, "draft")
        self.assertEqual(self.order.vctr_return_note, wizard.note.strip())
        self.assertEqual(self.order.activity_ids.user_id, self.seller)
        self.assertIn("Check margin", self.order.activity_ids.note)
        message = self.review.message_ids.filtered(lambda m: "Check margin" in str(m.body))
        self.assertEqual(len(message), 1)
        self.assertEqual(message.subtype_id, self.env.ref("mail.mt_note"))
        self.assertIn("&lt;private&gt;", message.body)
        self.assertEqual(message.author_id, self.manager.partner_id)
        alert = message.sudo().notification_ids
        self.assertEqual(alert.res_partner_id, self.seller.partner_id)
        self.assertEqual(alert.notification_type, "inbox")
        self.assertFalse(alert.is_read)
        self.assertIn("Quotation returned", alert.mail_message_id.body)
        self.assertEqual(alert.mail_message_id.res_id, self.order.id)
        self.assertFalse(message.mail_ids)
        self.assertFalse(self.review.copy().vctr_return_note)
        report = self.env["ir.actions.report"]._render_qweb_html(
            "sale.action_report_saleorder", self.order.ids,
        )[0]
        self.assertNotIn(b"Check margin", report)
        portal = self.env["ir.ui.view"]._render_template(
            "sale.sale_order_portal_content", {"sale_order": self.order.sudo()},
        )
        self.assertNotIn("Check margin", str(portal))
        self.order.order_line[-1].price_unit = 750
        self.order.action_request_quotation()
        self.assertTrue(message.exists())
        self.assertFalse(self.order.vctr_return_note)
        self.assertEqual(len(self.review.activity_ids), 1)

    def test_return_authorization_and_stale_dialog(self):
        self.order.action_request_quotation()
        with self.assertRaises(AccessError):
            self.order.action_return_review()
        with self.assertRaises(AccessError):
            self.order.vctr_return_note = "Fake"
        wizard = self._return_wizard()
        wizard.note = "  \n "
        with self.assertRaises(UserError):
            wizard.action_return()
        self.assertEqual(self.order.vctr_stage, "quote_review")
        wizard.note = "Change the quantity"
        self.review.action_approve_quotation()
        with self.assertRaises(UserError):
            wizard.action_return()
        self.assertEqual(self.order.vctr_stage, "approved")
        action = self.review.action_revise_quotation()
        wizard = self.review.env[action["res_model"]].browse(action["res_id"])
        wizard.note = "Recheck the quantity"
        wizard.action_return()
        self.assertEqual(self.order.vctr_stage, "draft")
        self.assertFalse(self.order.vctr_quote_by)
        self.assertEqual(self.order.activity_ids.user_id, self.seller)
        with self.assertRaises(UserError):
            wizard.action_return()
        self.order.action_cancel()
        self.assertFalse(self.review.activity_ids)
        self.assertFalse(self.order.vctr_return_note)

    def test_manager_submits_for_salesperson(self):
        self.env.company.vctr_allow_self_approval = True
        self.review.action_request_quotation()
        wizard = self._return_wizard()
        self.assertEqual(wizard.recipient_id, self.seller)
        wizard.note = "Update pricing"
        wizard.action_return()
        self.assertEqual(self.order.activity_ids.user_id, self.seller)

    def test_direct_writes(self):
        with self.assertRaises(AccessError):
            self.order.vctr_stage = "approved"
        with self.assertRaises(UserError):
            self.order.state = "sale"
        with self.assertRaises(UserError):
            self.order.with_context(default_vctr_stage="confirmed").create({
                "partner_id": self.order.partner_id.id,
            })

    def test_self_approval_and_report(self):
        def report():
            return self.env["ir.actions.report"]._render_qweb_html(
                "sale.action_report_saleorder", self.order.ids,
            )[0]

        self.assertIn(b"DRAFT", report())
        with self.assertRaises(UserError):
            self.review.action_request_quotation()
        self.env.company.vctr_allow_self_approval = True
        self.review.action_request_quotation()
        self.assertIn(b"DRAFT", report())
        self.review.action_approve_quotation()
        self.assertNotIn(b"DRAFT", report())
        self.review.vctr_po = base64.b64encode(b"PO").decode()
        self.review.action_request_order()
        self.review.action_confirm()
        self.assertEqual(self.review.state, "sale")

    def test_manager_assignment(self):
        other = new_test_user(self.env, login="other", groups="sales_team.group_sale_manager")
        self.order.action_request_quotation()
        with self.assertRaises(AccessError):
            self.order.with_user(other).action_approve_quotation()
        with self.assertRaises(AccessError):
            self.env.company.with_user(self.seller).vctr_manager_id = other
        settings = self.env["res.config.settings"].with_user(self.manager)
        self.assertIn('vctr_manager_id', settings.get_view(view_type="form")["arch"])
        settings.create({"vctr_manager_id": other.id}).execute()
        self.assertEqual(self.env.company.vctr_manager_id, other)
        self.assertEqual(self.review.activity_ids.user_id, other)
        with self.assertRaises(AccessError):
            self.review.action_approve_quotation()
        self.order.with_user(other).action_approve_quotation()

    def test_cancel_and_reopen(self):
        self.order.action_request_quotation()
        self.review.action_approve_quotation()
        self.order.vctr_po = base64.b64encode(b"PO").decode()
        self.order.action_request_order()
        self.review.action_confirm()
        self.review.action_cancel()
        self.review.action_draft()
        self.assertEqual(self.order.vctr_stage, "draft")
        with self.assertRaises(UserError):
            self.review.action_confirm()

    def test_seller_form(self):
        form = etree.fromstring(self.order.get_view(view_type="form")["arch"])
        for field in ("product_template_id", "product_id"):
            node = form.xpath(f"//list[@name='sol_list']//field[@name='{field}']")[0]
            self.assertIn("'no_create': True", node.get("options"))
        self.assertTrue(form.xpath("//field[@name='vctr_po']"))
        self.assertTrue(self.order.order_line[-1].mandatory_product)


@tagged("post_install", "-at_install")
class TestReturnUI(HttpCase):
    def test_manager_return_and_seller_revision(self):
        manager = new_test_user(self.env, login="review_manager", groups="sales_team.group_sale_manager")
        manager.email = False
        seller = new_test_user(self.env, login="revision_sales", groups="sales_team.group_sale_salesman")
        seller.write({"notification_type": "inbox", "email": False})
        self.env.company.vctr_manager_id = manager
        product = self.env["product.product"].create({"name": "Inspection", "list_price": 100})
        order = self.env["sale.order"].with_user(seller).create({
            "partner_id": self.env.user.partner_id.id,
            "currency_id": self.env.ref("base.USD").id,
            "order_line": [Command.create({"product_id": product.id})],
        })
        order.action_request_quotation()
        url = f"/odoo/sales/{order.id}"
        wait = """
            async function visible(selector) {
                for (let i = 0; i < 120; i++) {
                    const el = [...document.querySelectorAll(selector)].find(el => el.offsetWidth);
                    if (el) return el;
                    await new Promise(resolve => setTimeout(resolve, 100));
                }
                throw new Error("Missing " + selector + " in " + document.body.innerText.slice(-900));
            }
        """
        self.browser_js(url, wait + """
            (async () => {
                (await visible("button[name=action_return_review]")).click();
                const note = await visible(".modal [name=note] textarea");
                note.value = "Please check the visit count";
                note.dispatchEvent(new Event("input", {bubbles: true}));
                (await visible(".modal button[name=action_return]")).click();
                await visible("button[name=action_request_quotation]");
                await visible("[name=vctr_return_note]");
                console.log("test successful");
            })().catch(e => console.error(e.message));
        """, login=manager.login)
        self.assertEqual(order.vctr_stage, "draft")
        self.assertEqual(order.activity_ids.user_id, seller)
        self.browser_js("/odoo/sales", wait + """
            (async () => {
                (await visible(".o_menu_systray i[aria-label=Messages]")).click();
                (await visible(".o-mail-MessagingMenu-tab[data-id=notification]")).click();
                await visible(".o-mail-MessagingMenu-tab.active[data-id=notification]");
                await visible(".o-mail-MessagingMenuItem");
                const alert = [...document.querySelectorAll(".o-mail-MessagingMenuItem")]
                    .find(item => item.innerText.includes("Quotation returned for changes"));
                if (!alert) throw new Error("Missing return notification " + document.body.innerText.slice(-800));
                alert.querySelector(".o-mail-NotificationItem").click();
                const note = await visible("[name=vctr_return_note]");
                if (!note.innerText.includes("Please check the visit count")) {
                    throw new Error("Missing manager note " + note.innerText);
                }
                (await visible("button[name=action_request_quotation]")).click();
                await visible("button[name=action_revise_quotation]");
                console.log("test successful");
            })().catch(e => console.error(e.message));
        """, login=seller.login)
        self.assertEqual(order.vctr_stage, "quote_review")
        self.assertFalse(order.vctr_return_note)
        self.assertEqual(order.activity_ids.user_id, manager)
