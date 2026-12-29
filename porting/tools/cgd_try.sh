#!/bin/bash
# copy t_base -> t_cgd, update compliance_governance_dashboard from cgd_work, print errors
DB=t_cgd
psql -U root -d postgres -qtAc "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB'" >/dev/null
dropdb -U root --if-exists $DB; createdb -U root -T t_base $DB || exit 1
rm -rf /home/claude/data20/filestore/$DB; cp -r /home/claude/data20/filestore/t_base /home/claude/data20/filestore/$DB 2>/dev/null
cd /home/claude/odoo20
timeout 1500 /home/claude/venv20/bin/python odoo-bin -c /home/claude/odoo20.conf --addons-path=/home/claude/odoo20/addons,/home/claude/odoo20/odoo/addons,/home/claude/port20/liber,/home/claude/port20/stubs,/home/claude/port20/cgd_addons -d $DB -u compliance_governance_dashboard --stop-after-init --http-port 8095 > /tmp/cgd.log 2>&1
if grep -q "Failed to load registry\|Failed to initialize" /tmp/cgd.log; then
  echo FAILED; grep -A14 "ValidationError\|ParseError\|^[a-zA-Z.]*Error:" /tmp/cgd.log | grep -vE "^\s+File|^\s+~|^\s+\^" | head -22 | cut -c1-260
else
  echo OK; psql -U root -d $DB -tAc "select state, latest_version, imported from ir_module_module where name='compliance_governance_dashboard'"
  grep -E " (ERROR|WARNING) .*(compliance|x_compliance|cg_)" /tmp/cgd.log | cut -c1-240 | head -15
fi
