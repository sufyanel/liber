import { patch } from "@web/core/utils/patch";
import { ForecastedButtons } from "@stock/stock_forecasted/forecasted_buttons";

patch(ForecastedButtons.prototype, {
    get prismaShowNewView() {
        return Boolean(this.context.prisma_classic);
    },

    _onClickPrismaNewView() {
        const context = { ...this.context, prisma_classic: false };
        return this.actionService.doAction({
            type: "ir.actions.client",
            tag: "stock_forecasted",
            name: this.props.action.name,
            context,
        }, { stackPosition: "replaceCurrentAction" });
    },
});
