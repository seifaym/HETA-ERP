# HETA Employee Management for Odoo 20

Install `vctr_employee` alongside the updated `vctr_sale_approval` code, first on a copy of the target database. It installs Employees, Time Off, Maintenance integration, Purchase, Expenses and HETA Sales Approvals as dependencies. Check existing users' default Odoo groups after installing new applications.

## Initial setup

1. In Settings, assign the **HETA Managing Director** group to the authorized internal account. Use a separate HR Officer account for proposals. The director group includes HR Officer. Review all effective HR Officer memberships, including those implied by other apps, before uploading confidential records. Like other Odoo data, privileged superuser access is outside employee access rules.
2. Open **Employees → People Operations → Document categories**. Mark categories required for every employee. Categories are shared across companies. The **Employee overview** lists employees missing required categories even when no files have been uploaded.
3. Set the employee's job, company, manager and internal user on the standard employee form. Under **Access & Authority**, add an assignment proposal. The approved reporting line remains in use until a replacement assignment is approved.
4. In **People Operations → Authority requests**, create one position template per job and application. Use employee overrides for exceptions and Restore position default to remove them. Saving submits a request. Only the built-in Administrator account with Settings access may approve or reject assignments, templates, overrides, restorations and delegations, including its own proposals. Departures and company routing changes require a separate Managing Director. Use the previous request link to compare revisions.
5. Review assignments, limits, currency rates, alternate approvers and open transactions before approving **Enable financial routing for company**. Routing is off by default. Approving access changes updates groups immediately for assigned users independently of the routing switch. No financial amounts are seeded.
6. Verify separate users can submit and review a representative order and expense. Keep scheduled actions enabled. Review blocked activities and scheduled action errors.

## Permissions and routing

| Application | Supported roles in addition to None |
| --- | --- |
| Sales and CRM | User, Supervisor, Approver, Manager |
| Purchase | User, Approver, Manager |
| Expenses | Approver, Supervisor, Manager |
| Accounting | Viewer, User, Manager |
| Employees, Time Off, Inventory, Projects | User, Manager |

Inventory and Projects require the corresponding installed apps. Roles map to native Odoo groups. Sales supervisors and approvers have all-document visibility. Purchase approvers have buyer permissions plus the assigned review action. Expenses use standard employee self-service. None removes the groups managed for that app. It cannot revoke baseline access or unrelated groups. Conflicting implied groups and multi-company group changes are blocked. Odoo administrators retain their native technical controls.

Financial authority also requires an Approver or Manager role and a positive limit or Unlimited. Routing uses the Sales submitter, purchase creator and expense employee. Each transaction starts with the module alternate or approved manager, then moves up approved reporting lines. The amount includes taxes and is compared in company currency. A delegate must qualify independently and cannot receive approvals beyond the delegator's authority. Both dates are inclusive. One approved delegation per employee and module applies at a time. A replacement supersedes the previous delegation immediately.

Blocked requests go to a director for investigation. The director still needs a valid route to approve. Open activities are refreshed every five minutes. Disabling routing by approved request restores native Purchase and Expense rules and the original HETA company Sales approver. It does not undo group assignments.

## HR operations

- Use **Documents** for confidential files. Files are kept in database binary fields. Existing standard ID and licence attachments remain in their original locations. Renew archives the previous entry and creates a new record awaiting files. Daily in-app reminders run 90, 60, 30 and 7 days before expiry.
- **Compensation** records monthly components on the employment version. The calculated package is independent of the contractual wage and does not run payroll. Banking, contracts, time off, equipment and the organization chart use standard Odoo features.
- Add onboarding or offboarding checklists once per employee. Assign tasks and record equipment or vehicle returns. Use Maintenance for actual equipment assignments. Assigned users can complete their own tasks. HR assigns reviews and only the assigned reviewer and HR can access them.
- Schedule departure through an authority proposal with a timestamp and handover notes. Select an approved successor to receive open tasks and approval routing. Update reporting lines for remaining personnel. Immediate departures run at approval. Future departures run on the first five-minute scheduled check after the timestamp. Shared, administrator and director accounts require separate administrative handling. Check account deactivation and review any errors in the Odoo log.

## Verification

Run on a dedicated test database with Chrome and websocket-client available for browser checks.

```sh
.venv/odoo/bin/python odoo-bin -c odoo.conf -d TEST_DB --db-filter='^TEST_DB$' \
  -i vctr_employee -u vctr_employee,vctr_sale_approval --stop-after-init \
  --test-tags /vctr_employee,/vctr_sale_approval --max-cron-threads=0 --http-port=8089
```
