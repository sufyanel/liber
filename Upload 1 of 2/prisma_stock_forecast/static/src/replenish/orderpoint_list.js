import { registry } from "@web/core/registry";
import { StockOrderpointListView } from "@stock/views/stock_orderpoint_list_view";
import { StockOrderpointListController } from "@stock/views/stock_orderpoint_list_controller";

import { edition } from "../core/edition";
import { PrismaReplenishDashboard } from "./replenish_dashboard";

export class PrismaOrderpointListController extends StockOrderpointListController {
    static template = "prisma_stock_forecast.OrderpointListView";
    static components = { ...StockOrderpointListController.components, PrismaReplenishDashboard };

    prismaRefresh = async () => {
        await edition.refreshOrderpoints(this.model.orm, false);
        await this.model.load();
    };
}

export const PrismaOrderpointListView = {
    ...StockOrderpointListView,
    Controller: PrismaOrderpointListController,
};

registry.category("views").add("prisma_orderpoint_list", PrismaOrderpointListView);
