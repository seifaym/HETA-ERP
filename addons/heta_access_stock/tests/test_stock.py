from odoo import Command
from odoo.tests import TransactionCase, tagged, new_test_user
from odoo.exceptions import ValidationError


@tagged("post_install", "-at_install")
class TestTransfer(TransactionCase):
    def test_transfer(self):
        admin = self.env.ref("base.user_admin")
        user = new_test_user(self.env, login="warehouse_app", groups="stock.group_stock_manager")
        emp = self.env["hr.employee"].create(dict(name="Warehouse", user_id=user.id))
        group = self.env["vctr.group"].with_user(admin).create(dict(
            name="Warehouse", module="stock", mode="unlimited"))
        self.env["vctr.member"].with_user(admin).create(dict(group_id=group.id, employee_id=emp.id))
        self.env["vctr.flow"].with_user(admin).create(dict(group_id=group.id, enabled=True))
        product = self.env["product.product"].create(dict(name="Stock item", is_storable=True))
        picking_type = self.env["stock.warehouse"].search([("company_id", "=", self.env.company.id)], limit=1).in_type_id
        doc = self.env["stock.picking"].with_user(admin).create(dict(
            picking_type_id=picking_type.id, location_id=picking_type.default_location_src_id.id,
            location_dest_id=picking_type.default_location_dest_id.id,
            move_ids=[Command.create(dict(product_id=product.id, product_uom_qty=1,
                location_id=picking_type.default_location_src_id.id,
                location_dest_id=picking_type.default_location_dest_id.id))]))
        doc.action_confirm()
        doc.move_ids.quantity = 1
        doc.move_ids.picked = True
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            doc.button_validate()
        case = self.env["vctr.case"].with_user(admin)._open(doc, "transfer")
        case.with_user(user).action_approve()
        doc.button_validate()
        self.assertEqual(doc.state, "done")
