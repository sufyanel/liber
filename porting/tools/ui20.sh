#!/bin/bash
# usage: ui20.sh DB action_xmlid [css selector]  -> opens the action in Chrome as admin, fails on JS errors
cd /home/claude/odoo20
UI_ACTION=$2 UI_SELECTOR=${3:-.o_action_manager .o_action} /home/claude/venv20/bin/python odoo-bin -c /home/claude/odoo20.conf --addons-path=/home/claude/odoo20/addons,/home/claude/odoo20/odoo/addons,/home/claude/port20/liber,/home/claude/port20/stubs,/tmp/dbgmod -d $1 $( [ "$(psql -U root -d $1 -tAc "select state from ir_module_module where name='liber_ui_check'")" = installed ] && echo -u || echo -i) liber_ui_check --test-enable --test-tags /liber_ui_check --stop-after-init --log-level=info 2>&1 | grep -E "browser:|tests.result|ERROR" | sed 's/^.*\(browser:\|ERROR\|tests.result\)/\1/' | cut -c1-2500
