import { registry } from "@web/core/registry";
import { formatFloat } from "@web/views/fields/formatters";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { Component, useProps } from "@odoo/owl";

import { pf } from "./edition";
import { NO_DEMAND_COVER, STATUS_INFO } from "./forecast_data";

export class DaysCoverField extends Component {
    static template = "prisma_stock_forecast.DaysCoverField";
    props = useProps({ ...standardFieldProps });

    get value() {
        return this.props.record.data[this.props.name] || 0;
    }

    get infinite() {
        return this.value >= NO_DEMAND_COVER;
    }

    get text() {
        return this.infinite ? "\u221E" : formatFloat(this.value, { digits: [16, this.value < 10 ? 1 : 0] });
    }

    get tone() {
        const status = this.props.record.data[pf("status")];
        return STATUS_INFO[status]?.tone || "muted";
    }

    get width() {
        return this.infinite ? 100 : Math.max(Math.min(this.value / 60, 1) * 100, 4);
    }
}

registry.category("fields").add("prisma_days_cover", {
    component: DaysCoverField,
    supportedTypes: ["float"],
    displayName: "Days of stock",
});
