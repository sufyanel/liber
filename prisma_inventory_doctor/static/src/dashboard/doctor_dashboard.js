import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { formatDateTime, deserializeDateTime } from "@web/core/l10n/dates";

export class DoctorDashboard extends Component {
    static template = "prisma_inventory_doctor.Dashboard";
    static components = { ControlPanel };
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = proxy({ data: null, scanning: false });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.data = await this.orm.call("prisma.doctor.dashboard", "get_data", []);
    }

    get scoreStyle() {
        const score = this.state.data.score;
        const color = score >= 90 ? "#28a745" : score >= 70 ? "#f0ad4e" : "#dc3545";
        return `background: conic-gradient(${color} ${score * 3.6}deg, #e9ecef 0deg);`;
    }

    dateText(value) {
        return value ? formatDateTime(deserializeDateTime(value)) : _t("not yet");
    }

    barStyle(value) {
        const max = this.state.data.trend_max || 1;
        return `height: ${Math.max(2, Math.round((value / max) * 60))}px;`;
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

    openCases() {
        return this.action.doAction("prisma_inventory_doctor.action_doctor_case");
    }

    openArea(area) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: area.label,
            res_model: "prisma.doctor.case",
            views: [[false, "list"], [false, "form"]],
            domain: [["scope", "=", area.scope], ["state", "=", "open"]],
        });
    }

    openCase(id) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "prisma.doctor.case",
            res_id: id,
            views: [[false, "form"]],
        });
    }

    openXml(xmlId, context = {}) {
        return this.action.doAction(xmlId, { additionalContext: context });
    }
}

registry.category("actions").add("prisma_doctor_dashboard", DoctorDashboard);
