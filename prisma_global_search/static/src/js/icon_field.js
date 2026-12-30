import { Component, onWillStart, t, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { SelectMenu } from "@web/core/select_menu/select_menu";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { AppIcon } from "@prisma_global_search/js/search_command_items";

/** Symbols that make sense for business records, with the words people look for. */
const SYMBOLS = [
    ["fa-exclamation-triangle", _t("Warning")],
    ["fa-exclamation-circle", _t("Alert")],
    ["fa-bell-o", _t("Bell")],
    ["fa-clock-o", _t("Clock")],
    ["fa-hourglass-half", _t("Hourglass")],
    ["fa-calendar", _t("Calendar")],
    ["fa-calendar-check-o", _t("Calendar with check mark")],
    ["fa-calendar-times-o", _t("Calendar with cross")],
    ["fa-check-circle", _t("Check mark")],
    ["fa-check-square-o", _t("To-do")],
    ["fa-tasks", _t("Tasks")],
    ["fa-list-ul", _t("List")],
    ["fa-thumbs-o-up", _t("Approval")],
    ["fa-ban", _t("Blocked")],
    ["fa-flag", _t("Flag")],
    ["fa-star", _t("Star")],
    ["fa-heart", _t("Heart")],
    ["fa-bolt", _t("Lightning")],
    ["fa-fire", _t("Fire")],
    ["fa-lightbulb-o", _t("Idea")],
    ["fa-info-circle", _t("Information")],
    ["fa-question-circle", _t("Question")],
    ["fa-shopping-cart", _t("Shopping cart")],
    ["fa-shopping-basket", _t("Shopping basket")],
    ["fa-shopping-bag", _t("Shopping bag")],
    ["fa-tag", _t("Price tag")],
    ["fa-gift", _t("Gift")],
    ["fa-trophy", _t("Trophy")],
    ["fa-handshake-o", _t("Handshake")],
    ["fa-money", _t("Money")],
    ["fa-credit-card", _t("Credit card")],
    ["fa-usd", _t("Dollar")],
    ["fa-eur", _t("Euro")],
    ["fa-percent", _t("Percent")],
    ["fa-calculator", _t("Calculator")],
    ["fa-bank", _t("Bank")],
    ["fa-balance-scale", _t("Scales")],
    ["fa-bar-chart", _t("Bar chart")],
    ["fa-line-chart", _t("Line chart")],
    ["fa-pie-chart", _t("Pie chart")],
    ["fa-file-text-o", _t("Document")],
    ["fa-files-o", _t("Documents")],
    ["fa-file-pdf-o", _t("PDF file")],
    ["fa-folder-open-o", _t("Folder")],
    ["fa-archive", _t("Archive box")],
    ["fa-book", _t("Book")],
    ["fa-pencil", _t("Pencil")],
    ["fa-paperclip", _t("Paperclip")],
    ["fa-print", _t("Printer")],
    ["fa-cube", _t("Product")],
    ["fa-cubes", _t("Products")],
    ["fa-barcode", _t("Barcode")],
    ["fa-qrcode", _t("QR code")],
    ["fa-truck", _t("Truck")],
    ["fa-ship", _t("Ship")],
    ["fa-plane", _t("Plane")],
    ["fa-car", _t("Car")],
    ["fa-bicycle", _t("Bicycle")],
    ["fa-map-marker", _t("Location")],
    ["fa-globe", _t("Globe")],
    ["fa-home", _t("House")],
    ["fa-building-o", _t("Building")],
    ["fa-industry", _t("Factory")],
    ["fa-cog", _t("Gear")],
    ["fa-cogs", _t("Gears")],
    ["fa-wrench", _t("Wrench")],
    ["fa-flask", _t("Laboratory")],
    ["fa-leaf", _t("Leaf")],
    ["fa-recycle", _t("Recycling")],
    ["fa-plug", _t("Plug")],
    ["fa-desktop", _t("Computer")],
    ["fa-mobile", _t("Mobile phone")],
    ["fa-camera", _t("Camera")],
    ["fa-user", _t("Person")],
    ["fa-users", _t("People")],
    ["fa-id-card-o", _t("Badge")],
    ["fa-address-book", _t("Address book")],
    ["fa-graduation-cap", _t("Training")],
    ["fa-briefcase", _t("Briefcase")],
    ["fa-suitcase", _t("Suitcase")],
    ["fa-umbrella", _t("Umbrella")],
    ["fa-medkit", _t("First aid")],
    ["fa-coffee", _t("Coffee")],
    ["fa-cutlery", _t("Restaurant")],
    ["fa-phone", _t("Phone")],
    ["fa-envelope-o", _t("Email")],
    ["fa-comments-o", _t("Chat")],
    ["fa-bullhorn", _t("Megaphone")],
    ["fa-life-ring", _t("Support")],
    ["fa-ticket", _t("Ticket")],
    ["fa-key", _t("Key")],
    ["fa-lock", _t("Lock")],
    ["fa-shield", _t("Shield")],
    ["fa-gavel", _t("Legal")],
    ["fa-search", _t("Magnifier")],
    ["fa-refresh", _t("Refresh")],
    ["fa-undo", _t("Return")],
];

// The installed apps are the same for every field until the page is loaded again.
let appIcons;

/** Picks an icon by its picture and name: the logo of an app, a symbol, or either. */
export class IconField extends Component {
    static template = "prisma_global_search.IconField";
    static components = { AppIcon, SelectMenu };
    props = useProps({
        ...standardFieldProps,
        kind: t.string().optional("all"),
        placeholder: t.string().optional(""),
    });

    setup() {
        const orm = useService("orm");
        this.apps = [];
        onWillStart(async () => {
            if (this.props.kind === "symbol" || this.props.readonly) {
                return;
            }
            appIcons ||= orm.call("global.search.provider.config", "available_app_icons", []);
            try {
                this.apps = await appIcons;
            } catch (error) {
                appIcons = undefined;
                throw error;
            }
        });
    }

    get value() {
        return this.props.record.data[this.props.name] || "";
    }

    parts(value) {
        return value.startsWith("/") ? { src: value } : { icon: value };
    }

    get groups() {
        const groups = [];
        if (this.props.kind !== "symbol") {
            groups.push({
                label: _t("App logos"),
                choices: this.apps.map((app) => ({ value: app.path, label: app.name })),
            });
        }
        if (this.props.kind !== "app") {
            groups.push({
                label: _t("Symbols"),
                choices: SYMBOLS.map(([value, label]) => ({ value, label: label.toString() })),
            });
        }
        const isListed = groups.some((group) => group.choices.some((choice) => choice.value === this.value));
        if (this.value && !isListed) {
            // Chosen before there was a list, or from an app that is gone.
            groups.unshift({ label: _t("Current"), choices: [{ value: this.value, label: _t("Current icon") }] });
        }
        return groups;
    }

    get label() {
        const choices = this.groups.flatMap((group) => group.choices);
        return choices.find((choice) => choice.value === this.value).label;
    }

    onSelect(value) {
        return this.props.record.update({ [this.props.name]: value || false });
    }
}

registry.category("fields").add("global_search_icon", {
    component: IconField,
    displayName: _t("Icon"),
    supportedTypes: ["char"],
    extractProps: ({ attrs, options }) => ({ kind: options.kind, placeholder: attrs.placeholder }),
});
