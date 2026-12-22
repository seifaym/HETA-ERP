def migrate(cr, version):
    cr.execute("""
        UPDATE vctr_planning_task SET original_deadline = deadline
        WHERE original_deadline IS NULL
    """)
