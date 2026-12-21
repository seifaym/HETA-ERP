# VCTR Procurement

Install `vctr_procurement` in Odoo 20. It depends on VCTR Access and Odoo
Alternative Purchase Orders. It renames the existing Purchase menu to
Procurement. The existing purchase order confirmation policies remain in use.

1. Open Purchase Requests as an internal user. Enter the required date,
   justification, items and estimated unit costs in company currency.
   Attach supporting documents in the chatter and submit.
2. Review under Procurement → Dashboard → Pending approval. When VCTR
   employee authority is enabled the purchase route uses the requester's
   estimated total. A missing eligible reviewer blocks submission. Otherwise
   another purchase manager can approve or return the request.
3. Under Ready for sourcing, select suppliers and create draft RFQs once.
   Review delivery dates, taxes, prices and terms before sending. RFQ prices
   come from Odoo purchase pricing, not employee estimates.
4. Open the linked RFQs to enter offers. Use Compare quotations on the
   request for Odoo's alternative line comparison. Confirm the selected RFQ
   using the normal PO approval process. The employee can see order progress
   without access to supplier quotations.

Internal employees can access their own requests. Purchase users can read
requests in their allowed companies and source approved requests. Dashboard
counts use accessible records, including orders created outside this module.
The app does not enforce quote minimums, budget reservations or stock checks.
