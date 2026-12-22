from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .sale_order import QUOTATION_STATES


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    vctr_remarks = fields.Text(
        string="Remarks", help="Shown to the customer on quotations, sales orders and the portal.",
    )
    vctr_description = fields.Text(string="Additional Description", compute="_compute_vctr_description")

    @api.depends("label", "display_type")
    def _compute_vctr_description(self):
        for line in self:
            # Odoo's label already handles translations and legacy descriptions
            # starting with the product name. The selector shows the first line.
            line.vctr_description = (
                (line.label or "").partition("\n")[2] if not line.display_type else False
            )

    def _compute_mandatory_product(self):
        self.mandatory_product = True

    @api.constrains("product_id", "display_type", "is_downpayment", "order_id")
    def _check_catalog_product(self):
        for line in self:
            if line.display_type or (line.is_downpayment and line.order_id.state == "sale"):
                continue
            product = line.product_id
            if not product.active or not product.sale_ok or line.is_downpayment:
                raise ValidationError(self.env._(
                    "Choose an active product from the sales catalog for each item."
                ))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.order_id._check_revision_allowed()
        for line in lines:
            if (line.order_id.state not in QUOTATION_STATES and not line.display_type
                    and not line.is_downpayment
                    and (line.vctr_remarks or line.product_uom_id != line.product_id.uom_id)):
                raise UserError(self.env._("Set remarks and billing units on a draft quotation."))
        return lines

    def write(self, vals):
        orders = self.order_id
        if vals.get("order_id"):
            orders |= self.env["sale.order"].browse(vals["order_id"])
        orders._check_revision_allowed()
        if {"vctr_remarks", "product_uom_id", "product_id"}.intersection(vals):
            for line in self:
                if line.order_id.state in QUOTATION_STATES or line.is_downpayment or line.display_type:
                    continue
                if (vals.get("product_uom_id", line.product_uom_id.id) != line.product_uom_id.id
                        or vals.get("product_id", line.product_id.id) != line.product_id.id
                        or vals.get("vctr_remarks", line.vctr_remarks) != line.vctr_remarks):
                    raise UserError(self.env._("Remarks and billing units are locked on this order."))
        return super().write(vals)

    def unlink(self):
        self.order_id._check_revision_allowed()
        return super().unlink()
