(async () => { try {
 const sleep = ms => new Promise(r => setTimeout(r, ms));
 const env = odoo.__WOWL_DEBUG__.root.env; const A = env.services.action;
 const seen = []; const orig = A.doAction.bind(A);
 A.doAction = async (a, o) => { if (a && a.type === 'ir.actions.report') { seen.push(a); return; } return orig(a, o); };
 for (let i = 0; i < 40 && !document.querySelector('.o_form_view'); i++) await sleep(250);
 const cog = document.querySelector('.o_cp_action_menus button, .o_control_panel .fa-cog')?.closest('button');
 if (!cog) return 'no cog';
 cog.click(); await sleep(1000);
 const pr = [...document.querySelectorAll('.o-dropdown--menu .o-dropdown-item, .o-dropdown--menu button, .o-dropdown--menu .dropdown-toggle')].find(b => b.textContent.trim() === 'Print');
 pr.dispatchEvent(new MouseEvent('mouseenter', {bubbles: true})); pr.click(); await sleep(1000);
 const item = [...document.querySelectorAll('.dropdown-menu .dropdown-item, .o-dropdown--menu .o-dropdown-item')].find(b => b.textContent.trim() === 'Labels');
 if (!item) return 'no Labels item: ' + [...document.querySelectorAll('.o-dropdown--menu .o-dropdown-item, .dropdown-menu .dropdown-item')].map(b=>b.textContent.trim()).join('|');
 item.click();
 for (let i = 0; i < 40 && !document.querySelector('.modal input[value="demo_label"], .modal [data-value="demo_label"]'); i++) await sleep(250);
 const radio = document.querySelector('.modal input[value="demo_label"]') || [...document.querySelectorAll('.modal label')].find(l => /Demo V\.8/.test(l.textContent));
 if (!radio) return 'no demo radio; modal=' + (document.querySelector('.modal')?.innerText || 'none').slice(0, 400);
 radio.click(); await sleep(800);
 const ok = [...document.querySelectorAll('.modal footer button, .modal .modal-footer button')].find(b => /^(Confirm|Print)$/i.test(b.textContent.trim()));
 ok.click();
 for (let i = 0; i < 40 && !seen.length; i++) await sleep(250);
 await sleep(15000);
 const net = performance.getEntriesByType('resource').map(e => e.name).filter(n => /report|call_button|action\/run/.test(n));
 if (!seen.length) return 'net=' + JSON.stringify(net) + ' modal=' + (document.querySelector('.modal')?.innerText || 'none').slice(0, 200) + ' ; modal=' + (document.querySelector('.modal')?.innerText || 'none').slice(0, 300);
 const a = seen[0]; const ids = (a.context && a.context.active_ids) || [];
 const url = '/report/pdf/' + a.report_name + '/' + ids.join(',');
 const r = await fetch(url); const buf = new Uint8Array(await r.arrayBuffer());
 return JSON.stringify({report: a.report_name, active_model: a.context && a.context.active_model, active_ids: ids, data: a.data, status: r.status, pdf: String.fromCharCode(...buf.slice(0, 4)), bytes: buf.length});
} catch (e) { return 'ERR ' + e.message + ' | modal=' + (document.querySelector('.modal')?.innerText || 'none').replace(/\s+/g,' ').slice(0, 500); } })()