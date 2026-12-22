import base64
from io import BytesIO

from reportlab.pdfgen.canvas import Canvas

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user

from ..drive import Drive


@tagged("post_install", "-at_install")
class TestDrive(HttpCase):
    def setUp(self):
        super().setUp()
        self.admin = self.env(user=self.env.ref("base.user_admin"))
        self.user = new_test_user(self.env, login="docs_reader", password="docs_reader")
        self.root = Drive(self.admin).execute("folder", name="Projects")
        self.child = Drive(self.admin).execute("folder", parent=self.root, name="Plans")
        self.file = Drive(self.admin).execute("upload", parent=self.child, name="Plan.txt", data="YWJj")

    def share(self, level):
        Drive(self.admin).execute("share", self.root, data={f"u{self.user.id}": level})

    def run_as_reader(self, *args, **kwargs):
        return Drive(self.env(user=self.user)).execute(*args, **kwargs)

    def test_permissions(self):
        folders = self.env["vctr.document.item"].with_user(self.user)
        self.assertFalse(folders._has_home_access())
        self.assertFalse(self.run_as_reader("list")["rows"])
        self.share(1)
        self.assertTrue(folders._has_home_access())
        self.assertEqual(len(self.run_as_reader("list")["rows"]), 3)
        with self.assertRaises(AccessError):
            self.run_as_reader("folder", parent=self.root, name="Denied")
        self.share(2)
        self.run_as_reader("folder", parent=self.root, name="Allowed")
        with self.assertRaises(AccessError):
            self.run_as_reader("replace", self.file, data="ZGVm")
        self.share(3)
        self.run_as_reader("replace", self.file, data="ZGVm")
        self.assertEqual(len(self.run_as_reader("history", self.file)), 2)
        self.run_as_reader("trash", self.child)
        with self.assertRaises(AccessError):
            self.run_as_reader("history", self.file)
        self.run_as_reader("restore", self.child)
        with self.assertRaises(AccessError):
            self.run_as_reader("share", self.child, data={"all": 4})
        Drive(self.admin).execute("share", self.child, data={})
        with self.assertRaises(AccessError):
            self.run_as_reader("history", self.file)
        with self.assertRaises(UserError):
            Drive(self.admin).execute("move", self.root, parent=self.child)

    def test_role_assignment(self):
        emp = self.admin["hr.employee"].create(dict(name="Reader", user_id=self.user.id))
        role = self.admin["vctr.role"].create(dict(
            name="Project readers", line_ids=[Command.create(dict(module="sale", role="existing"))]))

        def apply(source):
            preview = self.admin["vctr.role.preview"].browse(source.action_preview()["res_id"])
            preview.action_apply()

        apply(role)
        Drive(self.admin).execute("share", self.root, data={f"r{role.id}": 1})
        for ids in ([role.id], []):
            apply(self.admin["vctr.role.edit"].create(dict(
                employee_id=emp.id, role_ids=[Command.set(ids)])))
            self.assertEqual(bool(self.run_as_reader("list")["rows"]), bool(ids))

    def test_download(self):
        self.share(1)
        version = self.run_as_reader("history", self.file)[0]["id"]
        url = f"/vctr/documents/{self.file}/{version}"
        self.authenticate("docs_reader", "docs_reader")
        self.assertEqual(self.url_open(url).content, b"abc")
        Drive(self.admin).execute("share", self.root, data={})
        self.assertIn(self.url_open(url).status_code, (403, 404))
        attachment = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", "vctr.document.version"), ("res_id", "=", version),
            ("res_field", "=", "data"),
        ])
        self.assertTrue(attachment)
        self.assertIn(self.url_open(f"/web/content/{attachment.id}").status_code, (403, 404))
        self.assertIn(self.url_open(f"/web/content/vctr.document.version/{version}/data").status_code, (403, 404))

    def test_browser(self):
        buffer = BytesIO()
        page = Canvas(buffer)
        page.drawString(50, 500, "Document preview")
        page.save()
        self.browser_js("/odoo/heta-documents", """
            (async () => {
                const find = (text) => [...document.querySelectorAll('.vctr_drive button')]
                    .find(b => b.textContent.includes(text));
                find('New folder').click();
                const pause = () => new Promise(r => setTimeout(r, 100));
                await pause();
                const input = document.querySelector('.vctr_drive form input');
                input.value = 'Browser folder';
                input.dispatchEvent(new Event('input', {bubbles: true}));
                input.dispatchEvent(new Event('change', {bubbles: true}));
                find('Save').click();
                for(let i=0;i<50 && !find('Browser folder');i++) await pause();
                if (!find('Browser folder')) throw Error('Folder missing');
                const share = find('Share').getBoundingClientRect();
                document.elementFromPoint(share.x + share.width/2, share.y + share.height/2).click();
                for(let i=0;i<50 && !document.querySelector('.vctr_drive select');i++) await pause();
                if (!document.querySelector('.vctr_drive select')) throw Error('Missing grants');
                const select = document.querySelector('.vctr_drive select');
                select.value = '1';
                select.dispatchEvent(new Event('change', {bubbles: true}));
                find('Save').click();
                for(let i=0;i<50 && find('Save');i++) await pause();
                const clickAtCenter = el => {
                    const rect = el.getBoundingClientRect();
                    document.elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2).click();
                };
                const folderCard = () => find('Browser folder').closest('article');
                clickAtCenter(folderCard().querySelector('.fa-folder'));
                await pause();
                const opened = () => document.querySelector('.vctr_drive main h4')
                    .textContent.includes('Browser folder');
                if (!opened()) throw Error('Folder icon did not open folder');
                find('Home').click();
                await pause();
                find('List').click();
                await pause();
                clickAtCenter(folderCard().querySelector('.text-muted'));
                await pause();
                if (!opened()) throw Error('List row did not open folder');
                await pause();
                const transfer = new DataTransfer();
                transfer.items.add(new File(['test'], 'Example.txt'));
                document.querySelector('.vctr_drive').dispatchEvent(
                    new DragEvent('drop', {dataTransfer: transfer, bubbles: true}));
                for(let i=0;i<50 && !find('Versions');i++) await pause();
                if (!find('Versions')) throw Error('Upload failed');
                const link = document.querySelector('.vctr_drive article a.stretched-link');
                link.click();
                for(let i=0;i<50 && !document.querySelector('.o-FileViewer .o-isText');i++) await pause();
                if (!document.querySelector('.o-FileViewer .o-isText')) throw Error('Missing text viewer');
                document.querySelector('.o-FileViewer [aria-label="Close"]').click();
                await pause();
                const pdf = new DataTransfer();
                pdf.items.add(new File([Uint8Array.from(atob('PDF_BYTES'), c => c.charCodeAt(0))], 'Sample.pdf'));
                document.querySelector('.vctr_drive').dispatchEvent(
                    new DragEvent('drop', {dataTransfer: pdf, bubbles: true}));
                const pdfLink = () => [...document.querySelectorAll('.vctr_drive article a')]
                    .find(a => a.textContent === 'Sample.pdf');
                for(let i=0;i<50 && !pdfLink();i++) await pause();
                pdfLink().click();
                for(let i=0;i<50 && !document.querySelector('.o-FileViewer iframe');i++) await pause();
                if (!document.querySelector('.o-FileViewer iframe[src*="pdfjs"]')) throw Error('Missing PDF viewer');
                const rendered = () => document.querySelector('.o-FileViewer iframe')
                    .contentDocument.querySelector('.page[data-loaded="true"] canvas');
                for(let i=0;i<70 && !rendered();i++) await pause();
                if (!rendered()) throw Error('PDF page did not render');
                console.log('test successful');
            })();
        """.replace("PDF_BYTES", base64.b64encode(buffer.getvalue()).decode()), ready="!!document.querySelector('.vctr_drive main')", login="admin", timeout=35)
