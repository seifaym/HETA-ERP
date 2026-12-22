import { Component, onWillStart, proxy } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";

const defaults = () => ({ order: [], hidden: [], theme: "Lilac", columns: 4 });
const shortcuts = ["heta_employee.menu_people", "heta_people.my"];
const icons = {
    "heta_documents.documents": "documents",
    "heta_employee.menu_people": "people",
    "heta_people.my": "self",
};

class Home extends Component {
    static template = "heta_home.Home";
    setup() {
        this.menu = useService("menu");
        this.orm = useService("orm");
        this.company = user.activeCompany.name;
        this.s = proxy({ ...defaults(), editing: false, saving: false, query: "" });
        onWillStart(async () => {
            const [layout, ids] = await Promise.all([
                this.orm.call("vctr.home.layout", "load_layout", []),
                this.orm.call("vctr.home.layout", "home_icons", []),
            ]);
            this.allowed = new Set(ids);
            this.saved = { ...defaults(), ...layout };
            Object.assign(this.s, this.saved);
        });
    }

    get apps() {
        const roots = this.menu.getApps().filter(m => m.xmlid !== "heta_home.home" && m.actionID);
        const firstAction = menu => {
            if (menu.actionID) {
                return menu;
            }
            for (const id of menu.children) {
                const child = firstAction(this.menu.getMenu(id));
                if (child) {
                    return child;
                }
            }
        };
        const extra = this.menu.getAll().filter(m => shortcuts.includes(m.xmlid));
        const apps = [...roots, ...extra].filter(m => this.allowed.has(m.id)).map(menu => {
            const key = menu.xmlid || String(menu.id);
            let src = menu.webIconData;
            if (icons[key]) {
                src = "/heta_home/static/src/" + icons[key] + ".svg";
            } else if (src && !src.startsWith("data:") && !src.startsWith("/web/")) {
                const mime = src.startsWith("P") ? "svg+xml" : "png";
                src = "data:image/" + mime + ";base64," + src.replace(/\s/g, "");
            }
            return {key, src, menu: firstAction(menu), name: menu.name};
        }).filter(app => app.menu);
        const rank = key => {
            const index = this.s.order.indexOf(key);
            return index < 0 ? Infinity : index;
        };
        return apps.sort((a,b) => rank(a.key) - rank(b.key));
    }

    get visible() {
        const q = this.s.query.trim().toLowerCase();
        return this.apps.filter(a => this.s.editing ||
            (!this.s.hidden.includes(a.key) && a.name.toLowerCase().includes(q)));
    }

    move(key, index) {
        const order = this.apps.map(a => a.key);
        if (!order.includes(key) || index < 0 || index >= order.length) {
            return;
        }
        order.splice(order.indexOf(key), 1);
        order.splice(index, 0, key);
        this.s.order = order;
    }

    toggle(key) {
        this.s.hidden = this.s.hidden.includes(key)
            ? this.s.hidden.filter(k => k !== key) : [...this.s.hidden, key];
    }

    async save() {
        const { order, hidden, theme, columns } = this.s;
        this.s.saving = true;
        try {
            await this.orm.call("vctr.home.layout", "save_layout", [order, hidden, theme, columns]);
            this.saved = { order, hidden, theme, columns };
            this.s.editing = false;
        } finally {
            this.s.saving = false;
        }
    }

    reset() {
        Object.assign(this.s, defaults());
    }
}
registry.category("actions").add("heta_home.launcher", Home);
