from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import plaintext2html

ACTIVITY = "heta_sale_approval.review_activity"
REVISION = "heta_sale_approval.revision_activity"
RETURN_STAGES = ("quote_review", "approved", "order_review")
QUOTATION_STATES = ("draft", "sent")
FINAL_STAGES = ("approved", "order_review", "confirmed")
PROTECTED = {"vctr_stage", "vctr_requester_id", "vctr_quote_by", "vctr_order_by", "vctr_return_note"}
TERMS = {
    "partner_id", "partner_invoice_id", "partner_shipping_id", "company_id", "currency_id",
    "pricelist_id", "payment_term_id", "fiscal_position_id", "note", "validity_date",
    "date_order", "commitment_date", "incoterm", "incoterm_location", "name", "user_id",
    "quotation_document_ids", "customizable_pdf_form_fields", "sale_order_template_id",
    "require_signature", "require_payment", "prepayment_percent", "document_tax_mode",
}


class SaleOrder(models.Model):
    _inherit = "sale.order"

    x_heta_attention_contact_id = fields.Many2one("res.partner", string="Attention contact", copy=False)
    x_heta_attention_name = fields.Char(string="Attention name", copy=False)

    vctr_stage = fields.Selection([
        ("draft", "Draft"),
        ("quote_review", "Quotation review"),
        ("approved", "Quotation approved"),
        ("order_review", "PO review"),
        ("confirmed", "Order approved"),
    ], string="Approval", default="draft", required=True, readonly=True, copy=False, tracking=True)
    vctr_requester_id = fields.Many2one("res.users", string="Requested by", readonly=True, copy=False)
    vctr_quote_by = fields.Many2one(
        "res.users", string="Quotation approved by", readonly=True, copy=False, tracking=True,
    )
    vctr_order_by = fields.Many2one(
        "res.users", string="Order approved by", readonly=True, copy=False, tracking=True,
    )
    vctr_po = fields.Binary(
        string="Customer PO", attachment=False, copy=False, groups="sales_team.group_sale_salesman",
    )
    vctr_po_name = fields.Char(string="PO filename", copy=False, groups="sales_team.group_sale_salesman")
    vctr_can_review = fields.Boolean(compute="_compute_can_review")
    vctr_return_note = fields.Text(
        string="Manager's note", groups="sales_team.group_sale_salesman", readonly=True, copy=False,
    )

    @api.depends_context("uid")
    @api.depends("company_id.vctr_manager_id", "company_id.vctr_allow_self_approval", "vctr_requester_id")
    def _compute_can_review(self):
        for order in self:
            company = order.company_id.sudo()
            order.vctr_can_review = company.vctr_manager_id.id == self.env.uid and (
                company.vctr_allow_self_approval or order.vctr_requester_id != self.env.user
            )

    def _prepare_create_values(self, vals_list):
        vals_list = super()._prepare_create_values(vals_list)
        for vals in vals_list:
            if (vals.get("state") == "sale" or vals.get("vctr_stage") != "draft"
                    or any(vals.get(key) for key in PROTECTED - {"vctr_stage"})):
                raise UserError(self.env._("Create a draft quotation and request approval first."))
        return vals_list

    def _check_revision_allowed(self):
        if any(o.state in QUOTATION_STATES and o.vctr_stage != "draft" for o in self):
            raise UserError(self.env._("Choose Revise Quotation before changing the approved or submitted terms."))

    def write(self, vals):
        if PROTECTED.intersection(vals):
            raise AccessError(self.env._("Use the approval buttons to change the review status."))
        if vals.get("state") == "sale" and any(
            o.vctr_stage != "confirmed" or o.state == "cancel" for o in self
        ):
            raise UserError(self.env._("A customer PO and separate manager approval are required."))
        if TERMS.intersection(vals):
            self.filtered(lambda o: o.vctr_stage != "confirmed")._check_revision_allowed()
        if {"vctr_po", "vctr_po_name", "client_order_ref"}.intersection(vals) and any(
            o.vctr_stage in ("order_review", "confirmed") for o in self
        ):
            raise UserError(self.env._("The customer PO is locked during review and after confirmation."))
        if vals.get("state") in ("cancel", "draft", "sent"):
            for order in self.filtered(lambda o: o.state != vals["state"] and (
                o.vctr_stage != "draft" or (vals["state"] == "cancel" and o.sudo().vctr_return_note)
            )):
                if vals["state"] == "sent" and order.state == "draft":
                    continue
                if vals["state"] == "cancel" and order.state == "sale":
                    continue
                order._reset_review()
        return super().write(vals)

    def _review_manager(self, manager_only):
        return self.company_id._sales_approver()

    def _check_review_stage(self, stages):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("sales_team.group_sale_salesman"):
            raise AccessError(self.env._("Sales access is required."))
        self.lock_for_update()
        if self.state not in QUOTATION_STATES or self.vctr_stage not in stages:
            raise UserError(self.env._("This quotation is not at the required approval stage."))

    def _review_access(self, stages, *, manager_only=False):
        self._check_review_stage(stages)
        manager = self._review_manager(manager_only)
        if manager_only and (manager.id != self.env.uid or not self.vctr_can_review):
            raise AccessError(self.env._("Only the designated manager can review this request."))
        return manager

    def _check_items(self):
        if not any(not line.display_type for line in self.order_line):
            raise UserError(self.env._("Add a catalog product before requesting approval."))
        self.order_line._check_catalog_product()

    def _check_po(self):
        if not self.with_context(bin_size=False).vctr_po:
            raise UserError(self.env._("Attach the customer's purchase order before requesting conversion."))

    def _request_review(self, stage, summary):
        manager = self._review_access(("draft",) if stage == "quote_review" else ("approved",))
        if manager.id == self.env.uid and not self.company_id.sudo().vctr_allow_self_approval:
            raise UserError(self.env._("A different salesperson must submit the request."))
        self._start_review(stage)
        self.activity_schedule(ACTIVITY, user_id=manager.id, summary=summary)

    def _start_review(self, stage):
        self._check_items()
        if stage == "order_review":
            self._check_po()
        self.activity_unlink([REVISION])
        super().write({"vctr_stage": stage, "vctr_requester_id": self.env.uid, "vctr_return_note": False})

    def action_request_quotation(self):
        self._request_review("quote_review", self.env._("Review quotation"))

    def action_approve_quotation(self):
        self._review_access(("quote_review",), manager_only=True)
        self._check_items()
        super().write({"vctr_stage": "approved", "vctr_quote_by": self.env.uid})
        self.activity_feedback([ACTIVITY], feedback=self.env._("Quotation approved."))

    def action_request_order(self):
        self._request_review("order_review", self.env._("Review customer PO and confirm order"))

    def action_confirm(self):
        for order in self:
            order._review_access(("order_review",), manager_only=True)
            order._check_po()
            order._check_items()
        super().write({"vctr_stage": "confirmed", "vctr_order_by": self.env.uid})
        result = super().action_confirm()
        self.activity_feedback([ACTIVITY], feedback=self.env._("PO and sales order approved."))
        return result

    def _reset_review(self, *, return_note=False):
        self.activity_unlink([ACTIVITY, REVISION])
        super().write({
            "vctr_stage": "draft", "vctr_requester_id": False, "vctr_return_note": return_note,
            "vctr_quote_by": False, "vctr_order_by": False,
            "signature": False, "signed_by": False, "signed_on": False,
        })

    def action_revise_quotation(self):
        self.ensure_one()
        self.check_access("write")
        if self.state not in QUOTATION_STATES:
            raise UserError(self.env._("Only open quotations can be revised."))
        if self.vctr_can_review and self.vctr_stage in RETURN_STAGES:
            return self.action_return_review()
        if self.vctr_stage == "draft":
            return
        self._reset_review()

    def _return_recipient(self):
        self.ensure_one()
        for user in self.user_id | self.vctr_requester_id:
            if (user.active and not user.share and user.has_group("sales_team.group_sale_salesman")
                    and self.with_user(user).has_access("write")):
                return user
        raise UserError(self.env._("Assign a salesperson who can edit this quotation before returning it."))

    def action_return_review(self):
        self._review_access(RETURN_STAGES, manager_only=True)
        wizard = self.env["vctr.sale.return"].create({
            "order_id": self.id,
            "recipient_id": self._return_recipient().id,
            "stage": self.vctr_stage,
            "order_write_date": self.write_date,
        })
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Return for Changes"),
            "res_model": wizard._name,
            "res_id": wizard.id,
            "views": [(False, "form")],
            "target": "new",
        }

    def _return_for_changes(self, wizard):
        self._review_access(RETURN_STAGES, manager_only=True)
        recipient = self._return_recipient()
        if (wizard.stage != self.vctr_stage or wizard.recipient_id != recipient
                or wizard.order_write_date != self.write_date):
            raise UserError(self.env._("The quotation changed. Close this window and review it again."))
        note = (wizard.note or "").strip()
        if not note:
            raise UserError(self.env._("Enter a note explaining what needs to change."))

        if self.vctr_stage == "order_review":
            self.activity_unlink([ACTIVITY, REVISION])
            super().write({"vctr_stage": "approved", "vctr_requester_id": False, "vctr_return_note": note})
            summary = self.env._("Customer PO returned for changes")
        else:
            self._reset_review(return_note=note)
            summary = self.env._("Quotation returned for changes")

        # Keep the task and its history separate. Deliver one in-app alert even
        # when the salesperson has no email address or prefers email.
        body = plaintext2html(note)
        self.with_context(mail_activity_quick_update=True).activity_schedule(
            REVISION, user_id=recipient.id, summary=summary, note=body,
        )
        message = self.message_post(
            body=Markup("<strong>%s</strong>%s") % (summary, body),
            subtype_xmlid="mail.mt_note", notify_skip_followers=True,
        )
        self._notify_thread_by_inbox(message, [{
            "id": recipient.partner_id.id, "uid": recipient.id, "notif": "inbox",
        }])

    def action_quotation_send(self):
        if any(order.vctr_stage not in FINAL_STAGES and order.state != "sale" for order in self):
            raise UserError(self.env._("Request quotation approval before sending. You can download a draft."))
        return super().action_quotation_send()

    def _has_to_be_signed(self):
        return self.vctr_stage in FINAL_STAGES and super()._has_to_be_signed()

    def _validate_order(self):
        # The portal may collect a signature, but only PO review can confirm an order.
        if self.state not in QUOTATION_STATES:
            return super()._validate_order()

    def _get_edi_builders(self):
        if self.state != "sale" and self.vctr_stage not in FINAL_STAGES:
            return []
        return super()._get_edi_builders()


class SaleReturn(models.TransientModel):
    _name = "vctr.sale.return"
    _description = "Return a quotation or customer PO for changes"

    order_id = fields.Many2one("sale.order", string="Quotation", required=True, readonly=True, ondelete="cascade")
    recipient_id = fields.Many2one("res.users", string="Notify", required=True, readonly=True)
    stage = fields.Char(required=True, readonly=True)
    order_write_date = fields.Datetime(required=True, readonly=True)
    note = fields.Text(string="Note to salesperson")

    def action_return(self):
        self.ensure_one()
        self.check_access("write")
        self.order_id._return_for_changes(self)
        return {"type": "ir.actions.act_window_close"}
