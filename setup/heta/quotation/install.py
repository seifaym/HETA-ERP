"""Install the HETA quotation email from an Odoo shell at the repository root."""
from base64 import b64encode
from pathlib import Path

assets = Path('setup/heta/quotation')
template = env.ref('sale.email_template_edi_sale').with_context(lang='en_US')
logo = b64encode((assets / 'logo.png').read_bytes()).decode('ascii')
body = (assets / 'body.html').read_text().replace('__HETA_LOGO__', logo)
subject = (assets / 'subject.txt').read_text().strip()

# The shared template also sends confirmed orders. Keep the existing order body.
boundary = '</table></div></t><t t-else="">'
original = str(template.body_html)
if 'heta-sales-letter' in original:
    _, marker, original = original.partition(boundary)
    if not marker or not original.endswith('</t>'):
        raise ValueError('Unexpected custom quotation layout')
    original = original[:-4]
condition = "object.state in ('draft','sent')"
wrapped = f'<t t-if="{condition}">{body.strip()}</t><t t-else="">{original}</t>'
template.write({'subject': subject, 'body_html': wrapped})

# Sales adds the total as a second subtitle outside the template body.
views = env['ir.ui.view']
parent = env.ref('mail.mail_notification_layout')
name = 'HETA quotation and order email header'
view = views.search([('inherit_id', '=', parent.id), ('name', '=', name)])
arch = """<xpath expr="//t[@t-set='subtitles_highlight_index']" position="before">
    <t t-if="message and 'heta-sales-letter' in (message.body or '')">
        <t t-set="subtitles" t-value="subtitles[:1] if subtitles else []"/>
        <t t-set="email_add_signature" t-value="False"/>
    </t>
</xpath>"""
if view:
    view.ensure_one().write({'arch_db': arch})
else:
    views.create({'name': name, 'type': 'qweb', 'inherit_id': parent.id, 'arch_db': arch})
env.cr.commit()
