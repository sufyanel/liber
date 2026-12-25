import base64, io
import datetime
w=env['threshold.report.wizard'].create({'company_id':env.company.id,'duration':'month','year':str(datetime.date.today().year),'month':str(datetime.date.today().month)})
r=w.action_download_excel(); print({k:(v if k!='url' else v[:80]) for k,v in r.items()})
att=env['ir.attachment'].search([],order='id desc',limit=1); print('attachment', att.name, att.file_size)
import openpyxl
wb=openpyxl.load_workbook(io.BytesIO(att.raw)); ws=wb.active
print([[c.value for c in row] for row in ws.iter_rows(min_row=1,max_row=6)])
for v in ['threshold_report.view_threshold_report_account_mapping_tree']:
    pass
env['threshold.report.account.mapping'].get_views([(False,'list'),(False,'form')]); env['threshold.report.wizard'].get_views([(False,'form')]); env['res.company'].get_views([(False,'form')])
print('PASS threshold_report')
env.cr.rollback()
