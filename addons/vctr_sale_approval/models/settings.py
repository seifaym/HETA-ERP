from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .sale_order import ACTIVITY


class ResCompany(models.Model):
    _inherit = "res.company"

    vctr_manager_id = fields.Many2one(
        "res.users", string="Sales Approver", groups="base.group_system",
        domain=lambda self: [
            ("share", "=", False),
            ("all_group_ids", "in", [self.env.ref("sales_team.group_sale_manager").id]),
        ],
    )
    vctr_allow_self_approval = fields.Boolean(
        string="Allow self-approval", groups="base.group_system",
    )

    def _sales_approver(self):
        self.ensure_one()
        manager = self.sudo().vctr_manager_id
        if not (
            manager.active and not manager.share and self in manager.company_ids
            and self.env.ref("sales_team.group_sale_manager") in manager.all_group_ids
        ):
            raise ValidationError(self.env._(
                "Choose an active Sales manager for this company in Sales settings."
            ))
        return manager

    @api.constrains("vctr_manager_id")
    def _check_sales_approver(self):
        for company in self.filtered("vctr_manager_id"):
            company._sales_approver()

    def write(self, vals):
        result = super().write(vals)
        if "vctr_manager_id" in vals:
            for company in self:
                pending = self.env["sale.order"].sudo().search([
                    ("company_id", "=", company.id),
                    ("vctr_stage", "in", ["quote_review", "order_review"]),
                ])
                if pending:
                    manager = company._sales_approver()
                    pending.activity_reschedule([ACTIVITY], new_user_id=manager.id)
        return result


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    vctr_manager_id = fields.Many2one(related="company_id.vctr_manager_id", readonly=False)
    vctr_allow_self_approval = fields.Boolean(
        related="company_id.vctr_allow_self_approval", readonly=False,
    )
