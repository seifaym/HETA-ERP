from odoo import models


class Picking(models.Model):
    _inherit = "stock.picking"

    def _action_done(self):
        for picking in self:
            self.env["vctr.case"]._require(picking, "transfer")
        return super()._action_done()
