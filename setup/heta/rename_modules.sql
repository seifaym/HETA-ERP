-- Run once with Odoo stopped and a backup of the database and filestore.
-- psql -v ON_ERROR_STOP=1 -d DATABASE -f setup/heta/rename_modules.sql
-- Then upgrade the installed heta_* modules before restarting Odoo.
BEGIN;
DO $$
DECLARE
    suffix text;
    old_name text;
    new_name text;
BEGIN
    FOREACH suffix IN ARRAY ARRAY['access','access_stock','documents','employee',
            'home','people','planning','procurement','sale_approval']
    LOOP
        old_name := 'vctr_' || suffix;
        new_name := 'heta_' || suffix;
        IF EXISTS (SELECT FROM ir_module_module WHERE name = new_name) THEN
            RAISE EXCEPTION 'Module % already exists', new_name;
        END IF;
        UPDATE ir_module_module SET name = new_name WHERE name = old_name;
        UPDATE ir_module_module_dependency SET name = new_name WHERE name = old_name;
        UPDATE ir_model_data SET name = 'module_' || new_name
            WHERE module = 'base' AND name = 'module_' || old_name;
        UPDATE ir_model_data SET module = new_name WHERE module = old_name;
        UPDATE ir_ui_view SET key = replace(key, old_name || '.', new_name || '.')
            WHERE starts_with(key, old_name || '.');
        UPDATE ir_ui_menu SET web_icon = replace(web_icon, old_name || ',', new_name || ',')
            WHERE starts_with(web_icon, old_name || ',');
        IF to_regclass('vctr_home_layout') IS NOT NULL THEN
            UPDATE vctr_home_layout SET layout = replace(layout::text, '"' || old_name || '.', '"' || new_name || '.')::jsonb
                WHERE strpos(layout::text, '"' || old_name || '.') > 0;
        END IF;
    END LOOP;
END $$;
COMMIT;
