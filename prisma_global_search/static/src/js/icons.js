// Odoo 20 draws icons from its Material Symbols font: <i class="oi" data-icon="name"/>.
// The search keeps the names it always stored (fa-truck and so on) and shows each
// one with the closest symbol of that font.

const MATERIAL = {
    "fa-address-book": "contact_page", "fa-archive": "inventory_2", "fa-balance-scale": "balance",
    "fa-ban": "block", "fa-bank": "account_balance", "fa-bar-chart": "bar_chart", "fa-barcode": "barcode",
    "fa-bell-o": "notifications", "fa-bicycle": "directions_bike", "fa-bolt": "flash_on", "fa-book": "book",
    "fa-briefcase": "work", "fa-building-o": "business", "fa-bullhorn": "campaign", "fa-calculator": "calculate",
    "fa-calendar": "calendar_today", "fa-calendar-check-o": "event_available", "fa-calendar-times-o": "event_busy",
    "fa-camera": "photo_camera", "fa-car": "directions_car", "fa-check-circle": "check_circle",
    "fa-check-square-o": "check_box", "fa-clock-o": "schedule", "fa-coffee": "coffee", "fa-cog": "settings",
    "fa-cogs": "manufacturing", "fa-comments-o": "forum", "fa-credit-card": "credit_card", "fa-cube": "deployed_code",
    "fa-cubes": "stacks", "fa-cutlery": "restaurant", "fa-desktop": "desktop_windows", "fa-envelope": "mail",
    "fa-envelope-o": "mail", "fa-eur": "euro", "fa-exclamation-circle": "error",
    "fa-exclamation-triangle": "warning", "fa-expand": "open_in_new", "fa-file-pdf-o": "picture_as_pdf",
    "fa-file-text-o": "description", "fa-files-o": "content_copy", "fa-filter": "filter_alt", "fa-fire": "whatshot",
    "fa-flag": "flag", "fa-flask": "science", "fa-folder-open-o": "folder_open", "fa-gavel": "gavel",
    "fa-gift": "card_giftcard", "fa-globe": "public", "fa-graduation-cap": "school", "fa-handshake-o": "handshake",
    "fa-heart": "favorite", "fa-history": "history", "fa-home": "home", "fa-hourglass-half": "hourglass_top",
    "fa-id-card-o": "badge", "fa-industry": "factory", "fa-info-circle": "info", "fa-key": "key", "fa-leaf": "eco",
    "fa-life-ring": "support", "fa-lightbulb-o": "lightbulb", "fa-line-chart": "show_chart",
    "fa-list-ul": "format_list_bulleted", "fa-lock": "lock", "fa-magic": "wand_stars", "fa-map-marker": "location_on",
    "fa-medkit": "medical_services", "fa-mobile": "smartphone", "fa-money": "payments", "fa-paperclip": "attach_file",
    "fa-pencil": "edit", "fa-pencil-square-o": "edit_square", "fa-percent": "percent", "fa-phone": "phone",
    "fa-pie-chart": "pie_chart", "fa-plane": "flight", "fa-plug": "power", "fa-plus": "add",
    "fa-plus-circle": "add_circle", "fa-print": "print", "fa-qrcode": "qr_code", "fa-question-circle": "help",
    "fa-recycle": "recycling", "fa-refresh": "refresh", "fa-search": "search", "fa-search-minus": "zoom_out",
    "fa-shield": "security", "fa-ship": "directions_boat", "fa-shopping-bag": "shopping_bag",
    "fa-shopping-basket": "shopping_basket", "fa-shopping-cart": "shopping_cart", "fa-spin": "",
    "fa-star": "star", "fa-star-o": "star", "fa-suitcase": "luggage", "fa-tag": "sell", "fa-tasks": "checklist",
    "fa-th-large": "grid_view", "fa-thumbs-o-up": "thumb_up", "fa-ticket": "confirmation_number",
    "fa-trophy": "trophy", "fa-truck": "local_shipping", "fa-umbrella": "umbrella", "fa-undo": "undo",
    "fa-usd": "attach_money", "fa-user": "person", "fa-users": "group", "fa-wrench": "build",
};

/** The Material Symbols name for a stored icon: fa-truck becomes local_shipping.
 *  A name that is already a symbol is kept; anything unknown becomes a page. */
export function iconName(name) {
    if (!name) {
        return "description";
    }
    const key = String(name).trim().split(/\s+/).find((part) => part.startsWith("fa-") && part !== "fa-fw")
        || String(name).trim();
    if (key in MATERIAL) {
        return MATERIAL[key] || "description";
    }
    return key.startsWith("fa-") ? "description" : key;
}
