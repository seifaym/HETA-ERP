"""Run in Odoo shell from the project root."""
fields = env['ir.model.fields']
model = env.ref('sale.model_sale_order')
for name, label, attrs in [
    ('x_heta_attention_contact_id', 'Attention contact',
     dict(ttype='many2one', relation='res.partner', on_delete='set null')),
    ('x_heta_attention_name', 'Attention name', dict(ttype='char')),
]:
    if not fields.search_count([('model_id', '=', model.id), ('name', '=', name)]):
        fields.create(dict(model_id=model.id, name=name, field_description=label,
                           state='manual', copied=False, **attrs))


def install_view(key, parent, arch):
    views = env['ir.ui.view']
    base = env.ref(parent)
    values = dict(name=key, key=key, type=base.type, model=base.model,
                  inherit_id=base.id, arch_db=arch)
    view = views.search([('key', '=', key)])
    if view:
        view.ensure_one().write(values)
    else:
        views.create(values)


install_view('heta.quotation_attention_form', 'sale.view_order_form', """
<xpath expr="//group[@name='partner_details']/field[@name='partner_id']" position="after">
    <label for="x_heta_attention_contact_id" string="Attention"
           invisible="company_id != 1 or state not in ('draft', 'sent')"/>
    <div class="d-flex gap-2 align-items-baseline" invisible="company_id != 1 or state not in ('draft', 'sent')">
        <field name="x_heta_attention_contact_id" placeholder="Select contact"
               domain="[('is_company', '=', False), ('type', '=', 'contact')]"
               options="{'no_create': True}" invisible="x_heta_attention_name"/>
        <span class="text-muted" invisible="x_heta_attention_contact_id or x_heta_attention_name">or</span>
        <field name="x_heta_attention_name" placeholder="Type a name"
               invisible="x_heta_attention_contact_id"/>
    </div>
</xpath>
""")

install_view('heta.quotation_attention_line', 'base.contact_name', """
<xpath expr="//div[@t-if]" position="after">
    <div t-if="options.get('heta_attention')" class="text-break">
        <strong>Attention:</strong> <span t-out="options['heta_attention']"/>
    </div>
</xpath>
""")

install_view('heta.quotation_pdf', 'sale.report_saleorder_document', """
<data>
    <xpath expr="//t[@t-set='address']" position="before">
        <xpath expr="//t[@t-set='is_proforma']" position="move"/>
        <t t-set="heta_quote" t-value="doc.company_id.id == 1 and doc.state in ('draft', 'sent') and not is_proforma"/>
    </xpath>
    <xpath expr="//t[@t-set='address']/div[@t-field='doc.partner_id']" position="attributes">
        <attribute name="t-options-heta_attention">heta_quote and (doc.x_heta_attention_contact_id.name or (doc.x_heta_attention_name or '').strip())</attribute>
    </xpath>
    <xpath expr="//t[@t-call='web.external_layout']" position="before">
        <t t-if="heta_quote">
            <t t-set="quotation_heading" t-value="layout_document_title"/>
            <t t-set="layout_document_title">
                <span class="d-block text-center" t-out="quotation_heading"/>
            </t>
        </t>
    </xpath>
    <xpath expr="//t[@t-call='web.external_layout']" position="attributes">
        <attribute name="custom_layout_address">heta_quote</attribute>
    </xpath>
</data>
""")
env.cr.commit()
