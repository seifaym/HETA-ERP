# HETA People Operations

Install heta_people with the matching heta_access release. It installs Odoo Attendance.
Use Employees → People Operations → Workforce Overview for the current company.
Counts follow the viewer's employee access. HR service requests use their own company and HR rules.

## Initial setup

1. In Employees, open a profile and choose Office staff or Site team under Overview.
2. Under Compensation enter the monthly package breakdown, monthly provisions, working days per month and hours per day.
   The contract wage is a fallback when the breakdown totals zero. Leave provisions at zero if already included.
   Employees administrators can see monthly costs and rates. Missing days or hours prevent employee allocations.
3. Open Labour Allocations, or Labour on a project or quotation. Enter hours per person.
   Use one employee per entry, or select a subcontractor, crew size and hourly rate per worker.
   Saving captures the current rate in company currency, even for backdated entries.
   Actual entries require a project. Estimates and actuals are separate. These entries do not post accounting entries,
   change selling prices, or import attendance automatically.
4. Set mandatory categories by job in document categories. On a saved file, Read document runs locally on macOS
   with Swift and Vision. Review the first two PDF pages or image and confirm any proposed details.
5. In Access & Approvals, an administrator creates an HR approval group and adds authorized HR reviewers.
   Enable HR service request for the group under workflows. An enabled HR default also applies.
   Employees submit under Employees → My HR → My Requests. Decisions do not change compensation, leave or accounts.
6. In Lifecycle tasks select Asset to record issue and return details. Prepare exit checklist on Overview creates
   six sign-off tasks plus the existing exit tasks. HR assigns the owners. Clearance is a checklist indicator.
   HR can also complete tasks. Account revocation is independent.

## Verification

Run Odoo tests on an isolated database with the four modules installed using
`--test-tags /heta_people,/heta_access,/heta_employee,/heta_sale_approval`.
