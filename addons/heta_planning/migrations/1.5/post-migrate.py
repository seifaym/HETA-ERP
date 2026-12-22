from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["vctr.planning.task"].search([("state", "!=", "done")])._sync_todos()
