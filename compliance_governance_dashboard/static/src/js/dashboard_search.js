/** @odoo-module **/
// Compliance dashboard: the search box in the filter bar. Enter (or the magnifier) saves the text as the
// "Search controls" filter through the same server action as the Filters dialog, then reloads the page.

async function cgSearch(box) {
    const input = box.querySelector("input");
    const res = await fetch("/web/action/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            jsonrpc: "2.0",
            method: "call",
            params: {
                action_id: parseInt(box.dataset.action),
                context: { cg_search: input.value.trim(), active_model: "x_compliance_dashboard", active_id: parseInt(box.dataset.dash) },
            },
        }),
    });
    const data = await res.json();
    if (data.error) {
        input.classList.add("is-invalid");
        return;
    }
    window.location.reload();
}

document.addEventListener("keydown", (ev) => {
    const box = ev.target.closest && ev.target.closest(".cg-search");
    if (box && ev.key === "Enter") {
        ev.preventDefault();
        ev.stopPropagation();
        cgSearch(box);
    }
}, true);

document.addEventListener("click", (ev) => {
    const btn = ev.target.closest && ev.target.closest(".cg-search-go");
    if (btn) {
        ev.preventDefault();
        ev.stopPropagation();
        cgSearch(btn.closest(".cg-search"));
    }
}, true);
