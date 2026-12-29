arch=env['product.template'].get_views([(False,'form')])['views']['form']['arch']
assert 'seo_description' in arch
t=env['product.template'].create({'name':'SEO Prod','is_published':True,'sale_ok':True,'seo_description':'<p>SEO TEXT 123</p>','website_description':'<p>LONGDESC</p>'})
env['ir.config_parameter'].sudo().set_str('web.base.url','http://127.0.0.1:8078')
env.cr.commit()
print('product url', t.website_url)
snip=env['ir.qweb']._render('website.snippets',{}) if False else None
v=env.ref('liber_website_customizations.liber_snippets'); assert v.active
print('PASS liber_website_customizations backend')
