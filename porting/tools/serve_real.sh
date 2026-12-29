#!/bin/bash
# usage: serve_real.sh DB -> set test domains, restart Odoo on 8078 for DB, admin/admin login
DB=$1
psql -U root -d $DB -qc "update website set domain = case id when 1 then 'http://liber.test:8078' when 2 then 'http://rbco.test:8078' when 3 then 'http://tc.test:8078' when 4 then 'http://rbc.test:8078' when 7 then 'http://li.test:8078' when 8 then 'http://globe.test:8078' end"
psql -U root -d $DB -qc "update res_users set login='admin' where id=2"
pkill -f "odoo-bin -c /home/claude/odoo20.conf"; sleep 2
cd /home/claude/port20/tools && ./sh20.sh $DB /tmp/pw.py >/dev/null 2>&1
cd /home/claude/odoo20 && nohup /home/claude/venv20/bin/python odoo-bin -c /home/claude/odoo20.conf --addons-path=/home/claude/odoo20/addons,/home/claude/odoo20/odoo/addons,/home/claude/port20/liber,/home/claude/port20/stubs -d $DB --db-filter="^$DB\$" --http-port 8078 --workers 0 > /tmp/srv.log 2>&1 &
sleep 12; curl -s -o /dev/null -w "server %{http_code}\n" http://127.0.0.1:8078/web/login
