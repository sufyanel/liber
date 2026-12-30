import { registry } from "@web/core/registry";

// The window as people use it: the start screen, a search, a contact card,
// a document, the create shortcut, a synonym and opening a record.
registry.category("web_tour.tours").add("prisma_global_search_tour", {
    steps: () => [
        { trigger: ".o_main_navbar" },
        { trigger: ".o_list_view", run: "press ctrl+k" },
        { trigger: ".o_command_palette .o_global_scope", content: "the start screen shows the work" },
        { trigger: ".o_command_palette_search input", run: "edit Tourvanta" },
        { trigger: ".o_command_palette .o_global_card_head:contains(Tourvanta Logistics)", content: "the contact card" },
        { trigger: ".o_command_palette_search input", run: "edit tourmeaning" },
        { trigger: ".o_command_palette:contains(means the same as)", content: "the synonym answered" },
        { trigger: ".o_command_palette_search input", run: "edit so+" },
        { trigger: ".o_command_palette .o_command:contains(New Quotation)", content: "the create shortcut" },
        { trigger: ".o_command_palette_search input", run: "edit Tourvanta" },
        { trigger: ".o_command_palette .o_command:contains(Tourvanta Logistics)" },
        { trigger: ".o_command_palette_search input", run: "press Enter" },
        { trigger: ".o_form_view .o_breadcrumb:contains(Tourvanta Logistics)", content: "Enter opens the record" },
    ],
});
