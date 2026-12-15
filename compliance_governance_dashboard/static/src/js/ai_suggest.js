/** @odoo-module **/
// "Suggest with AI" for the Compliance & Governance Dashboard.
// The server prepares the question (live control results) and the AI model chosen in Compliance > Configuration >
// Settings (records of Configuration > AI Models). This client action calls that service, reads the JSON answer and
// hands it back to the server, which files it as suggestions. The AI never changes data; a Compliance Manager decides.
// With params.test the answer is only shown (Settings > "Test AI connection").
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";

function extractJson(text) {
    const t = (text || "").replace(/```json/gi, "").replace(/```/g, "");
    const start = t.indexOf("[");
    const end = t.lastIndexOf("]");
    if (start === -1 || end <= start) {
        throw new Error("The AI answer was not in the expected format. Please try again.");
    }
    const items = JSON.parse(t.slice(start, end + 1));
    return Array.isArray(items) ? items.filter((i) => i && typeof i === "object") : [];
}

async function readError(res) {
    const data = await res.json().catch(() => ({}));
    const msg = (data.error && (data.error.message || data.error.type)) || data.message || res.statusText;
    return new Error(`${res.status} ${msg || "AI service error"}`.trim());
}

async function postJson(url, headers, body) {
    let res;
    try {
        res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body) });
    } catch {
        // network error or the browser blocked the call (CORS / offline / wrong address)
        throw new Error(
            "The browser could not reach " + url + ". Check the API address, your internet connection, " +
            "and that this service accepts calls from a browser (otherwise use Odoo AI or an OpenAI-compatible gateway)."
        );
    }
    if (!res.ok) {
        throw await readError(res);
    }
    return res.json();
}

async function askAI(p) {
    if (p.provider === "openai") {
        const data = await postJson(p.endpoint, { Authorization: "Bearer " + p.key }, {
            model: p.model,
            temperature: p.temperature,
            messages: [
                { role: "system", content: p.system },
                { role: "user", content: p.prompt },
            ],
        });
        return data.choices && data.choices[0] && data.choices[0].message ? data.choices[0].message.content : "";
    }
    if (p.provider === "anthropic") {
        const data = await postJson(p.endpoint, {
            "x-api-key": p.key,
            "anthropic-version": "2023-06-01",
            "anthropic-dangerous-direct-browser-access": "true",
        }, {
            model: p.model,
            max_tokens: 4096,
            temperature: p.temperature,
            system: p.system,
            messages: [{ role: "user", content: p.prompt }],
        });
        return (data.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
    }
    if (p.provider === "gemini") {
        const base = (p.endpoint || "").replace(/\/+$/, "");
        const url = base.includes(":generateContent") ? base : `${base}/${encodeURIComponent(p.model)}:generateContent`;
        const data = await postJson(url, { "x-goog-api-key": p.key }, {
            systemInstruction: { parts: [{ text: p.system }] },
            contents: [{ role: "user", parts: [{ text: p.prompt }] }],
            generationConfig: { temperature: p.temperature },
        });
        const parts = (data.candidates && data.candidates[0] && data.candidates[0].content && data.candidates[0].content.parts) || [];
        return parts.map((x) => x.text || "").join("\n");
    }
    // Odoo AI (built in): the same service Odoo uses for "Generate text with AI" in the editor
    return await rpc("/html_editor/generate_text", { prompt: p.system + "\n\n" + p.prompt, conversation_history: [] });
}

async function cgAiSuggest(env, action) {
    const p = action.params || {};
    const notification = env.services.notification;
    const ui = env.services.ui;
    ui.block();
    let text;
    try {
        text = await askAI(p);
    } catch (e) {
        ui.unblock();
        const msg = (e && (e.data && e.data.message)) || (e && e.message) || String(e);
        notification.add(`${p.model_label || "AI"}: ${msg}`, {
            title: p.test ? "AI connection failed" : "AI suggestions are not available right now",
            type: "danger",
            sticky: true,
        });
        return;
    }
    ui.unblock();
    if (p.test) {
        notification.add((text || "(empty answer)").slice(0, 300), {
            title: `AI connection OK: ${p.model_label || ""}`,
            type: "success",
            sticky: true,
        });
        return;
    }
    let items;
    try {
        items = extractJson(text);
    } catch (e) {
        notification.add(e.message, { title: "AI answer not understood", type: "warning", sticky: true });
        return;
    }
    if (!items.length) {
        notification.add("The AI had no suggestions this time.", { type: "info" });
        return;
    }
    return env.services.action.doAction(p.store_action, {
        additionalContext: { cg_ai_items: items, cg_ai_card_id: p.card_id || false, cg_ai_dash_id: p.dash_id || false },
    });
}

registry.category("actions").add("cg_ai_suggest", cgAiSuggest);
