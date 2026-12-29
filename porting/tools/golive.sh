#!/bin/bash
# Go-live rehearsal on a fresh copy of Odoo's upgraded database (upgraded_base, untouched): one update run of every
# module in this repository. Retired modules are removed and new modules installed by that same run.
DB=${1:-t_golive}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
MODS=$(ls -d $REPO/*/__manifest__.py | xargs -n1 dirname | xargs -n1 basename | tr '\n' ',' | sed 's/,$//')
dropdb --if-exists $DB && createdb -T upgraded_base $DB || exit 1
odoo-bin -c ${ODOO_CONF:-/home/claude/odoo20.conf} -d $DB -u $MODS --stop-after-init > /tmp/$DB.log 2>&1
grep -E "Traceback|ParseError|Failed to load" /tmp/$DB.log | head -5
psql -d $DB -tAc "select name, state from ir_module_module where state not in ('installed','uninstalled','uninstallable')"
