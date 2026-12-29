import base64
import binascii

from odoo import fields, http, models
from odoo.exceptions import AccessError, UserError
from odoo.http import request
from odoo.tools.mimetypes import guess_mimetype


VIEW, ADD, EDIT, MANAGE = range(1, 5)
LIMIT = 25 * 1024 * 1024
PREVIEW = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"}


# Deliberately no generic ORM access. The controller exposes only checked operations.
class Item(models.Model):
    _name = "vctr.document.item"
    _description = "Shared drive item"
    _order = "folder desc, name, id"

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, index=True)
    parent_id = fields.Many2one("vctr.document.item", index=True, ondelete="restrict")
    folder = fields.Boolean()
    restricted = fields.Boolean()
    grants = fields.Json()
    deleted = fields.Boolean()
    stars = fields.Many2many("res.users")
    current_id = fields.Many2one("vctr.document.version")
    tags = fields.Char()

    def _has_home_access(self):
        drive = Drive(self.env)
        if drive.admin:
            return True
        folders = drive.items.search([
            ("company_id", "=", drive.company.id), ("folder", "=", True),
            ("restricted", "=", True),
        ])
        for folder in folders:
            level, hidden = drive.access(folder)
            if level and not hidden:
                return True
            if level >= EDIT and folder.deleted and not drive.access(folder.parent_id)[1]:
                return True
        return False

    _siblings = models.UniqueIndex(
        "(company_id, COALESCE(parent_id, 0), lower(name)) WHERE deleted IS NOT TRUE",
        "This name is already in use.",
    )


class Version(models.Model):
    _name = "vctr.document.version"
    _description = "Document revision"
    _order = "id desc"

    item_id = fields.Many2one("vctr.document.item", required=True, index=True)
    data = fields.Binary(required=True)
    size = fields.Integer()
    mime = fields.Char()
    # Keep legacy unpublished files out of version history and downloads.
    staged = fields.Boolean()


def clean(name):
    if (not isinstance(name, str) or not name.strip() or len(name) > 240
            or name.strip() in (".", "..") or any(c in "/\\" or ord(c) < 32 for c in name)):
        raise UserError("Enter a valid name of up to 240 characters without slashes.")
    return name.strip()


class Drive:
    def __init__(self, env):
        if not env.user._is_internal():
            raise AccessError("An internal login is required.")
        self.company = env.company
        self.uid = env.uid
        self.admin = env.user.has_group("base.group_system")
        self.items = env["vctr.document.item"].with_context({}, image_no_postprocess=True).sudo()
        self.versions = env["vctr.document.version"].with_context({}, image_no_postprocess=True).sudo()
        grants = env["vctr.grant"].sudo().search([
            ("company_id", "=", self.company.id), ("user_id", "=", self.uid),
            ("employee_id.active", "=", True), ("employee_id.user_id", "=", self.uid),
        ])
        self.keys = ["all", f"u{self.uid}", *(f"r{i}" for i in grants.profile_id.ids)]
        self.cache = {}

    def access(self, item):
        if not item:
            return (MANAGE if self.admin else VIEW, False)
        if item.id not in self.cache:
            level, hidden = self.access(item.parent_id)
            if item.company_id != self.company:
                raise AccessError("Wrong company.")
            if item.restricted and not self.admin:
                level = max((item.grants or {}).get(k, 0) for k in self.keys)
            self.cache[item.id] = level, hidden or item.deleted
        return self.cache[item.id]

    def require(self, key, minimum=VIEW, trash=False):
        if type(key) is int and key > 0:
            item = self.items.browse(key).exists()
            if item:
                level, hidden = self.access(item)
                if level >= minimum and (not hidden or (
                        trash and item.deleted and not self.access(item.parent_id)[1])):
                    return item
        raise AccessError("This item is unavailable.")

    def folder(self, key):
        if key == 0 and self.admin:
            return self.items
        parent = self.require(key, ADD)
        if not parent.folder:
            raise UserError("Choose a folder.")
        return parent

    def listing(self):
        rows = []
        today = fields.Date.context_today(self.items.with_context(tz="Asia/Dubai"))
        for item in self.items.search([("company_id", "=", self.company.id)]):
            level, hidden = self.access(item)
            parent_level, parent_hidden = self.access(item.parent_id)
            if not level or parent_hidden or (hidden and level < EDIT):
                continue
            v = item.current_id
            owned = item.create_uid.id == self.uid
            rows.append(dict(id=item.id, name=item.name, folder=item.folder,
                             parent=(item.parent_id.id or 0) if parent_level else 0,
                             level=level, trash=hidden, star=self.uid in item.stars.ids,
                             tags=item.tags or "", owner=item.create_uid.name,
                             days=(item.expiry - today).days if item.expiry else None,
                             expiry=item.expiry and str(item.expiry),
                             owned=owned,
                             date=str(v.create_date if v else item.create_date),
                             size=v.size or 0, version=v.id, preview=v.mime in PREVIEW))
        return dict(rows=rows, admin=self.admin, company=self.company.name)

    def principals(self):
        choices = {"all": "All internal users in this company"}
        for user in self.items.env["res.users"].search([
                ("share", "=", False), ("company_ids", "in", [self.company.id])]):
            choices[f"u{user.id}"] = f"{user.name} (#{user.id})"
        for role in self.items.env["vctr.role"].search([
                ("company_id", "=", self.company.id), ("revision", ">", 0)]):
            choices[f"r{role.id}"] = f"Role · {role.name}"
        return choices

    def upload(self, item, data, require_new=False):
        try:
            if not isinstance(data, str) or not data or len(data) > (LIMIT + 2) // 3 * 4:
                raise ValueError
            raw = base64.b64decode(data, validate=True)
            if len(raw) > LIMIT:
                raise ValueError
        except (binascii.Error, ValueError):
            raise UserError("Choose a nonempty file up to 25 MB.") from None
        if require_new and item.current_id.size == len(raw) and item.current_id.data.content == raw:
            raise UserError("Choose a new document. This file matches the current version.")
        item.current_id = self.versions.create(dict(
            item_id=item.id, data=data, size=len(raw), mime=guess_mimetype(raw),
        ))

    def execute(self, op, key=0, parent=0, name="", data=None, expiry=None):
        from .expiry import parse_expiry

        if op == "list":
            return self.listing()
        if op in ("folder", "upload"):
            dest = self.folder(parent)
            if not dest and op == "upload":
                raise UserError("Create a shared folder first.")
            item = self.items.create(dict(name=clean(name), parent_id=dest.id,
                                          company_id=self.company.id, folder=op == "folder",
                                          restricted=not dest,
                                          expiry=parse_expiry(expiry) if op == "upload" else False))
            if op == "upload":
                self.upload(item, data)
            return item.id

        if op == "set_expiry":
            item = self.require(key)
            if item.folder or item.create_uid.id != self.uid:
                raise AccessError("Only the file owner can edit its expiry date.")
            value = parse_expiry(expiry)
            if item.expiry == value:
                raise UserError("Choose a different expiry date or use New version to replace only the file.")
            if item.expiry:
                self.upload(item, data, require_new=True)
            elif data is not None:
                raise UserError("Refresh Documents before adding the first expiry date.")
            item.write({"expiry": value, "reminders": {}})
            return True

        item = self.require(key, VIEW if op in ("star", "history") else EDIT, op == "restore")
        if op == "star":
            item.stars = [(3 if self.uid in item.stars.ids else 4, self.uid)]
        elif op == "history" and not item.folder:
            return [dict(id=v.id, date=str(v.create_date), author=v.create_uid.name,
                         size=v.size, preview=v.mime in PREVIEW)
                    for v in self.versions.search([("item_id", "=", key), ("staged", "=", False)])]
        elif op == "replace" and not item.folder:
            self.upload(item, data)
        elif op == "rename":
            item.name = clean(name)
        elif op == "tags":
            item.tags = clean(name) if name else False
        elif op in ("trash", "restore"):
            item.deleted = op == "trash"
        elif op == "move":
            dest = self.folder(parent)
            if not dest or (item.folder and not self.admin):
                raise AccessError("Only administrators can move folders between shares.")
            ancestor = dest
            while ancestor:
                if ancestor == item:
                    raise UserError("Cannot move a folder inside itself.")
                ancestor = ancestor.parent_id
            item.parent_id = dest
        elif op in ("permissions", "share") and item.folder:
            self.require(key, MANAGE)
            choices = self.principals()
            if op == "permissions":
                return dict(choices=choices, grants=item.grants or {},
                            restricted=item.restricted, root=not item.parent_id)
            if data is None and item.parent_id:
                item.write(dict(restricted=False, grants={}))
            elif isinstance(data, dict) and all(
                    k in choices and type(v) is int and VIEW <= v <= MANAGE for k, v in data.items()):
                item.write(dict(restricted=True, grants=data))
            else:
                raise UserError("Check the selected permissions.")
        else:
            raise UserError("Invalid document action.")
        return True


class Documents(http.Controller):
    def _drive(self, company):
        if company is not None:
            company_id = int(company)
            if company_id not in request.env.user.company_ids.ids:
                raise AccessError("Company unavailable.")
            request.update_context(allowed_company_ids=[company_id])
        return Drive(request.env)

    @http.route("/vctr/documents", type="jsonrpc", auth="user", methods=["POST"])
    def action(self, op, company=None, key=0, parent=0, name="", data=None, expiry=None):
        return self._drive(company).execute(op, key, parent, name, data, expiry)

    @http.route("/vctr/documents/<int:key>/<int:revision>", type="http", auth="user")
    def download(self, key, revision, preview=False, company=None, **kwargs):
        drive = self._drive(company)
        item = drive.require(key)
        v = drive.versions.browse(revision).exists()
        if not v or v.item_id != item:
            raise request.not_found()
        if v.staged:
            raise request.not_found()
        inline = preview and v.mime in PREVIEW
        stream = v.env["ir.binary"]._get_stream_from(
            v, "data", filename=item.name, mimetype=v.mime if inline else "application/octet-stream")
        response = stream.get_response(as_attachment=not inline)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
