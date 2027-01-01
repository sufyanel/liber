import { Component, proxy, onWillStart, onMounted, t, useProps } from "@odoo/owl";
import { router } from "@web/core/browser/router";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const GUARD = "pcg.unlock";

function inStudio() {
    const stack = router.current.actionStack || [];
    return stack.length && stack.at(-1).action === "studio";
}

/**
 * Asks the server whether Studio may open. Shows the unlock dialog of Customization Guard when needed
 * and resolves to true once Studio may open, false when it stays closed.
 */
async function guardGate({ orm, dialog, action }, entering) {
    const gate = await orm.call(GUARD, "studio_gate", [], { entering });
    if (gate.state === "open") {
        return true;
    }
    if (gate.state === "refuse") {
        dialog.add(AlertDialog, { title: _t("Studio is locked"), body: gate.message });
        return false;
    }
    return new Promise((resolve) => {
        action.doAction(gate.action, {
            onClose: async () => {
                const again = await orm.call(GUARD, "studio_gate", [], { entering });
                if (again.state === "refuse") {
                    dialog.add(AlertDialog, { title: _t("Studio is locked"), body: again.message });
                }
                resolve(again.state === "open");
            },
        });
    });
}

// Wrap Studio's own open and leave on the running Studio service: every way into Studio (the Studio
// icon, Edit App, the app menu inside Studio) goes through open, so the unlock is asked once, when
// Studio is clicked. Odoo starts services as soon as they are registered, so this small service
// depends on Studio and changes the started Studio service instead of replacing its definition.
registry.category("services").add("pcg_studio_guard", {
    dependencies: ["studio", "orm", "dialog", "action"],
    start(env, deps) {
        const studio = deps.studio;
        const open = studio.open;
        const leave = studio.leave;
        studio.open = async (...args) => {
            if (!(await guardGate(deps, !inStudio()))) {
                return;
            }
            return open(...args);
        };
        studio.leave = async (...args) => {
            const result = await leave(...args);
            deps.orm.call(GUARD, "studio_left", []).catch(() => {});
            return result;
        };
        return {};
    },
});

export class GuardStudioDialog extends Component {
    static template = "prisma_customization_guard_studio.Dialog";
    static components = { Dialog };
    props = useProps({ close: t.function(), status: t.any(), onLock: t.function() });

    get status() {
        return this.props.status;
    }

    openLog() {
        window.open("/odoo/action-prisma_customization_guard.action_pcg_change", "_blank", "noopener");
    }
    openEvents() {
        window.open("/odoo/action-prisma_customization_guard.action_pcg_event", "_blank", "noopener");
    }
    openChange(id) {
        window.open(`/odoo/action-prisma_customization_guard.action_pcg_change/${id}`, "_blank", "noopener");
    }
    async lock() {
        await this.props.onLock();
        this.props.close();
    }
}

/** Guard button in the Studio toolbar: time left, the changes of this Studio work and Lock Now. */
export class GuardStudioButton extends Component {
    static template = "prisma_customization_guard_studio.Button";

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.action = useService("action");
        this.studio = useService("studio");
        this.notification = useService("notification");
        this.state = proxy({ status: null });
        onWillStart(() => this.load());
        onMounted(() => this.checkDirectEntry());
    }

    async load() {
        this.state.status = await this.orm.call(GUARD, "studio_status", []);
    }

    async checkDirectEntry() {
        // Studio opened from a link or after a page reload, without the Studio icon.
        const gate = await this.orm.call(GUARD, "studio_gate", [], { entering: false });
        if (gate.state === "open") {
            return;
        }
        const allowed = await guardGate(
            { orm: this.orm, dialog: this.dialog, action: this.action },
            false
        );
        if (allowed) {
            await this.load();
        } else {
            await this.studio.leave();
        }
    }

    get label() {
        const status = this.state.status;
        if (!status || !status.lock_enabled) {
            return _t("Guard");
        }
        return status.until ? _t("Unlocked until %s", status.until) : _t("Guard");
    }

    async onClick(ev) {
        ev.preventDefault();
        await this.load();
        this.dialog.add(GuardStudioDialog, {
            status: this.state.status,
            onLock: async () => {
                await this.orm.call(GUARD, "studio_lock", []);
                this.notification.add(_t("Customizing is locked again."), { type: "info" });
                await this.studio.leave();
            },
        });
    }
}

registry.category("studio_navbar_menubuttons").add("pcg_guard", { Component: GuardStudioButton });
