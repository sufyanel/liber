#!/bin/bash
# usage: real_up.sh DB "mods"  -> fresh copy of liber20 (pristine upgrade), -u mods, prints errors + module states
DB=$1; MODS=$2
dropdb -U root --if-exists $DB; createdb -U root -T liber20 $DB && rm -rf /home/claude/data20/filestore/$DB && cp -r /home/claude/data20/filestore/l20a /home/claude/data20/filestore/$DB
cd /home/claude/odoo20 && timeout 1700 /home/claude/venv20/bin/python odoo-bin -c /home/claude/odoo20.conf --addons-path=/home/claude/odoo20/addons,/home/claude/odoo20/odoo/addons,/home/claude/port20/liber,/home/claude/port20/stubs -d $DB -u $MODS --stop-after-init --log-handler odoo.tools.convert:DEBUG --http-port 8093 > /tmp/$DB.log 2>&1
grep -E "ParseError: while|ValidationError|Exception:|Error: |cannot be located|forbidden|AssertionError|KeyError|AttributeError|Failed to load|UserError" /tmp/$DB.log | grep -v "db_host" | cut -c1-280 | head -10
psql -U root -d $DB -tAc "select name||' '||state||' '||coalesce(latest_version,'') from ir_module_module where name in ($(echo $MODS | sed "s/[^,]*/'&'/g"))"
