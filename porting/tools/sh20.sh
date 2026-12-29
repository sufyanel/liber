#!/bin/bash
# usage: sh20.sh DB script.py  -> runs script in odoo shell (env available), commits nothing
cd /home/claude/odoo20
/home/claude/venv20/bin/python odoo-bin shell -c /home/claude/odoo20.conf --addons-path=/home/claude/odoo20/addons,/home/claude/odoo20/odoo/addons,/home/claude/port20/liber,/home/claude/port20/stubs -d $1 --no-http < $2 2>&1 | grep -vE "db_host|markdown2|^$"
