from odoo import api, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.model
    def prisma_pos_credit_check(self, partner_id, amount, config_id):
        """Credit answer for a till. Only the outcome and a short message leave
        the server, never the customer's full figures."""
        config = self.env["pos.config"].browse(config_id).exists()
        partner = self.browse(partner_id).exists()
        company = config.company_id if config else self.env.company
        answer = {
            "level": "allow",
            "message": "",
            "offline": company.prisma_credit_pos_offline,
            "manager_override": company.prisma_credit_pos_manager_override,
        }
        if not partner or not company.prisma_credit_enabled:
            return answer
        Account = self.env["prisma.credit.account"].sudo()
        account = Account._get_for(partner, company)
        policy = account.effective_policy_id
        if not policy or not policy.check_pos:
            return answer
        account._refresh()
        result = account._evaluate(float(amount or 0.0))
        answer["level"] = result["level"]
        if result["level"] != "allow":
            answer["message"] = account._message(result)
        return answer

    @api.model
    def prisma_pos_credit_log(self, partner_id, amount, config_id, outcome):
        """Record what the till did with a credit warning or hold."""
        if outcome not in ("warned", "held", "blocked", "released"):
            return False
        config = self.env["pos.config"].browse(config_id).exists()
        partner = self.browse(partner_id).exists()
        if not partner:
            return False
        company = config.company_id if config else self.env.company
        account = self.env["prisma.credit.account"].sudo()._get_for(partner, company)
        result = account._evaluate(float(amount or 0.0))
        document = config or self.env["pos.config"]
        account._log_event(document or None, "pos", float(amount or 0.0), result, outcome)
        return True
