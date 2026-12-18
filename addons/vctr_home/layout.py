from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class HomeLayout(models.Model):
    _name = "vctr.home.layout"
    _description = "Personal home layout"
    _rec_name = "user_id"

    user_id = fields.Many2one("res.users", required=True, ondelete="cascade")
    layout = fields.Json()
    _unique = models.Constraint("UNIQUE(user_id)", "Only one home layout per user.")

    # No general CRUD access. Both RPC methods operate only on the signed-in user.
    def _personal(self):
        if not self.env.user._is_internal():
            raise AccessError("An internal account is required.")
        return self.with_context({}).sudo().search([("user_id", "=", self.env.uid)], limit=1)

    @api.model
    def load_layout(self):
        return self._personal().layout or {}

    @api.model
    def save_layout(self, order, hidden, theme, columns):
        personal = self._personal()
        for keys in (order, hidden):
            if (not isinstance(keys, list) or len(keys) > 500 or
                    any(not isinstance(key, str) or len(key) > 160 for key in keys)):
                raise ValidationError("Invalid app list.")
        if theme not in ("Lilac", "Sky", "Mint", "Slate") or columns not in (4, 5, 6):
            raise ValidationError("Invalid home settings.")
        layout = dict(order=order, hidden=hidden, theme=theme, columns=columns)
        if personal:
            personal.layout = layout
        else:
            personal.create(dict(user_id=self.env.uid, layout=layout))
        return True
