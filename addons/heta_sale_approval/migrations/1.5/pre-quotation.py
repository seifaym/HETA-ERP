def migrate(cr, version):
    # Keep the existing columns and values on databases using the former shell installer.
    cr.execute("""
        UPDATE ir_model_fields SET state = 'base'
         WHERE model = 'sale.order' AND state = 'manual'
           AND name IN ('x_heta_attention_contact_id', 'x_heta_attention_name')
    """)
    cr.execute("""
        UPDATE ir_ui_view SET active = FALSE
         WHERE key IN ('heta.quotation_attention_form', 'heta.quotation_attention_line', 'heta.quotation_pdf')
    """)
