from odoo.tests import HttpCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestHome(HttpCase):
    def test_personal(self):
        a = new_test_user(self.env, login="first_home")
        b = new_test_user(self.env, login="second_home")
        model = self.env["vctr.home.layout"]
        model.with_user(a).save_layout([], ["mail.menu_root_discuss"], "Mint", 5)
        self.assertEqual(model.with_user(a).load_layout()["theme"], "Mint")
        self.assertFalse(model.with_user(b).load_layout())
        self.assertFalse(model.with_user(b).has_access("read"))

    def test_home(self):
        self.browser_js("/odoo", """
        (async () => {
            const wait = async selector => {
                for (let i=0; i<60; i++) {
                    const el = document.querySelector(selector);
                    if (el) return el;
                    await new Promise(resolve => setTimeout(resolve,100));
                }
                throw Error(selector);
            };
            await wait('[data-app="vctr_employee.menu_people"]');
            await wait('[data-app="vctr_access.root"]');
            (await wait(".vh_customize")).click();
            const later = await wait(".vh_controls button:last-child");
            const first = document.querySelector(".vh_cell").dataset.app;
            later.click();
            await new Promise(resolve => setTimeout(resolve,100));
            if (first === document.querySelector(".vh_cell").dataset.app) throw Error("Move failed");
            (await wait(".vh_controls button:nth-child(2)")).click();
            const select = await wait(".vh_options select");
            select.value = "Sky";
            select.dispatchEvent(new Event("change"));
            (await wait(".vh_save")).click();
            await wait(".vh_Sky .vh_customize");
            if (document.querySelector('[data-app="vctr_documents.documents"]')) {
                document.querySelector('[data-app="vctr_documents.documents"] button').click();
                await wait(".vctr_drive");
                (await wait(".vctr_return")).click();
                await wait(".vh_Sky");
            }
            console.log("test successful");
        })();
        """, login="admin", timeout=20)
