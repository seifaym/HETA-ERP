from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class Unit(models.Model):
    _inherit = "uom.uom"

    vctr_allow_fractions = fields.Boolean(
        string="Allow fractional quantities", default=True,
        help="Allow decimal quantities on new sales lines. Clear for whole units only.",
    )

    @api.constrains("name")
    def _check_unit_name(self):
        if any(not unit.name.strip() for unit in self):
            raise ValidationError(self.env._("Enter a unit name."))

    def _has_products(self):
        return self.env["product.template"].sudo().search_count([
            "|", ("uom_id", "in", self.ids), ("uom_ids", "in", self.ids),
        ], limit=1) or self.env["product.product"].sudo().search_count([
            ("extra_uom_ids", "in", self.ids),
        ], limit=1)

    def write(self, vals):
        if "active" in vals and not vals["active"] and self._has_products():
            raise UserError(self.env._("Reassign this unit on active products before archiving it."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_referenced_units(self):
        units = self.with_context(active_test=False)
        if (units._has_products() or units.related_uom_ids
                or self.env["sale.order.line"].sudo().search_count([
                    "|", ("product_uom_id", "in", self.ids), ("section_uom_id", "in", self.ids),
                ], limit=1)
                or self.env["account.move.line"].sudo().search_count([
                    ("product_uom_id", "in", self.ids),
                ], limit=1)):
            raise UserError(self.env._("This unit is in use and cannot be deleted."))


class ProductTemplate(models.Model):
    _inherit = "product.template"

    @api.constrains("uom_id", "active")
    def _check_active_unit(self):
        if any(product.active and not product.uom_id.active for product in self):
            raise ValidationError(self.env._("Select an active unit for the product."))

    @api.onchange("uom_id")
    def _onchange_uom_id(self):
        if self._origin and self._origin.uom_id != self.uom_id:
            return self.product_variant_ids._unit_change_warning()


class Product(models.Model):
    _inherit = "product.product"

    def _unit_change_warning(self):
        if self._trigger_uom_warning():
            return {"warning": {
                "title": self.env._("Changing the product unit"),
                "message": self.env._(
                    "Existing documents keep their units. Check the price and cost per new unit."
                ),
            }}

    @api.onchange("uom_id")
    def _onchange_uom_id(self):
        if self._origin and self._origin.uom_id != self.uom_id:
            return self._unit_change_warning()

    def _update_uom(self, to_uom_id):
        # Odoo's sale and purchase hooks rewrite every historical line. A product
        # reassignment is prospective here. Never bypass inventory checks if
        # stock management is installed in a later deployment.
        if not self or not self._trigger_uom_warning():
            return super()._update_uom(to_uom_id)
        if "stock.move" in self.env:
            raise UserError(self.env._(
                "This product has transactions. Create a new product for a different inventory unit."
            ))
        return True


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    # A billing unit is a quotation term. Switching it alone must preserve
    # both negotiated and catalog prices, even for units with a pack factor.
    price_unit = fields.Float(depends=["product_id", "product_uom_qty"])
    discount = fields.Float(depends=["product_id", "product_uom_qty"])

    def _get_pricelist_kwargs(self):
        values = super()._get_pricelist_kwargs()
        if self.product_id:
            values["uom"] = self.product_id.uom_id
        return values

    # Depend on the assignment only. Renaming a unit or changing its precision
    # policy must not change the terms of an existing quote or invoice.
    vctr_unit_label = fields.Char(string="Quoted Unit", compute="_compute_unit_terms", store=True, precompute=True)
    vctr_whole_only = fields.Boolean(compute="_compute_unit_terms", store=True, precompute=True)

    @api.depends("product_id", "product_uom_id")
    def _compute_unit_terms(self):
        for line in self:
            unit = line.product_uom_id
            line.vctr_unit_label = unit.name
            line.vctr_whole_only = bool(unit and not unit.vctr_allow_fractions)

    @api.constrains("product_id", "product_uom_id", "is_downpayment", "display_type")
    def _check_assigned_unit(self):
        for line in self:
            if line.display_type or line.is_downpayment or not line.product_id:
                continue
            if not line.product_uom_id.active:
                raise ValidationError(self.env._("Choose an active unit for this quotation line."))

    def _check_whole_quantity(self, quantity):
        if self.vctr_whole_only and not float(quantity).is_integer():
            raise ValidationError(self.env._(
                "Enter a whole quantity for %(unit)s.", unit=self.vctr_unit_label,
            ))

    @api.constrains("product_uom_qty", "qty_delivered", "product_uom_id", "product_id")
    def _check_unit_quantity(self):
        for line in self:
            if not line.display_type and not line.is_downpayment:
                line._check_whole_quantity(line.product_uom_qty)
                line._check_whole_quantity(line.qty_delivered)

    def write(self, vals):
        if {"vctr_unit_label", "vctr_whole_only"}.intersection(vals):
            raise UserError(self.env._("Unit details come from the selected unit."))
        return super().write(vals)


class InvoiceLine(models.Model):
    _inherit = "account.move.line"

    vctr_unit_label = fields.Char(string="Sales Unit", compute="_compute_sales_unit", compute_sudo=True)

    @api.depends("product_uom_id", "sale_line_ids.vctr_unit_label")
    def _compute_sales_unit(self):
        for line in self:
            line.vctr_unit_label = line.sale_line_ids[:1].vctr_unit_label or line.product_uom_id.name

    @api.constrains("sale_line_ids", "product_uom_id", "quantity")
    def _check_sales_unit(self):
        for line in self.filtered(lambda item: item.display_type == "product"):
            for source in line.sudo().sale_line_ids:
                if source.display_type or source.is_downpayment:
                    continue
                if source.product_uom_id != line.product_uom_id:
                    raise ValidationError(self.env._("The invoice unit must match the sales order."))
                source._check_whole_quantity(line.quantity)
