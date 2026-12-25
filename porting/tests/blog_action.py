from odoo.exceptions import UserError
a=env.ref('website_blog_auto_translate.action_translate_blog_posts')
try:
    a.with_context(active_model='blog.post',active_ids=[]).run(); print('ran')
except UserError as e:
    print('expected UserError:', e)
env['res.config.settings'].get_views([(False,'form')]); env['blog.post'].get_views([(env.ref('website_blog.view_blog_post_list').id,'list'),(False,'form')]); env['blog.blog'].get_views([(False,'form')])
print('PASS blog action')
env.cr.rollback()
