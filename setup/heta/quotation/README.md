Run from the repository root in the Odoo Python environment.

    ./odoo-bin shell -c odoo.conf -d heta_erp --no-http < setup/heta/quotation/install.py

This updates the English Sales: Send Quotation template and its notification header.
Draft and sent quotations use the HETA signature and omit the total. The installer
retains the existing order body and uses the standard Odoo order subject format.
It leaves PDF reports and other templates alone.
