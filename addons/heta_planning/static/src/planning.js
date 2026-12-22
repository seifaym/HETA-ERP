import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { listRendererProps } from "@web/views/list/list_renderer";

const { DateTime } = luxon;

class Planning extends Component {
    static template = "heta_planning.Chart";
    props = useProps(listRendererProps);
    window = proxy({ start: DateTime.now().startOf("week").toISODate() });

    setup() {
        const orm = useService("orm");
        this.action = useService("action");
        onWillStart(async () => {
            this.totals = await orm.call("vctr.planning.task", "dashboard", []);
        });
    }

    move(days) {
        this.window.start = DateTime.fromISO(this.window.start).plus({ days }).toISODate();
    }

    get chart() {
        const start = DateTime.fromISO(this.window.start);
        const today = DateTime.now().startOf("day");
        const days = Array.from({ length: 14 }, (_, i) => start.plus({ days: i }));
        const rows = this.props.list.records.map((record) => {
            const { start_date, deadline, state } = record.data;
            const left = Math.max(0, Math.round(start_date.diff(start, "days").days));
            const end = Math.min(14, Math.round(deadline.diff(start, "days").days) + 1);
            return {
                record, left, end,
                late: state !== "done" && deadline < today,
                dates: start_date.toFormat("dd MMM yyyy") + " – " + deadline.toFormat("dd MMM yyyy"),
                label: this.props.list.fields.state.selection.find(([key]) => key === state)?.[1],
            };
        });
        return { days, rows, today, title: start.toFormat("dd MMM yyyy") + " – " + days[13].toFormat("dd MMM yyyy") };
    }

    today() {
        this.window.start = DateTime.now().startOf("week").toISODate();
    }
}

registry.category("views").add("heta_planning", { ...listView, Renderer: Planning });
