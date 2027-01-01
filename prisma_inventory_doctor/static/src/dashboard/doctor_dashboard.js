import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { View } from "@web/views/view";
import { formatDateTime, deserializeDateTime } from "@web/core/l10n/dates";

export class DoctorVitals extends Component {
    static template = "prisma_inventory_doctor.Vitals";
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
            this.notification.add(_t("Scan finished. The figures and problems are up to date."), { type: "success" });
        } finally {
            this.state.scanning = false;
        }
    }

    openProblems(tier) {
        const domain = [["state", "=", "open"], ["root_case_id", "=", false]];
        if (tier) {
            domain.push(["tier", "=", tier]);
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Problems"),
            res_model: "prisma.doctor.case",
            views: [[false, "list"], [false, "form"]],
            domain,
        });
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

    get topDomain() {
        return [["state", "=", "open"], ["root_case_id", "=", false]];
    }

    get stockDomain() {
        return [["on_hand", ">", 0]];
    }
}

registry.category("actions").add("prisma_doctor_dashboard", DoctorVitals);
