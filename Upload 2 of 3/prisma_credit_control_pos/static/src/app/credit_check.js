import OrderPaymentValidation from "@point_of_sale/app/utils/order_payment_validation";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { ask } from "@point_of_sale/app/utils/make_awaitable_dialog";

patch(OrderPaymentValidation.prototype, {
    async isOrderValid(isForceValidate) {
        const valid = await super.isOrderValid(...arguments);
        if (!valid) {
            return false;
        }
        return await this.prismaCreditCheck();
    },

    prismaOnAccountAmount() {
        return this.order.payment_ids
            .filter((line) => line.payment_method_id.type === "pay_later" && line.amount > 0)
            .reduce((total, line) => total + line.amount, 0);
    },

    async prismaCreditCheck() {
        const partner = this.order.getPartner();
        const amount = this.prismaOnAccountAmount();
        if (!partner || amount <= 0) {
            return true;
        }
        let answer;
        try {
            answer = await this.pos.data.call("res.partner", "prisma_pos_credit_check", [
                partner.id,
                amount,
                this.pos.config.id,
            ]);
        } catch {
            answer = null;
        }
        if (!answer) {
            const offlineAllowed = this.pos.company.prisma_credit_pos_offline !== "block";
            if (!offlineAllowed) {
                this.pos.dialog.add(AlertDialog, {
                    title: _t("Credit check not possible"),
                    body: _t(
                        "The till cannot reach the server to check this customer's credit. Take another payment method or try again when the connection is back."
                    ),
                });
            }
            return offlineAllowed;
        }
        const logOutcome = (outcome) =>
            this.pos.data
                .call("res.partner", "prisma_pos_credit_log", [
                    partner.id,
                    amount,
                    this.pos.config.id,
                    outcome,
                ])
                .catch(() => {});
        if (answer.level === "allow") {
            return true;
        }
        if (answer.level === "warn") {
            const go = await ask(this.pos.dialog, {
                title: _t("Credit warning"),
                body: answer.message,
                confirmLabel: _t("Continue"),
                cancelLabel: _t("Go back"),
            });
            if (go) {
                logOutcome("warned");
            }
            return Boolean(go);
        }
        const isManager = this.pos.accessRight?.loggedCashier?._role === "manager";
        if (answer.level === "hold" && isManager && answer.manager_override) {
            const go = await ask(this.pos.dialog, {
                title: _t("Customer on credit hold"),
                body: answer.message + "\n\n" + _t("As a manager you can continue this sale."),
                confirmLabel: _t("Continue anyway"),
                cancelLabel: _t("Go back"),
            });
            if (go) {
                logOutcome("released");
                return true;
            }
            return false;
        }
        logOutcome(answer.level === "block" ? "blocked" : "held");
        this.pos.dialog.add(AlertDialog, {
            title:
                answer.level === "block"
                    ? _t("Customer account blocked")
                    : _t("Customer account on hold"),
            body:
                answer.message +
                "\n\n" +
                _t("Take another payment method, or ask a manager to release the customer."),
        });
        return false;
    },
});
