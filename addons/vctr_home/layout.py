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
    def home_icons(self):
        return [m["id"] for m in self.env.user._home_apps()]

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


SHORTCUTS = ("vctr_employee.menu_people", "vctr_people.my")
APP_MODELS = {
    "sale.sale_menu_root": "sale.order",
    "crm.crm_menu_root": "crm.lead",
    "purchase.menu_purchase_root": "purchase.order",
    "account.menu_finance": "account.move",
    "hr_expense.menu_hr_expense_root": "hr.expense",
    "project.menu_main_pm": "project.project",
    "hr_holidays.menu_hr_holidays_root": "hr.leave",
    "hr.menu_hr_root": "hr.employee",
    "vctr_employee.menu_people": "hr.employee",
    "stock.menu_stock_root": "stock.picking",
}


class Users(models.Model):
    _inherit = "res.users"

    home_icon_mode = fields.Selection(
        [("auto", "Automatic (all accessible apps)"), ("selected", "Selected icons only")],
        string="Home icons", default="auto", required=True, groups="base.group_system",
    )
    home_icon_ids = fields.Many2many(
        "ir.ui.menu", "vctr_home_user_menu_rel", "user_id", "menu_id",
        string="Choose icons", groups="base.group_system",
        domain=lambda self: self._home_options(),
    )
    home_icon_preview = fields.Text(
        string="Visible on Home", compute="_compute_home_preview", groups="base.group_system",
    )

    @api.model
    def _home_options(self):
        shortcuts = [m.id for key in SHORTCUTS if (m := self.env.ref(key, raise_if_not_found=False))]
        return [("id", "not in", [self.env.ref("vctr_home.home").id, self.env.ref("base.menu_tests").id]),
                "|", ("parent_id", "=", False), ("id", "in", shortcuts)]

    def _home_apps(self):
        """Resolve as the target account, even when previewing from Settings."""
        self.ensure_one()
        account = self.sudo()
        if not account.active or not account._is_internal():
            return []
        menus = self.env["ir.ui.menu"].with_user(self).with_context(
            {}, lang=self.env.lang, allowed_company_ids=[self.env.company.id])
        if self.env.company not in account.company_ids:
            menus = menus.with_context(allowed_company_ids=[account.company_id.id])
        tree = menus.load_web_menus(False)
        selected = set(account.home_icon_ids.ids) if account.home_icon_mode == "selected" else None
        result = []
        for menu in tree.values():
            key = menu["xmlid"]
            if not menu["id"] or key == "vctr_home.home":
                continue
            if menu["id"] != menu["appID"] and key not in SHORTCUTS:
                continue
            if selected is not None and menu["id"] not in selected:
                continue
            model = APP_MODELS.get(key)
            if model and model in menus.env and "vctr.member" in menus.env:
                if menus.env[model]._matrix_domain("read").is_false():
                    continue
            if key == "vctr_documents.documents" and "vctr.document.item" in menus.env:
                if not menus.env["vctr.document.item"]._has_home_access():
                    continue
            result.append(menu)
        return result

    @api.depends("home_icon_ids", "home_icon_mode", "group_ids", "active")
    def _compute_home_preview(self):
        for user in self:
            if not user._origin:
                user.home_icon_preview = False
                continue
            layout = self.env["vctr.home.layout"].sudo().search([
                ("user_id", "=", user._origin.id)], limit=1).layout or {}
            hidden = set(layout.get("hidden", []))
            user.home_icon_preview = ", ".join(
                m["name"] for m in user._origin._home_apps()
                if (m["xmlid"] or str(m["id"])) not in hidden
            ) or "No icons"
