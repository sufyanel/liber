#!/bin/bash
# usage: t20.sh "<modules comma>" [base_db] [extra odoo args]  -> installs into a fresh copy of base_db, prints warnings/errors
MODS=$1; BASE=${2:-p20base}; shift; [ $# -gt 0 ] && shift; DB=t_${BASE}_$$
cd /home/claude/odoo20
createdb -U root -T $BASE $DB || exit 1
[ -d /home/claude/data20/filestore/$BASE ] && cp -r /home/claude/data20/filestore/$BASE /home/claude/data20/filestore/$DB
/home/claude/venv20/bin/python odoo-bin -c /home/claude/odoo20.conf --addons-path=/home/claude/odoo20/addons,/home/claude/odoo20/odoo/addons,/home/claude/port20/liber,/home/claude/port20/stubs -d $DB -i $MODS --stop-after-init --log-handler odoo.tools.convert:DEBUG "$@" > /tmp/t20_$$.log 2>&1
grep -q "Failed to" /tmp/t20_$$.log && grep -B2 -A12 "ParseError\|Traceback" /tmp/t20_$$.log | tail -40
grep -E "ERROR|CRITICAL|WARNING" /tmp/t20_$$.log | grep -vE "db_host|markdown2|invalid module names|incompatible version|Missing .author|invalid addons directory" | head -40
echo "DB=$DB LOG=/tmp/t20_$$.log"
