import io
import json
import re

from odoo import http
from odoo.http import request
try:
    from odoo.http.stream import content_disposition
except ImportError:  # Odoo 19
    from odoo.http import content_disposition


def _safe_name(text):
    return re.sub(r'[^\w ]+', ' ', text or 'reconciliation').strip()


class ReconController(http.Controller):

    @http.route('/recon/comparison/<int:comparison_id>/json', type='http', auth='user')
    def comparison_json(self, comparison_id, **kw):
        comparison = request.env['recon.comparison'].browse(comparison_id)
        comparison.check_access('read')
        data = json.dumps(comparison._export_dict(), indent=2, default=str)
        return request.make_response(data, headers=[
            ('Content-Type', 'application/json'),
            ('Content-Disposition', content_disposition('%s.json' % _safe_name(comparison.name))),
        ])

    @http.route('/recon/run/<int:run_id>/xlsx', type='http', auth='user')
    def run_xlsx(self, run_id, **kw):
        import xlsxwriter
        run = request.env['recon.run'].browse(run_id)
        run.check_access('read')
        comparison = run.comparison_id
        sources = comparison._column_sources()
        measures = comparison.measure_ids
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {'in_memory': True})
        bold = book.add_format({'bold': True})
        head = book.add_format({'bold': True, 'bg_color': '#4A2E8C', 'font_color': '#FFFFFF', 'text_wrap': True})
        num = book.add_format({'num_format': '#,##0.00;[Red]-#,##0.00'})
        red = book.add_format({'bg_color': '#FDE2E1'})

        sheet = book.add_worksheet('Summary')
        sheet.set_column(0, 0, 32)
        sheet.set_column(1, 6, 18)
        info = [
            ('Comparison', comparison.name), ('Run', run.name), ('Period', run.period_label),
            ('Companies', ', '.join(run.company_ids.mapped('name'))),
            ('Result', dict(run._fields['result'].selection).get(run.result, '')),
            ('Review', dict(run._fields['review_state'].selection).get(run.review_state, '')),
            ('Prepared by', run.prepared_by.name or ''), ('Approved by', run.approved_by.name or ''),
            ('Lines', run.line_count), ('Agree', run.matched_count), ('Different', run.different_count),
            ('Only in A', run.only_base_count), ('Missing in A', run.only_other_count),
            ('Unexplained difference', run.unexplained_difference),
        ]
        for r, (k, v) in enumerate(info):
            sheet.write(r, 0, k, bold)
            sheet.write(r, 1, v, num if isinstance(v, float) else None)
        r = len(info) + 1
        sheet.write_row(r, 0, ['Measure', 'Source', 'Total', 'Difference vs A'], head)
        for s in run.summary_ids:
            r += 1
            sheet.write_row(r, 0, [s.measure_id.name, '%s %s' % (s.letter, s.source_id.name)])
            sheet.write_number(r, 2, s.total, num)
            sheet.write_number(r, 3, s.difference, num)

        lines = book.add_worksheet('Lines')
        cols = ['Key', 'Status', 'Resolution', 'Reason', 'Owner', 'Note']
        for m in measures:
            for src in sources:
                cols.append('%s %s' % (m.name, src.letter))
            for src in sources[1:]:
                cols.append('%s diff %s-A' % (m.name, src.letter))
        lines.write_row(0, 0, cols, head)
        lines.set_column(0, 0, 40)
        lines.set_column(1, len(cols), 15)
        status = dict(request.env['recon.run.line']._fields['status'].selection)
        resolution = dict(request.env['recon.run.line']._fields['resolution'].selection)
        for i, line in enumerate(run.line_ids, start=1):
            vals = {(v.measure_id.id, v.source_id.id): v for v in line.value_ids}
            row = [line.name or '', status.get(line.status, ''), resolution.get(line.resolution, ''),
                   line.reason_id.name or '', line.assigned_user_id.name or '', line.note or '']
            lines.write_row(i, 0, row, red if line.status != 'matched' and line.resolution == 'open' else None)
            c = len(row)
            for m in measures:
                for src in sources:
                    v = vals.get((m.id, src.id))
                    lines.write_number(i, c, v.value if v else 0.0, num)
                    c += 1
                for src in sources[1:]:
                    v = vals.get((m.id, src.id))
                    lines.write_number(i, c, v.difference if v else 0.0, num)
                    c += 1
        lines.autofilter(0, 0, max(run.stored_line_count, 1), len(cols) - 1)
        lines.freeze_panes(1, 1)

        if any(l.row_ids for l in run.line_ids):
            rows = book.add_worksheet('Matched lines')
            rows.write_row(0, 0, ['Group', 'Status', 'Source', 'Date', 'Reference', 'Description', 'Amount', 'Matched by'], head)
            r = 0
            for line in run.line_ids:
                for row in line.row_ids:
                    r += 1
                    rows.write_row(r, 0, [line.sequence, status.get(line.status, ''), '%s %s' % (row.letter, row.source_id.name),
                                          str(row.date or ''), row.reference or '', row.description or ''])
                    rows.write_number(r, 6, row.amount, num)
                    rows.write(r, 7, line.rule_name or '')
        if run.finding_ids:
            fs = book.add_worksheet('Findings')
            fs.write_row(0, 0, ['Line', 'Explainer', 'Reason', 'Records', 'Amount', 'Explains', 'What to do'], head)
            for i, f in enumerate(run.finding_ids, start=1):
                fs.write_row(i, 0, [f.line_name or '(whole run)', f.explainer_id.name or '', f.reason_id.name or '', f.count])
                fs.write_number(i, 4, f.amount, num)
                fs.write_row(i, 5, ['Yes' if f.explains else '', f.help_text or ''])
        book.close()
        return request.make_response(output.getvalue(), headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition('%s %s.xlsx' % (_safe_name(comparison.name), _safe_name(run.name)))),
        ])
