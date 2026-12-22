from psycopg2.extras import Json
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    tasks = api.Environment(cr, SUPERUSER_ID, {})["vctr.planning.task"]
    for source in tasks.search([("advanced_days", ">", 0)]):
        # Older versions kept only the number of days saved on the source.
        # Recover matching shifts without guessing where dates were edited.
        shifts = {}
        queue = [source.id]
        while queue:
            parent_id = queue.pop()
            for child in tasks.search([("predecessor_id", "=", parent_id),
                                       ("company_id", "=", source.company_id.id)]):
                if (child.original_deadline and
                        (child.original_deadline - child.deadline).days == source.advanced_days):
                    shifts[str(child.id)] = source.advanced_days
                    queue.append(child.id)
        cr.execute("UPDATE vctr_planning_task SET schedule_shifts = %s WHERE id = %s",
                   (Json(shifts), source.id))
        source.invalidate_recordset(["schedule_shifts"])
        if source.state != "done":
            source._restore_schedule()
