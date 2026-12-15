from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestEmbedCode(HttpCase):
    def test_embed_code_snippet_repairs_missing_parts(self):
        """Snippets saved without their live container (or without the saved template) must not
        crash and must keep their content when the page loads."""
        page = self.env['website.page'].create({
            'name': 'Embed test', 'url': '/embed-test', 'type': 'qweb', 'website_published': True,
            'arch': """<t t-call="website.layout"><div id="wrap">
                <section class="s_embed_code" id="only_template"><template class="s_embed_code_saved">
                    <div><p class="saved">Contact form</p></div></template></section>
                <section class="s_embed_code" id="only_content"><p class="legacy">Existing contact details</p></section>
            </div></t>""",
        })
        self.browser_js(page.url, """
            (async () => {
                const check = (c, m) => { if (!c) { throw new Error(m); } };
                for (let i = 0; i < 100 && !document.querySelector('#only_content .s_embed_code_embedded'); i++) {
                    await new Promise((resolve) => setTimeout(resolve, 100));
                }
                const a = document.querySelector('#only_template');
                check(a.querySelector('.s_embed_code_embedded .saved'), 'container restored from template');
                const b = document.querySelector('#only_content');
                check(b.querySelector('.s_embed_code_embedded .legacy'), 'legacy content kept');
                check(b.querySelector('template.s_embed_code_saved'), 'template created for legacy content');
                console.log('test successful');
            })().catch((e) => console.error('embed check failed: ' + e.message));
        """, ready="true")
