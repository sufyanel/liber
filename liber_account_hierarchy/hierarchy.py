import logging
import re

_logger = logging.getLogger(__name__)

HEADER_TYPES = ('off_balance',)  # the upgrade turned account_parent's 'view' accounts into off-balance ones


def header_key(code):
    """The code prefix a header account covers.

    01.1.100 -> '01.1.1' (covers 01.1.101 ... 01.1.199, 01.1.1.104 ...)
    01.1     -> '01.1.'  (covers 01.1.*)
    02.1.1001 -> '02.1.1001.'
    """
    segments = code.split('.')
    last = segments[-1]
    if len(segments) >= 3 and len(last) >= 3 and last.endswith('00'):
        return '.'.join(segments[:-1] + [last.rstrip('0')])
    return code + '.'


TOP_CODE = re.compile(r'^\d{2}$')
SCHEME_CODE = re.compile(r'^\d{2}\.')     # Liber's dotted scheme: 01.1.101          # "06": a top-level section of Liber's dotted chart
NAME_PREFIX = re.compile(r'^(\.\d+)\s*')    # ".4 Expenses": company number prefix used in Liber's names


# top sections of Liber's chart by name -> account types they hold
SECTION_KEYWORDS = [
    ('asset', ['asset_receivable', 'asset_cash', 'asset_current', 'asset_non_current', 'asset_prepayments', 'asset_fixed']),
    ('liabilit', ['liability_payable', 'liability_credit_card', 'liability_current', 'liability_non_current']),
    ('equity', ['equity', 'equity_unaffected']),
    ('income', ['income', 'income_other']),
    ('cost', ['expense_direct_cost']),
    ('expense', ['expense', 'expense_depreciation', 'expense_other', 'expense_direct_cost']),
]


def is_header(account):
    """Off-balance section accounts, plus an account sitting on a top-level code ("06") even if it has
    postings (Tooling Components' "06 Expenses" carries 3,676 lines; Odoo 20 accepts any account as parent)."""
    return bool(account.code) and (account.account_type in HEADER_TYPES or bool(TOP_CODE.match(account.code)))


def plan_company(accounts):
    """{account: parent} for the accounts of one company (codes read in that company)."""
    headers = [(header_key(a.code), a) for a in accounts if is_header(a)]
    plan = {}
    for account in accounts:
        if not account.code:
            continue
        best = None
        for key, header in headers:
            if header == account or not account.code.startswith(key):
                continue
            if best is None or len(key) > len(best[0]):
                best = (key, header)
        if best:
            plan[account] = best[1]
    # drop anything that would loop (two headers covering each other)
    for account in list(plan):
        seen, node = {account}, plan.get(account)
        while node is not None:
            if node in seen:
                _logger.warning("Account hierarchy: cycle at %s, left unlinked", account.code)
                plan.pop(account, None)
                break
            seen.add(node)
            node = plan.get(node)
    place_by_type(accounts, plan)
    return plan


def ancestors(account, plan):
    chain, node = [], plan.get(account)
    while node is not None and node not in chain:
        chain.append(node)
        node = plan.get(node)
    return chain


def place_by_type(accounts, plan):
    """Accounts with Odoo-style numeric codes (121000, 1121xx...) have no dotted header. Each goes under the
    deepest header shared by all of the company's dotted accounts of the same type (e.g. Expense -> 06,
    Current Assets -> 01.1). A type whose dotted accounts sit under different top sections stays at top level."""
    by_type = {}
    for account in accounts:
        if account in plan and SCHEME_CODE.match(account.code or '') and not is_header(account):
            by_type.setdefault(account.account_type, []).append(ancestors(account, plan))
    common = {}
    for account_type, chains in by_type.items():
        shared = [h for h in chains[0] if all(h in c for c in chains[1:])]
        if shared:
            common[account_type] = shared[0]   # deepest
    sections = {}
    for header in accounts:
        if is_header(header) and TOP_CODE.match(header.code):
            name = NAME_PREFIX.sub('', header.name or '').strip().lower()
            for keyword, section_types in SECTION_KEYWORDS:
                if name.startswith(keyword):
                    for t in section_types:
                        sections.setdefault(t, header)
    for account in accounts:
        if account in plan or is_header(account) or not account.code or SCHEME_CODE.match(account.code):
            continue
        # deepest header shared by the type; otherwise the top section of the type (Asset, Liability...)
        parent = common.get(account.account_type) or sections.get(account.account_type)
        if parent and parent != account:
            plan[account] = parent


def create_missing_headers(env, company, accounts):
    """A top section used by dotted codes (01.1.101...) but with no "01" account in this company gets one,
    named like the same section in the other companies (Liber Holdings had no "01 Asset")."""
    # mail_notrack: account codes are per company, and tracking batched across companies reads them in the
    # wrong company, which logged a false "Code: 01.1 -> None" line on every account touched.
    Account = env['account.account'].sudo().with_company(company).with_context(mail_notrack=True)
    codes = {a.code for a in accounts if a.code}
    prefix = next((m.group(1) for a in accounts if is_header(a) for m in [NAME_PREFIX.match(a.name or '')] if m), None)
    created = Account.browse()
    for top in sorted({c[:2] for c in codes if re.match(r'^\d{2}\.', c)} - codes):
        others = env['account.account'].sudo().search([('account_type', '=', 'off_balance'), ('company_ids', 'not in', company.id)])
        base = None
        for other in others:
            other_company = other.company_ids[:1]
            if other.with_company(other_company).code == top:
                base = NAME_PREFIX.sub('', other.name or '').strip()
                break
        if not base or not prefix:
            _logger.warning("Account hierarchy: %s has no %s section account and no name to copy", company.name, top)
            continue
        created |= Account.create({'code': top, 'name': '%s %s' % (prefix, base), 'account_type': 'off_balance',
                                   'company_ids': [(6, 0, company.ids)]})
    return created


def build_account_hierarchy(env, overwrite=False):
    """Link accounts to their header account. Returns a summary per company."""
    # parent_id is not a tracked field; see create_missing_headers for why tracking is switched off here.
    Account = env['account.account'].sudo().with_context(active_test=False, mail_notrack=True)
    summary = []
    for company in env['res.company'].sudo().search([]):
        accounts = Account.with_company(company).search([('company_ids', 'in', company.id)])
        accounts = accounts.filtered(lambda a: len(a.company_ids) == 1 or a.company_ids[:1] == company)
        created = create_missing_headers(env, company, accounts)
        accounts |= created
        plan = plan_company(accounts)
        linked = kept = 0
        for account, parent in plan.items():
            if account.parent_id == parent:
                continue
            if account.parent_id and not overwrite:
                kept += 1
                continue
            if company not in parent.company_ids:
                continue
            account.parent_id = parent
            linked += 1
        roots = accounts.filtered(lambda a: a not in plan)
        orphans = roots.filtered(lambda a: not is_header(a))
        line = {
            'company': company.name, 'accounts': len(accounts), 'linked': linked, 'kept': kept,
            'headers_created': created.mapped(lambda a: '%s %s' % (a.with_company(company).code, a.name)),
            'roots': len(roots), 'unplaced': sorted(orphans.mapped(lambda a: '%s %s' % (a.code, a.name))),
        }
        summary.append(line)
        _logger.info("Account hierarchy %s", line)
    return summary
