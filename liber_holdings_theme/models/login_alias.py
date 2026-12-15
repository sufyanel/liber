"""Alternative logins (x_login_alias): sign in with another address, using the same password.

17.0 did this in the web.login template (a hidden form re-posted the password with the real login) and kept a copy of
that template on every website's edited login page through a scheduled job running every 5 minutes. Both are replaced
by the authentication itself: when the address typed is not anybody's login but is an alternative login, Odoo looks
the user up by that alias. Nothing is rendered on the page, nothing is copied, no job rewrites website views."""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessDenied
from odoo.fields import Domain
from odoo.http import request
from odoo.tools.sql import escape_like_value

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = 'res.users'

    # ------------------------------------------------------------------ sign-in
    @api.model
    def _liber_alias_user(self, login):
        """The active user whose alternative login is ``login`` (letter case ignored), unless ``login`` is someone's
        real login: a real login always wins, exactly as the alias status on the user form says."""
        login = (login or '').strip()
        if not login or 'x_login_alias' not in self.env:
            return self.browse()
        pattern = escape_like_value(login)
        Users = self.sudo().with_context(active_test=False)
        if Users.search_count([('login', '=ilike', pattern)], limit=1):
            return self.browse()
        alias = self.env['x_login_alias'].sudo().search([('x_name', '=ilike', pattern)], limit=1)
        return alias.x_user_id if alias and alias.x_user_id.active else self.browse()

    @api.model
    def _get_login_domain(self, login):
        domain = super()._get_login_domain(login)
        user = self._liber_alias_user(login)
        if user:
            domain = Domain.OR([domain, Domain('id', '=', user.id)])
        return domain

    def _login(self, credential, user_agent_env):
        login = credential.get('login') if isinstance(credential, dict) else None
        try:
            auth_info = super()._login(credential, user_agent_env)
        except AccessDenied:
            if login:
                self._liber_alias_log(login, success=False)
            raise
        if login:
            self._liber_alias_log(login, success=True)
        return auth_info

    @api.model
    def _liber_alias_log(self, login, success):
        """Record sign-ins with an address that is not a real login (Settings > Users > Alternative login attempts).
        Ordinary sign-ins with a real login are never logged."""
        if 'x_login_alias_log' not in self.env:
            return
        login = (login or '').strip()
        pattern = escape_like_value(login)
        Users = self.sudo().with_context(active_test=False)
        if Users.search_count([('login', '=ilike', pattern)], limit=1):
            if success:
                return
            alias = self.env['x_login_alias'].sudo().search([('x_name', '=ilike', pattern)], limit=1)
            if not alias:
                return
            owner = Users.search([('login', '=ilike', pattern)], limit=1)
            result = 'NOT USED: this address is also the login of another account: %s%s - change or remove one of them' % (
                owner.name, ' (archived user)' if not owner.active else '')
            user = alias.x_user_id
        else:
            alias = self.env['x_login_alias'].sudo().search([('x_name', '=ilike', pattern)], limit=1)
            user = alias.x_user_id
            if success:
                result = 'Signed in as the real login %s' % user.login
            elif alias and not user.active:
                result = 'NOT USED: the user of this alternate login is archived'
            elif alias:
                result = 'Alternate login %s accepted, but the password was refused' % login
            else:
                result = 'Unknown address: not a login and not an alternate login'
        website = request and getattr(request.env, 'website', None) if request else None
        try:
            with self.env.cr.savepoint():
                self.env['x_login_alias_log'].sudo().create({
                    'x_name': login, 'x_result': result, 'x_website': website and website.name or '',
                    'x_user_id': user.id or False})
        except Exception:  # never let the log stop a sign-in
            _logger.exception("Liber login aliases: could not log the attempt for %s", login)

    # ------------------------------------------------------------------ "Name (email)"
    def write(self, vals):
        res = super().write(vals)
        if {'login', 'x_login_alias_ids', 'x_name_email'} & set(vals) and not self.env.context.get('liber_no_name_sync'):
            self._liber_sync_name_email()
        return res

    def _liber_sync_name_email(self):
        """Keep "Name (email)" on every user who has alternative logins, so the address shows wherever Odoo shows the
        person (chatter, created / modified by, assignees, documents). The address is the main login unless another
        one was chosen with "Show in name"; "-" means no address. Users without alternative logins get their plain
        name back. A manual rename is respected: the new name becomes the base."""
        Users = self.sudo().with_context(active_test=False, liber_no_name_sync=True)
        users = Users.browse(self.ids) if self else Users.search(
            ['|', ('x_login_alias_ids', '!=', False), ('x_applied_name', '!=', False)])
        changed = 0
        for user in users:
            partner = user.partner_id
            if not partner:
                continue
            current = partner.name or ''
            base = user.x_base_name or current
            if user.x_applied_name and current != user.x_applied_name:
                base = current
            if not user.x_applied_name and not user.x_base_name:
                base = current
            aliases = [a.strip() for a in user.x_login_alias_ids.mapped('x_name') if (a or '').strip()]
            choice = (user.x_name_email or '').strip()
            if choice == '-' or not aliases:
                email = ''
            elif choice and choice.lower() in [x.lower() for x in [user.login] + aliases]:
                email = choice
            else:
                email = user.login or ''
            suffix = ' (%s)' % email if email else ''
            if suffix and base.endswith(suffix):
                base = base[:-len(suffix)]
            desired = base + suffix
            if partner.name != desired:
                partner.write({'name': desired})
                changed += 1
            if email:
                if user.x_base_name != base or user.x_applied_name != desired:
                    user.write({'x_base_name': base, 'x_applied_name': desired})
            elif user.x_applied_name or user.x_base_name:
                user.write({'x_base_name': False, 'x_applied_name': False})
        return changed

    @api.model
    def _liber_alias_housekeeping(self):
        """Daily: names with email for every user (catches aliases edited outside the user form) and removal of
        sign-in log entries older than 30 days."""
        self.browse()._liber_sync_name_email()
        if 'x_login_alias_log' in self.env:
            limit = fields.Datetime.now() - timedelta(days=30)
            self.env['x_login_alias_log'].sudo().search([('create_date', '<', limit)]).unlink()
