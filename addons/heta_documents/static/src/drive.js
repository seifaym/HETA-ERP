import { useFileViewer } from "@web/core/file_viewer/file_viewer_hook";
import { user } from "@web/core/user";
import { Component, onWillStart, proxy } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { useService } from "@web/core/utils/hooks";

const call = (op, args = {}) => rpc("/vctr/documents", { op, company: user.activeCompany.id, ...args });

class Documents extends Component {
    static template = "heta_documents.Drive";

    setup() {
        this.viewer = useFileViewer();
        this.notify = useService("notification");
        this.s = proxy({ rows: [], parent: 0, mode: "Home", query: "", grid: true,
            selected: 0, panel: "", busy: false });
        this.tabs = {Home: "home", Recent: "clock-o", Favorites: "star", Expiry: "calendar", Trash: "trash"};
        this.buckets = ["All dated files", "Expired", "Expiring soon", "Valid"];
        onWillStart(() => this.refresh());
    }

    async refresh() {
        Object.assign(this.s, await call("list"));
        if (this.s.parent && !this.current) {
            this.go();
        }
    }

    get current() {
        return this.s.rows.find(r => r.id === this.s.parent && !r.trash);
    }

    get canAdd() {
        return this.s.mode === "Home" && !this.s.query &&
            (this.current ? this.current.level >= 2 : this.s.admin);
    }

    path(row) {
        const parts = [];
        while (row) {
            parts.unshift(row);
            row = this.s.rows.find(r => r.id === row.parent);
        }
        return parts;
    }

    bucket(row) {
        return row.days < 0 ? "Expired" : row.days <= 30 ? "Expiring soon" : "Valid";
    }

    get dated() {
        return this.s.rows.filter(r => !r.trash && r.expiry);
    }

    get visible() {
        const s = this.s;
        const q = s.query.trim().toLowerCase();
        let rows = s.rows.filter(r => r.trash === (s.mode === "Trash"));
        if (s.mode === "Expiry") {
            rows = this.dated.filter(r => !s.bucket || this.bucket(r) === s.bucket)
                .sort((a, b) => a.days - b.days);
        } else if (s.mode === "Favorites") {
            rows = rows.filter(r => r.star);
        } else if (s.mode === "Recent") {
            rows = rows.filter(r => !r.folder).sort((a,b) => b.date.localeCompare(a.date));
        } else if (s.mode === "Home" && !q) {
            rows = rows.filter(r => r.parent === s.parent);
        }
        return rows.filter(r => [r.name, r.owner, r.tags].join(" ").toLowerCase().includes(q));
    }

    go(parent = 0, mode = "Home") {
        Object.assign(this.s, { parent, mode, bucket: "", query: "", selected: 0, panel: "" });
    }

    url(row, version = row.version) {
        return "/vctr/documents/" + row.id + "/" + version + "?company=" + user.activeCompany.id;
    }

    async openFile(row) {
        const downloadUrl = this.url(row);
        const source = downloadUrl + "&preview=1";
        const text = !row.preview && /\.(txt|csv|tsv|log|md|json|xml)$/i.test(row.name);
        if (!row.preview && !text) {
            return this.panel("unavailable", row);
        }
        const response = await fetch(source, {method: text ? "GET" : "HEAD"});
        if (!response.ok || response.redirected) {
            this.notify.add("This file is unavailable. Refresh Documents and try again.", {type: "warning"});
            return;
        }
        const type = response.headers.get("Content-Type")?.split(";")[0];
        const isPdf = type === "application/pdf";
        const isImage = type?.startsWith("image/");
        if (!text && !isPdf && !isImage) {
            return this.panel("unavailable", row);
        }
        let defaultSource = source;
        if (isPdf) {
            defaultSource = "/web/static/lib/pdfjs/web/viewer.html?file=" +
                encodeURIComponent(new URL(source, window.location.origin).href) + "#pagemode=none";
        } else if (text) {
            defaultSource = URL.createObjectURL(new Blob([await response.blob()], {
                type: "text/plain;charset=utf-8",
            }));
        }
        const file = {name: row.name, downloadUrl, defaultSource, isViewable: true,
            isImage, isPdf, isText: text};
        this.viewer.open(file, [file], {
            onCloseCallback: () => {
                if (text) {
                    URL.revokeObjectURL(defaultSource);
                }
            },
        });
    }

    size(n) {
        return n < 1048576 ? Math.ceil(n / 1024) + " KB" : (n / 1048576).toFixed(1) + " MB";
    }

    async change(op, key, args = {}) {
        await call(op, { key, ...args });
        this.s.panel = "";
        await this.refresh();
    }

    async panel(op, row) {
        const s = this.s;
        s.row = row;
        s.value = row?.[op === "tags" ? "tags" : "name"] || "";
        if (op === "permissions") {
            Object.assign(s, await call(op, {key: row.id}));
        } else if (op === "history") {
            s.history = await call(op, {key: row.id});
        } else if (op === "move") {
            s.targets = s.rows.filter(r => r.folder && !r.trash && r.level >= 2 &&
                r.id !== row.parent && !this.path(r).includes(row));
            s.value = "";
        }
        s.panel = op;
    }

    askExpiry(row, uploading = false) {
        Object.assign(this.s, {row, panel: "Expiry date", choice: !uploading && !row.expiry ? "yes" : "", value: row.expiry || "", uploading});
    }

    closePanel() {
        this.s.panel = "";
        this.resolveExpiry?.(null);
        this.resolveExpiry = null;
    }

    readFile(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(",")[1]);
            reader.onerror = () => reject(reader.error);
            reader.readAsDataURL(file);
        });
    }

    async submit(form) {
        const s = this.s;
        if (s.panel === "Expiry date") {
            const data = s.choice === "yes" ? s.value : false;
            if (!s.uploading) {
                if (!s.row.expiry) {
                    return this.change("set_expiry", s.row.id, {expiry: data});
                }
                const file = form.elements.replacement.files[0];
                if (!file?.size || file.size > 25 * 1024 * 1024) {
                    this.notify.add("Choose a nonempty document up to 25 MB.", {type: "warning"});
                    return;
                }
                const key = s.row.id;
                return this.change("set_expiry", key, {expiry: data, data: await this.readFile(file)});
            }
            this.resolveExpiry(data);
            this.closePanel();
            return;
        }
        if (s.panel === "permissions") {
            return this.change("share", s.row.id, {data: s.restricted ? s.grants : null});
        }
        return this.change(s.panel, s.row?.id || 0, {
            parent: s.panel === "move" ? Number(s.value) : s.parent, name: s.value,
        });
    }

    grant(k, ev) {
        const level = Number(ev.target.value);
        if (level) {
            this.s.grants[k] = level;
        } else {
            delete this.s.grants[k];
        }
    }

    async upload(files, key = 0) {
        const parent = this.s.parent;
        if (this.s.busy || this.s.panel || (!key && (!this.canAdd || !parent))) {
            return;
        }
        this.s.busy = true;
        try {
            for (const file of Array.from(files)) {
                if (!file.size || file.size > 25 * 1024 * 1024) {
                    this.notify.add(file.name + " must be nonempty and at most 25 MB.", {type:"warning"});
                    continue;
                }
                let expiry;
                if (!key) {
                    expiry = await new Promise(resolve => {
                        this.resolveExpiry = resolve;
                        this.askExpiry({name: file.name}, true);
                    });
                    if (expiry === null) {
                        continue;
                    }
                }
                const data = await this.readFile(file);
                await call(key ? "replace" : "upload", {key, parent, name: file.name, data, expiry});
            }
        } finally {
            this.s.busy = false;
            await this.refresh();
        }
    }
}
registry.category("actions").add("heta_documents.drive", Documents);
