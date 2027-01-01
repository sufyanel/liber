import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { View } from "@web/views/view";
import { formatDateTime, deserializeDateTime } from "@web/core/l10n/dates";

export class DoctorHealth extends Component {
    static template = "prisma_inventory_doctor.Health";
    static components = { ControlPanel, View };
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = proxy({ data: null, scanning: false, key: 1 });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.data = await this.orm.call("prisma.doctor.dashboard", "get_data", []);
        this.state.key++;
    }

    dateText(value) {
        return value ? formatDateTime(deserializeDateTime(value)) : _t("not yet");
    }

    async scan() {
        this.state.scanning = true;
        try {
            await this.orm.call("prisma.doctor.dashboard", "action_scan", []);
            await this.load();
            this.notification.add(_t("Scan finished."), { type: "success" });
        } finally {
            this.state.scanning = false;
        }
    }

    openArea(section) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: section.label,
            res_model: "prisma.doctor.case",
            views: [[false, "list"], [false, "form"]],
            domain: [["area", "=", section.area], ["state", "=", "open"]],
        });
    }

    get openDomain() {
        return [["state", "=", "open"]];
    }

    get topDomain() {
        return [["state", "=", "open"], ["root_case_id", "=", false]];
    }

    get stockDomain() {
        return [["on_hand", ">", 0]];
    }
}

registry.category("actions").add("prisma_doctor_dashboard", DoctorHealth);
