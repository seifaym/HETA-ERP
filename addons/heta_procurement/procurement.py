from datetime import datetime, time

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError


_SOURCE = object()


class Request(models.Model):
    _name = "vctr.pr"
    _description = "Purchase Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "priority desc, needed, id desc"
    _check_company_auto = True

    name = fields.Char(readonly=True, copy=False)
    company_id = fields.Many2one("res.company", required=True, default=lambda s: s.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    requester_id = fields.Many2one("res.users", readonly=True, required=True, default=lambda s: s.env.user)
    department_id = fields.Many2one("hr.department", check_company=True,
                                    default=lambda s: s.env.user.employee_id.department_id)
    project_id = fields.Many2one("project.project", check_company=True)
    cost_center = fields.Char()
    needed = fields.Date("Required by", required=True)
    priority = fields.Selection([("0", "Normal"), ("1", "Urgent"), ("2", "Critical")], default="0", required=True)
    justification = fields.Text(required=True)
    line_ids = fields.One2many("vctr.pr.line", "request_id", copy=True)
    estimate = fields.Monetary(compute="_total", store=True)
    state = fields.Selection([("draft", "Draft"), ("review", "Pending approval"),
                              ("approved", "Approved"), ("sourcing", "Sourcing"),
                              ("cancel", "Cancelled")], default="draft", readonly=True, tracking=True, copy=False)
    approver_id = fields.Many2one("res.users", readonly=True, tracking=True, copy=False)
    buyer_id = fields.Many2one("res.users", readonly=True, tracking=True, copy=False)
    vendor_ids = fields.Many2many("res.partner", check_company=True, copy=False, groups="purchase.group_purchase_user")
    order_ids = fields.One2many("purchase.order", "vctr_pr_id", groups="purchase.group_purchase_user")

    is_requester = fields.Boolean(compute="_is_requester")

    @api.depends_context("uid")
    @api.depends("requester_id")
    def _is_requester(self):
        for req in self:
            req.is_requester = req.requester_id == self.env.user

    order_status = fields.Selection([
        ("rfq", "Quotations open"), ("pending", "PO approval pending"),
        ("ordered", "Order confirmed"), ("cancel", "All quotations cancelled"),
    ], compute="_order_status", compute_sudo=True)

    @api.depends("order_ids.state", "state")
    def _order_status(self):
        # Expose progress to the requester without exposing supplier or price data.
        for req in self:
            states = set(req.order_ids.mapped("state"))
            if req.state != "sourcing":
                req.order_status = False
            elif "purchase" in states:
                req.order_status = "ordered"
            elif "to approve" in states:
                req.order_status = "pending"
            elif states & {"draft", "sent"}:
                req.order_status = "rfq"
            else:
                req.order_status = "cancel"

    @api.depends("line_ids.quantity", "line_ids.unit_cost")
    def _total(self):
        for req in self:
            req.estimate = sum(line.quantity * line.unit_cost for line in req.line_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(name=self.env["ir.sequence"].next_by_code("vctr.pr"), requester_id=self.env.uid,
                        state="draft", approver_id=False, buyer_id=False)
            vals.pop("estimate", None)
            vals.pop("vendor_ids", None)
            vals.pop("order_ids", None)
        clean = {k: v for k, v in self.env.context.items()
                 if k not in ("default_vendor_ids", "default_order_ids", "default_estimate")}
        return super(Request, self.with_context(clean)).create(vals_list).with_env(self.env)

    def _guard(self, *states):
        self.ensure_one()
        self.check_access("write")
        self.lock_for_update()
        if self.state not in states:
            raise UserError("Refresh the request to check its current status.")

    def _draft(self):
        self._guard("draft")
        if self.requester_id != self.env.user:
            raise AccessError("Only the requester can edit this draft.")

    def write(self, vals):
        for req in self:
            if set(vals) == {"vendor_ids"}:
                req._guard("approved")
            elif set(vals) & {"name", "requester_id", "state", "approver_id", "buyer_id", "order_ids", "estimate", "order_status"}:
                raise AccessError("Use the request workflow.")
            elif set(vals) & {"company_id", "department_id", "project_id", "cost_center", "needed",
                              "priority", "justification", "line_ids"}:
                req._draft()
        return super().write(vals)

    def _route(self):
        authority = self.env["vctr.authority"]
        if authority._enabled(self.company_id):
            reviewer = authority._route(self.company_id, "purchase", self.requester_id, self.estimate)
            if not reviewer or reviewer == self.requester_id:
                raise UserError("No eligible purchase approver. Check employee authority settings.")
            return reviewer
        return self.env["res.users"]

    def action_submit(self):
        self._draft()
        if not self.line_ids or not self.justification.strip() or self.needed < fields.Date.context_today(self):
            raise UserError("Add items, a justification and a current or future delivery date.")
        reviewer = self._route()
        super().write({"state": "review", "approver_id": reviewer.id})
        if reviewer:
            self.activity_schedule("mail.mail_activity_data_todo", user_id=reviewer.id, summary="Review purchase request")

    def _review(self, approve):
        self._guard("review")
        reviewer = self._route()
        if self.requester_id == self.env.user or not (
            reviewer == self.env.user if reviewer else self.env.user.has_group("purchase.group_purchase_manager")
        ):
            raise AccessError("A different authorized reviewer must decide this request.")
        super().write({"state": "approved" if approve else "draft", "approver_id": self.env.uid})
        self.activity_feedback(["mail.mail_activity_data_todo"])

    def action_approve(self):
        self._review(True)

    def action_return(self):
        self._review(False)

    def action_cancel(self):
        self._guard("draft", "review", "approved")
        if self.requester_id != self.env.user:
            raise AccessError("Only the requester may withdraw this request.")
        super().write({"state": "cancel"})
        self.activity_feedback(["mail.mail_activity_data_todo"])

    def action_source(self):
        self._guard("approved")
        if not self.env.user.has_group("purchase.group_purchase_user") or not self.vendor_ids:
            raise UserError("A buyer must select suppliers first.")
        purchase = self.env["purchase.order"].with_company(self.company_id)
        orders = purchase.with_context(_pr_source=_SOURCE).create([{
            "partner_id": vendor.id, "company_id": self.company_id.id, "origin": self.name,
            "vctr_pr_id": self.id, "user_id": self.env.uid,
            "payment_term_id": vendor.property_supplier_payment_term_id.id,
            "fiscal_position_id": purchase.env["account.fiscal.position"]._get_fiscal_position(vendor).id,
            "order_line": [Command.create({
                "product_id": line.product_id.id, "product_qty": line.quantity,
                "uom_id": line.product_id.uom_id.id,
                "name": line.product_id.display_name + ("\n" + line.specification if line.specification else ""),
                "date_planned": datetime.combine(self.needed, time(12)),
            }) for line in self.line_ids],
        } for vendor in self.vendor_ids.with_company(self.company_id)])
        if len(orders) > 1:
            self.env["purchase.order.group"].create({"order_ids": [Command.set(orders.ids)]})
        super().write({"state": "sourcing", "buyer_id": self.env.uid})

    def action_compare(self):
        self.ensure_one()
        if not self.order_ids:
            raise UserError("No accessible quotations.")
        return self.order_ids[0].action_compare_alternative_lines()


class Item(models.Model):
    _name = "vctr.pr.line"
    _description = "Requested Item"
    _check_company_auto = True

    request_id = fields.Many2one("vctr.pr", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="request_id.company_id", store=True)
    currency_id = fields.Many2one(related="request_id.currency_id")
    product_id = fields.Many2one("product.product", required=True, check_company=True, domain=[("purchase_ok", "=", True)])
    uom_id = fields.Many2one(related="product_id.uom_id")
    quantity = fields.Float(required=True, default=1)
    unit_cost = fields.Monetary("Estimated unit cost", required=True)
    specification = fields.Text()
    _valid = models.Constraint("CHECK(quantity > 0 AND unit_cost >= 0)", "Check quantity and estimated cost.")

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for req in lines.request_id:
            req._draft()
        return lines

    def write(self, vals):
        if "request_id" in vals:
            raise AccessError("Items cannot be moved between requests.")
        for req in self.request_id:
            req._draft()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _check_draft(self):
        for req in self.request_id:
            req._draft()


class Purchase(models.Model):
    _inherit = "purchase.order"

    vctr_pr_id = fields.Many2one("vctr.pr", string="Purchase request", readonly=True, copy=False, check_company=True)

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("_pr_source") is not _SOURCE and (
            self.env.context.get("default_vctr_pr_id") or any(vals.get("vctr_pr_id") for vals in vals_list)
        ):
            raise AccessError("Create linked quotations from the approved request.")
        return super().create(vals_list)

    def write(self, vals):
        if "vctr_pr_id" in vals:
            raise AccessError("The originating request is fixed.")
        return super().write(vals)


class Board(models.Model):
    _name = "vctr.procurement.board"
    _description = "Procurement Dashboard"

    name = fields.Char()
    pending = fields.Integer(compute="_counts")
    ready = fields.Integer(compute="_counts")
    quotes = fields.Integer(compute="_counts")
    approvals = fields.Integer(compute="_counts")
    confirmed = fields.Integer(compute="_counts")

    def _queues(self):
        return {
            "pending": ("vctr.pr", "Pending requests", ["review"]),
            "ready": ("vctr.pr", "Ready for sourcing", ["approved"]),
            "quotes": ("purchase.order", "Open RFQs", ["draft", "sent"]),
            "approvals": ("purchase.order", "PO approvals", ["to approve"]),
            "confirmed": ("purchase.order", "Confirmed orders", ["purchase"]),
        }

    @api.depends_context("uid", "company")
    def _counts(self):
        for key, (model, _, states) in self._queues().items():
            self[key] = self.env[model].search_count([("state", "in", states)])

    def action_open(self):
        model, title, states = self._queues()[self.env.context["queue"]]
        return {"type": "ir.actions.act_window", "name": title, "res_model": model,
                "view_mode": "list,form", "domain": [("state", "in", states)]}
