"""Run from the repository root in an Odoo shell for the HETA database."""
from pathlib import Path

from odoo.tools.binary import BinaryBytes

assets = Path('setup/heta/branding')
company = env.ref('base.main_company')
if company.id != 1 or company.name != 'HETA':
    raise ValueError('Expected HETA as the main company with ID 1')

company.write({
    'logo': BinaryBytes((assets / 'HETA_Primary.png').read_bytes()),
    'primary_color': '#102137',
    'secondary_color': '#D65A1F',
})

views = env['ir.ui.view']
for name, parent in [('rise_login', env.ref('web.login_layout')), ('rise_invoice', False), ('rise_binding', env.ref('web.external_layout'))]:
    key = 'heta.' + name
    view = views.search([('key', '=', key)])
    values = {
        'name': key,
        'key': key,
        'type': 'qweb',
        'arch_db': (assets / (name + '.xml')).read_text(encoding='utf-8'),
        'inherit_id': parent and parent.id,
    }
    if view:
        view.ensure_one().write(values)
    else:
        views.create(values)

env.cr.commit()
