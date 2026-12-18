# VCTR Access & Approvals

Open **Access & Approvals → Approval groups** as the built-in Administrator with Settings access. Installation creates no memberships, active workflows or sample financial limits.

## Example setup

1. Create **Sales Managers**, choose Sales / CRM, select a method and enter a group limit in company currency or select Unlimited. The default reminder interval is 24 hours. Self-approval is off.
2. Under Permissions, retain the existing Odoo role or select a native role. Save the group. Add members using the Members tab or **Employees → Management → Employee → Access & Authority**. Use the employee's active single-company login. Set a sequence number, an optional limit and an optional self-approval exception. Saving changes access immediately, even with financial workflows off.
3. Choose **Approval workflows → New**, select the group, choose a specific transaction or Application default, then enable it. For Sales, start with Quotation and Sales order. An application default covers CRM wins as well. Discount, below-cost and cancellation rules require explicit workflows.
4. In **Waiting for me**, open the source transaction before approving. Return for correction or reject with a reason. Returned Sales documents go back to draft, including orders requiring a fresh quotation review. Rejected requests are closed. Changed terms require a new request.
5. The dashboard groups requests by status. Use the filters for pending, overdue and escalated items. Pivot totals show review amounts per company and transaction stage. Do not add quotation and order totals together as revenue.

## How routing works

- Any one completes on the first approval. All requires every eligible reviewer. Sequential requests one decision at a time in ascending sequence, breaking ties by membership ID.
- Eligible reviewers must have read access, plus write access on Sales, Purchase or Expenses. They must satisfy the relevant group's limit. Self-approval requires an explicit allowance and a recorded vote. Delegates must be eligible members of the same group during the inclusive date range.
- Escalate immediately if no member qualifies. Choose Block, a higher group in the application or a designated manager with eligible membership in the application. Overdue reviews generate reminders only. Email delivery depends on a working Odoo outgoing mail configuration and a user email address.
- The administrator or requester can withdraw a pending review. For changed membership or limits, use **Actions → Request group approval** to refresh a stale route. Earlier decisions remain in the audit log. Disable a membership to remove it. Resolve pending reviews before disabling their workflow.
- Without an enabled workflow, native and existing VCTR approval paths apply. Changing the approver for one event leaves unrelated events alone. The administrator retains control over authority proposals.

## Transaction entry points

| Application | Entry point |
| --- | --- |
| Sales | Request quotation and request order buttons start reviews. For optional discount, negative margin or cancellation clearance, use the Actions menu first. |
| Purchase and Expenses | Confirm the purchase or submit the expense. Final group approval completes the native action. |
| CRM, Accounting, Projects, Employees, Time Off | On the saved record use Actions → Request group approval, then perform the original action after approval. Covers winning an opportunity, posting invoices, bills, manual journal entries and payments, completing tasks, employee archiving and leave validation. Scheduled departures follow the existing director-controlled process. |
| Inventory | The optional vctr_access_stock bridge applies to transfer validation when Inventory is installed. Request approval with transfer quantities already entered. |

Accounting defaults can block automatic postings that have no prior review. Start with specific document types and draft payments. Test recurring jobs, imports and integrations before enabling an application-wide accounting default.

## Access boundaries

Role changes apply native Odoo groups. Standard application access remains the upper bound. A checked box permits that operation only if Odoo also permits it. The matrix restricts primary business records and their supported lines, not every app model or external integration. Export controls apply to native record exports. Odoo superuser actions are privileged. Time Off officer roles may imply access to confidential HR information.

Custom member permissions precede group defaults. Lower priority numbers win, followed by the oldest group. Active individual role overrides on approved employee assignments take precedence over group roles. Financial limits remain independent for each membership. Own and Team use the responsible user, employee, assignees or accounting record creator. Team includes reporting descendants. All remains subject to company and native record rules.

Administrator changes are logged. Approval history includes participants, sequence, amounts, decisions, timestamps, comments and the source record. Notifications use in-app activities and queued Odoo emails.

## Roles across applications

Open **Access & Approvals → Roles** as Administrator. Use **Add installed modules** for a starting matrix. Each row covers one application. Choose its Odoo role, permitted operations, visibility, approval groups and limit. Keep Odoo role leaves underlying permissions in place. Checkboxes restrict the native role. Checking Approve alone does not add an employee to a review route. Select the relevant groups and enable their workflows separately.

Save the draft and choose **Preview changes → Apply changes** to publish. The preview identifies affected employees, the effective rule per application, direct and inherited memberships, limits and native group gains or losses. Pending edits have no effect until published. If the configuration changes before confirmation, preview it again.

Use **Assign to employee** on a published role or **Employees → Management → employee → Access & Authority → Manage roles**. Include every role the employee should keep. Remove a tag to unassign. Preview and apply. Members require active single-company internal accounts. Remove assignments before moving accounts or companies.

Individual membership permission overrides take priority, followed by published roles (lowest priority number first, then oldest role), then group defaults. Approved employee native role overrides remain in force. For limits, an individual membership limit wins, then the highest priority role including that particular group, then the group default. Separate groups can have separate limits.

Manual group memberships survive removal. Memberships created solely through a role are disabled when the last role granting them is removed. Use **Keep membership independently** to retain one directly. Explicitly disabled direct memberships stay disabled. The audit log records changes. Removing the last managed native role restores the original application groups or current approved employee policy. Review implied access carefully, especially for confidential HR records.
