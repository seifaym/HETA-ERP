from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command

CURRENCIES = ("AED", "USD", "EUR", "EGP")
QUOTE_RATES = object()


def rate_cutoff(date):
    # This Odoo version queries rate.name < date. Include the quotation day
    # without moving the effective date of product or pricelist rules.
    return fields.Date.to_date(date) + timedelta(days=1)


class ResCurrency(models.Model):
    _inherit = "res.currency"

    @api.model
    def _get_conversion_rate(self, from_currency, to_currency, company=None, date=None):
        if date and self.env.context.get("vctr_rates") is QUOTE_RATES:
            date = rate_cutoff(date)
        return super()._get_conversion_rate(from_currency, to_currency, company, date)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # Keep Odoo's native currency column so invoices, taxes and reports agree.
    currency_id = fields.Many2one(
        compute=None, precompute=False, readonly=False, required=True, copy=True,
        default=lambda self: self.env.ref("base.AED"),
        domain=[("name", "in", CURRENCIES)], tracking=True,
    )
    # The last currency shown in the form can differ from _origin after several
    # changes without a save. This field is used only by the onchange preview.
    vctr_priced_in_id = fields.Many2one("res.currency", store=False)
    vctr_rate_warning = fields.Char(compute="_compute_rate_warning")

    def _compute_currency_rate(self):
        super(SaleOrder, self.with_context(vctr_rates=QUOTE_RATES))._compute_currency_rate()

    def _get_product_catalog_default_prices(self, products, **kwargs):
        self._require_rate()
        order = self.with_context(vctr_rates=QUOTE_RATES)
        return super(SaleOrder, order)._get_product_catalog_default_prices(
            products.with_env(order.env), **kwargs,
        )

    def _compute_pricelist_id(self):
        super()._compute_pricelist_id()
        # Enabling multiple currencies creates an empty company pricelist.
        # Let currency drive catalog pricing unless matching rules actually exist.
        for order in self.filtered(lambda order: order.state == "draft"):
            prices = order.pricelist_id
            if prices and (prices.currency_id != order.currency_id or not prices.sudo().item_ids):
                order.pricelist_id = False

    @api.depends("currency_id", "company_id")
    def _compute_has_active_pricelist(self):
        for order in self:
            order.has_active_pricelist = bool(self.env["product.pricelist"].search_count([
                ("company_id", "in", [False, order.company_id.id]),
                ("currency_id", "=", order.currency_id.id), ("item_ids", "!=", False),
            ], limit=1))

    def _rate_warning(self, currencies, date):
        company = self.company_id or self.env.company
        foreign = currencies - company.currency_id
        if foreign:
            rates = foreign._get_rates(company, rate_cutoff(date))
            for currency in foreign:
                _, effective = rates[currency.id]
                # Odoo normally falls back to a future rate or 1 when none exists.
                if not effective or effective > date:
                    return self.env._(
                        "No %(code)s exchange rate is available for %(date)s. "
                        "Ask an administrator to add a rate in Accounting → Configuration → Currencies.",
                        code=currency.name, date=date,
                    )
        return False

    def _pricing_date(self):
        return fields.Date.to_date(self.date_order or fields.Datetime.now())

    @api.depends("company_id", "currency_id", "date_order")
    def _compute_rate_warning(self):
        for order in self:
            order.vctr_rate_warning = order._rate_warning(order.currency_id, order._pricing_date())

    def _require_rate(self):
        for order in self:
            warning = order._rate_warning(order.currency_id, order._pricing_date())
            if warning:
                raise ValidationError(warning)

    @api.constrains("currency_id", "pricelist_id", "company_id", "date_order")
    def _check_sales_currency(self):
        for order in self:
            if not order.currency_id.active or order.currency_id.name not in CURRENCIES:
                raise ValidationError(self.env._("Choose an active currency from AED, USD, EUR or EGP."))
            if order.pricelist_id and order.pricelist_id.currency_id != order.currency_id:
                raise ValidationError(self.env._("Choose a pricelist in the quotation currency."))
            if order.order_line:
                order._require_rate()

    def _check_items(self):
        self._require_rate()
        return super()._check_items()

    def _converted_prices(self, source, target, date):
        warning = self._rate_warning(source | target, date)
        if warning:
            raise ValidationError(warning)
        rate = source._get_conversion_rate(source, target, self.company_id, rate_cutoff(date))
        for line in self.order_line:
            if not line.display_type:
                yield line, {
                    "price_unit": target.round(line.price_unit * rate),
                    "technical_price_unit": target.round(line.technical_price_unit * rate),
                }

    @api.onchange("currency_id")
    def _onchange_sales_currency(self):
        if not self.currency_id:
            return
        source = self.vctr_priced_in_id or self._origin.currency_id
        if source and source != self.currency_id and self.order_line:
            for line, prices in self._converted_prices(source, self.currency_id, self._pricing_date()):
                line.update(prices)
        self.vctr_priced_in_id = self.currency_id
        if self.pricelist_id and self.pricelist_id.currency_id != self.currency_id:
            self.pricelist_id = False

    def _onchange_pricelist_id_recompute_prices(self):
        if self.pricelist_id:
            super()._onchange_pricelist_id_recompute_prices()

    def write(self, vals):
        if "currency_id" not in vals:
            return super().write(vals)
        if not vals["currency_id"]:
            raise ValidationError(self.env._("A quotation currency is required."))
        target = self.env["res.currency"].browse(vals["currency_id"])
        for order in self:
            values = dict(vals)
            if target != order.currency_id:
                if order.state not in ("draft", "sent") or order.vctr_stage != "draft":
                    raise UserError(self.env._("Currency can only change on an editable quotation."))
                if order.pricelist_id:
                    values.setdefault("pricelist_id", False)
                if order.order_line:
                    date = fields.Date.to_date(vals.get("date_order")) or order._pricing_date()
                    # ORM callers may send just currency_id. Apply explicit form
                    # prices last, since the preview already uses the new currency.
                    updates = [
                        Command.update(line.id, prices)
                        for line, prices in order._converted_prices(order.currency_id, target, date)
                    ]
                    values["order_line"] = updates + list(vals.get("order_line") or [])
            super(SaleOrder, order).write(values)
        return True


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    def _get_display_price(self):
        line = self.with_context(vctr_rates=QUOTE_RATES)
        return super(SaleOrderLine, line)._get_display_price()

    def _convert_to_sol_currency(self, amount, currency):
        if not currency:
            return super()._convert_to_sol_currency(amount, currency)
        return super()._convert_to_sol_currency(amount, currency.with_context(vctr_rates=QUOTE_RATES))

    @api.constrains("order_id", "product_id", "price_unit")
    def _check_pricing_rate(self):
        self.order_id.filtered(lambda order: order.state in ("draft", "sent"))._require_rate()
