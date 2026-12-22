# HETA Planning

Install **HETA Planning** from Apps after updating the apps list. For accounts with a custom Home selection, include Planning in their selected icons.

Choose **Planning → New**, enter a title, employee, start date and inclusive deadline, then save. Click a row to change dates, notes or status. Use the arrows to move two weeks at a time. Earlier and Later identify tasks outside the visible period. Search by title or employee, or filter by My tasks, Open or Overdue. The pager covers 100 tasks at a time.

Internal users can create tasks and edit tasks they created, assigned or are assigned through their linked employee. Reassignment can remove the previous assignee's access. Settings administrators can manage and delete all tasks in enabled companies. Employees without a login can be scheduled but cannot use My tasks.

Planning assignments appear in the employee’s To-do app. HR checklists remain separate. Dates are calendar days. Weekend shading is visual only. Assignments do not reserve hours, check leave or send reminders.

## Dependencies and performance

Select one optional **Depends on** task. Plan the successor to start on or after its predecessor's scheduled finish. A linked task cannot move to In progress or Done until its predecessor is Done. Circular links are rejected.

Marking a task Done records today's date. Each calendar day saved against its current deadline moves planned or blocked successors forward by one day, including later links in the chain. Duration is preserved. The first successor cannot move before today. Work already underway stays in place. Late finishes do not push dates back. Reopening clears the completion date and reverses the days moved for each still-linked successor. The form adjusts an early start to the predecessor’s deadline or actual completion date, preserving duration. A same-day handoff is allowed.

The dashboard covers all accessible tasks across pages, independent of chart filters. Completed tasks are compared with the deadline at creation (or at upgrade for existing records). Open and overdue compares the current deadline with today. Select any dashboard card to see its tasks and open individual records. Choose Planning in the breadcrumb to return. Done tasks leave the chart and return if reopened.

## Deleting a task

Settings administrators can open any task in their enabled companies, including completed tasks through the dashboard, and choose **Delete**. Review the task name, predecessor and directly dependent tasks. Cancel to keep everything or choose **Delete permanently** to remove only the selected task. Its successors become independent and retain their dates and status. If the listed relationships change during review, reopen the dialog before confirming.

## Employee to-dos

Upgrade HETA Planning to 1.6 to install Odoo To-do and populate open assignments. Give employees access to To-do. An employee needs an active internal login with access to the assignment company. Linking a login later also synchronizes assignments.

Planning controls the title, assignee and deadline. The to-do is due at 23:59 in the employee’s time zone. Planning notes and dependency details stay in Planning. Marking a to-do Done completes the assignment subject to dependency checks. Reopening it returns the assignment to Planned. Reassignment or deletion archives the old to-do and disconnects it so personal notes stay with the original employee.

## Reviewing completed work

When an employee marks work Done, Odoo notifies the person who most recently assigned it using their inbox or email preferences. For assignments predating version 1.6 the creator is used until the next reassignment. No separate approval is required.

Open the completed task in Planning and choose **Return for changes**. Enter what is missing and choose **Return and notify**. The employee receives the feedback and the same to-do reopens. Planning returns to Planned and reverses early-completion schedule changes. Completing the work again sends a new notification.
