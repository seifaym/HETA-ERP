from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"lang": "en_US"})
    # These records are loaded with noupdate. Preserve custom names.
    for key, label in (
        ("po_review", "purchase review"),
        ("cron_document", "document monitoring"),
        ("cron_authority", "authority monitoring"),
    ):
        record = env.ref(f"heta_employee.{key}", raise_if_not_found=False)
        if record and record.name == f"VCTR {label}":
            record.name = f"HETA {label}"
