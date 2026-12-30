import logging
import re
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime

import psycopg2

from odoo import _, fields, models
from odoo.exceptions import AccessError, MissingError
from odoo.orm.query import Query
from odoo.tools import SQL

from . import presentation, search_text
from .compat import Domain, check_access, filtered_access, has_access

_logger = logging.getLogger(__name__)

NUMERIC_FIELD_TYPES = {"integer", "float", "monetary"}
CONTAINS_MODES = {"exact_prefix_contains", "prefix_contains", "contains"}
PREFIX_MODES = {"exact_prefix", "exact_prefix_contains", "prefix_contains"}
EXACT_MODES = {"exact", "exact_prefix", "exact_prefix_contains"}
NOTHING = [("id", "in", [])]

# Up to this many related records are looked up once and matched by id.
RELATED_LOOKUP_LIMIT = 3000
# Matches are counted up to this many; beyond it the browser shows "1000+".
COUNT_LIMIT = 1000
# More than field weight, state and recent use can add up to (90 + 60 + 30).
OWN_NUMBER_POINTS = 200
# Texts that hold the numbers of other documents.
NUMBER_FIELDS = {"payment_reference", "origin", "invoice_origin"}

# Document status can live beside the main workflow state, for example a posted
# invoice that is also "paid".
STATUS_FIELDS = ("state", "payment_state", "invoice_status", "delivery_status", "stage_id")

# Messages people wrote. The bulk of a database is "notification": tracked changes.
NOTE_MESSAGE_TYPES = ("comment", "email", "email_outgoing")
# People also remember the net total or what is still due.
OTHER_AMOUNT_FIELDS = ("amount_untaxed", "amount_residual")

# Standard fields of apps that were discovered rather than configured: payments,
# expenses, point of sale orders, opportunities, tasks.
DISCOVERED_ROLES = {
    "amount": (("amount_total", "amount", "total_amount", "expected_revenue"), ("monetary",)),
    "currency": (("currency_id", "company_currency"), ("many2one",)),
    "date": (
        ("date", "invoice_date", "date_order", "date_begin", "date_start", "scheduled_date", "date_deadline"),
        ("date", "datetime"),
    ),
    "partner": (("partner_id",), ("many2one",)),
    "state": (("state",), ("selection",)),
}

# Shortcuts that name a subset of a model. The engine retries without the subset
# when it is empty, so "quote 26" still finds an order that was confirmed since.
SHORTCUT_SCOPES = {
    "account.move": {
        ("inv", "invoice", "invoices", "fac"): [("move_type", "in", ["out_invoice", "out_refund"])],
        ("bill", "bills", "vbill"): [("move_type", "in", ["in_invoice", "in_refund"])],
        ("journal",): [("move_type", "=", "entry")],
    },
    "sale.order": {("quote", "quotation"): [("state", "in", ["draft", "sent"])]},
    "purchase.order": {("rfq",): [("state", "in", ["draft", "sent", "to approve"])]},
    "stock.picking": {
        ("delivery", "out", "ship"): [("picking_type_code", "=", "outgoing")],
        ("receipt", "in"): [("picking_type_code", "=", "incoming")],
    },
}

# Without these, "+ Invoice" opens a blank journal entry instead of an invoice.
SHORTCUT_CREATE_CONTEXT = {
    "account.move": {
        ("bill", "bills", "vbill"): {"default_move_type": "in_invoice"},
        ("journal",): {"default_move_type": "entry"},
        (): {"default_move_type": "out_invoice"},
    },
}


def _shortcut_value(table, model_name, prefix):
    options = table.get(model_name, {})
    prefix = (prefix or "").lower()
    for prefixes, value in options.items():
        if prefix in prefixes:
            return value
    return options.get((), type(next(iter(options.values()), []))())


def shortcut_scope(model_name, prefix):
    return list(_shortcut_value(SHORTCUT_SCOPES, model_name, prefix) or [])


def shortcut_create_context(model_name, prefix):
    return dict(_shortcut_value(SHORTCUT_CREATE_CONTEXT, model_name, prefix) or {})


@dataclass
class SearchRequest:
    """One fully interpreted search, shared by every provider it is sent to."""
    syntax: search_text.QuerySyntax
    variants: list = field(default_factory=list)
    company_ids: list = field(default_factory=list)
    scope: list = field(default_factory=list)
    # (first day, last day) chosen in the window; a date in the query replaces it.
    period: tuple = None
    match_any: bool = False
    # A shortcut or document name chose the model.
    targeted: bool = False
    decimal_point: str = "."
    # (model, words) -> ids of matching related records, shared by all providers.
    related: dict = field(default_factory=dict)

    @property
    def text(self):
        return self.syntax.text

    @property
    def tokens(self):
        return self.syntax.tokens

    @property
    def document_number(self):
        """("inv2026", 8) for "INV 2026 8", ("", 26) for "26", None for text."""
        match = re.fullmatch(r"(.*?)(\d{1,12})", search_text.fold(self.text).strip())
        if not match or "%" in match.group(1):
            return None
        return re.sub(r"[\W_]", "", match.group(1)), int(match.group(2))

    @property
    def is_empty(self):
        return not (self.tokens or self.syntax.has_filters or self.scope)


@dataclass
class SearchHits:
    records: object
    domain: list
    truncated: bool = False
    count: int = 0
    incomplete: bool = False


def _as_single(domain):
    """Prefix a multi-condition domain so it can be combined as one operand."""
    operands = 0
    for leaf in domain:
        operands += -1 if leaf in ("&", "|") else 0 if leaf == "!" else 1
    return ["&"] * (operands - 1) + list(domain)


def _any_of(clauses):
    """OR several domains. No alternatives means nothing can match."""
    clauses = [clause for clause in clauses if clause and clause != NOTHING]
    if not clauses:
        return NOTHING
    return ["|"] * (len(clauses) - 1) + [leaf for clause in clauses for leaf in _as_single(clause)]


class ConfiguredSearchProvider:
    """Runtime adapter for an administrator-defined provider configuration."""

    def __init__(self, env, configuration):
        self.env = env
        self.configuration = configuration
        self._name = "global.search.configured.%s" % configuration.key
        self._readable_search_fields = None
        self._lines = None
        self._fields_config = None
        self._amounts = None

    def _get_target_model(self):
        return self.configuration.model_name

    def _get_shorthand_prefixes(self):
        return self.configuration._get_prefixes()

    def _get_family(self):
        return self.configuration.family or "business_records"

    def _search_provider_enabled(self):
        model_name = self._get_target_model()
        if model_name not in self.env:
            return False
        return self.configuration._is_enabled_for_company(self.env.company)

    def _active_lines(self):
        if self._lines is None:
            self._lines = self.configuration.field_ids.filtered("active").sorted(
                lambda line: (-line.weight, line.sequence, line.id),
            )
        return self._lines

    def _search_lines(self):
        """Searchable lines the current user may read, best field first."""
        readable = self._get_readable_search_fields()
        return [
            line for line in self._active_lines()
            if line.use_in_search and line.field_name in readable
        ]

    def _get_search_fields_config(self):
        if self._fields_config is None:
            self._fields_config = self._build_search_fields_config()
        return self._fields_config

    def _build_search_fields_config(self):
        lines = self._active_lines()
        search_lines = lines.filtered("use_in_search")

        def role(name):
            line = lines.filtered(lambda item: item.display_role == name)[:1]
            return line.field_name if line else self._discovered_field(name)

        reference = role("reference")
        primary = []
        if reference:
            primary.append(reference)
        primary.extend(line.field_name for line in search_lines if line.field_name not in primary)
        return {
            "primary": primary,
            "partner": role("partner"),
            "amount": role("amount"),
            "currency": role("currency"),
            "date": role("date"),
            "state": role("state"),
            "owner": role("owner"),
            "title": role("title"),
            "subtitle": role("subtitle"),
            "icon": self.configuration.icon or "fa-file-text-o",
            "module_icon": presentation.app_icon(
                self.env, self._get_target_model(), self.configuration.module_icon or ""),
            "model_label": self.configuration.name,
        }

    def _discovered_field(self, role):
        """The standard field for a role that discovery left open. Configured
        providers keep exactly what their administrator chose."""
        configuration = self.configuration
        if role not in DISCOVERED_ROLES or configuration.customized or not (
            configuration.preset_key or "").startswith("auto_"):
            return None
        names, types = DISCOVERED_ROLES[role]
        model_fields = self.env[self._get_target_model()]._fields
        return next((
            name for name in names
            if name in model_fields and model_fields[name].type in types
            # A payment keeps its date and status on its journal entry.
            and (model_fields[name].store or model_fields[name].inherited)
        ), None)

    def _get_company_domain(self, company_ids=None):
        Model = self.env[self._get_target_model()]
        if "company_id" not in Model._fields:
            return []
        company_ids = company_ids or self.env.context.get("allowed_company_ids") or [self.env.company.id]
        field_def = Model._fields["company_id"]
        if not getattr(field_def, "required", False):
            return ["|", ("company_id", "=", False), ("company_id", "in", company_ids)]
        return [("company_id", "in", company_ids)]

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def _selection_keys(self, field_name, text, whole=False):
        """Selection values whose translated label or key matches the text."""
        needle = search_text.fold(text)
        description = self.env[self._get_target_model()]._fields[field_name].get_description(
            self.env, ["selection"])
        return [
            key for key, label in description.get("selection") or []
            if key and any(
                (candidate == needle) if whole else candidate.startswith(needle)
                for candidate in (search_text.fold(key).replace("_", " "), search_text.fold(key), search_text.fold(label))
            )
        ]

    def _day_domain(self, field_name, start, end):
        return self.env["global.search.period"]._day_domain(self._get_target_model(), field_name, start, end)

    def _exact_clauses(self, line, value):
        """Equality clauses for one field; each clause is a domain."""
        name, kind = line.field_name, line.field_type
        if kind == "selection":
            keys = self._selection_keys(name, value, whole=True)
            return [[(name, "in", keys)]] if keys else []
        if kind in {"char", "text"}:
            return [[(name, "=ilike", search_text.escape_like(value))]]
        if kind == "many2one":
            return [[(name, "ilike", search_text.escape_like(value))]]
        if kind in NUMERIC_FIELD_TYPES:
            try:
                number = float(str(value).replace(",", ""))
            except ValueError:
                return []
            if kind == "integer":
                # PostgreSQL int4 bounds; a longer number cannot match anyway.
                return [[(name, "=", int(number))]] if number.is_integer() and abs(number) < 2 ** 31 else []
            # Odoo 17 rounds these to the decimals of the field before it compares.
            return [[(name, ">=", number - 0.004), (name, "<=", number + 0.004)]]
        if kind in {"date", "datetime"}:
            try:
                day = date.fromisoformat(str(value))
            except ValueError:
                return []
            return [self._day_domain(name, day, day)]
        return []

    def _usable_filter(self, name):
        """Whether the user may filter this model on a field."""
        Model = self.env[self._get_target_model()]
        model_field = Model._fields.get(name) if name else None
        return bool(
            model_field and (model_field.store or model_field.search)
            and Model.fields_get([name], attributes=["type"]),
        )

    def _amount_fields(self):
        """The displayed amount, then the others that name the same document."""
        if self._amounts is None:
            main = self._get_search_fields_config().get("amount")
            self._amounts = [
                name for name in dict.fromkeys((main, *OTHER_AMOUNT_FIELDS)) if self._usable_filter(name)
            ] if self._usable_filter(main) else []
        return self._amounts

    def _amount_domain(self, span):
        """Records with an amount inside [lowest, below)."""
        return _any_of([[(name, ">=", span[0]), (name, "<", span[1])] for name in self._amount_fields()])

    def _date_domain(self, start, end):
        """Records of a period, or None when this model has no date."""
        name = self._get_search_fields_config().get("date")
        if not self._usable_filter(name):
            return None
        domain = self._day_domain(name, start, end)
        if self._get_target_model() == "account.move" and name == "invoice_date":
            # Journal entries have only an accounting date.
            entries = [("move_type", "=", "entry")] + self._day_domain("date", start, end)
            domain = _any_of([domain, entries])
        return domain

    def period_domain(self, period):
        """Records of the period chosen in the window. Contacts and products are no
        documents of a day, so they stay."""
        name = self._get_search_fields_config().get("date")
        if not period or name == "create_date":
            return []
        return self._date_domain(*period) or []

    def _token_domain(self, token, without=None, decimal_point="."):
        """Records where any configured field matches one word. ``without`` leaves
        one field out."""
        clauses = []
        amount = search_text.bare_amount(token, decimal_point)
        if amount:
            clauses.append(self._amount_domain(amount))
        escaped = search_text.escape_like(token)
        digits = search_text.phone_digits(token)
        phone_search = False
        for line in self._search_lines():
            name, kind, mode = line.field_name, line.field_type, line.match_mode
            if name == without:
                continue
            if kind in {"char", "text", "many2one"} and mode in CONTAINS_MODES:
                clauses.append([(name, "ilike", escaped)])
                if digits and kind == "char" and self._is_phone_field(name):
                    if "phone_mobile_search" in self.env[self._get_target_model()]._fields:
                        phone_search = True
                    else:
                        # Digits in order, with any formatting between them.
                        clauses.append([(name, "ilike", "%".join(digits))])
            elif kind == "char" and mode in PREFIX_MODES:
                clauses.append([(name, "=ilike", escaped + "%")])
            elif kind == "selection" and mode != "exact":
                keys = self._selection_keys(name, token)
                if keys:
                    clauses.append([(name, "in", keys)])
            else:
                clauses.extend(self._exact_clauses(line, token))
        # Odoo refuses fewer than three digits, which would lose every contact.
        if phone_search and len(digits) >= 3:
            clauses.append([("phone_mobile_search", "ilike", digits)])
        return _any_of(clauses)

    @staticmethod
    def _is_phone_field(name):
        return any(part in name for part in ("phone", "mobile", "fax"))

    def _reference_lines(self):
        """The document number, or the title when a model has no number."""
        lines = [line for line in self._search_lines() if line.field_type == "char"]
        return (
            [line for line in lines if line.display_role == "reference"]
            or [line for line in lines if line.display_role == "title"][:1]
        )

    def _identity_domain(self, request, overflow=True):
        """Whole-query equality plus document-number forms: "26" -> S00026.

        Unless the word search overflowed, it already returned every field equal
        to the text, so those comparisons are left out."""
        clauses = []
        spellings = [variant for variant in dict.fromkeys(request.variants) if variant != request.text]
        reference_names = {line.field_name for line in self._reference_lines()}
        for line in self._search_lines():
            if line.match_mode not in EXACT_MODES or line.field_type == "many2one":
                continue
            covered = line.field_type in {"char", "text"} and line.match_mode in CONTAINS_MODES
            variants = [request.text] if overflow or not covered else []
            if not covered or line.field_name in reference_names:
                # "S-26" and "S/26" are spellings of a number, not of an email.
                variants += spellings
            for variant in variants:
                clauses.extend(self._exact_clauses(line, variant))
        document = request.document_number
        if document:
            value = str(document[1])
            # "wh/out/8" -> wh%out%, so padding and separators may differ.
            start = "%".join(re.findall(r"[^\W\d_]+|\d+", request.text)[:-1])
            for line in self._reference_lines():
                if line.match_mode not in CONTAINS_MODES:
                    continue
                endings = {"%" + value.zfill(width) for width in (5, 6)}
                for width in range(len(value), 6):
                    padded = value.zfill(width)
                    endings |= {"%/" + padded, "%-" + padded}
                clauses.extend([(line.field_name, "=ilike", start + ending)] for ending in sorted(endings))
        return _any_of(clauses)

    def _filter_domain(self, syntax):
        """Domain for structured filters, or None when this model lacks the
        field a filter needs (the provider then cannot contribute results)."""
        config = self._get_search_fields_config()
        Model = self.env[self._get_target_model()]
        usable = self._usable_filter
        domain = []
        if syntax.amounts:
            name = config.get("amount")
            if not usable(name):
                return None
            domain += [(name, operator, value) for operator, value in syntax.amounts]
        if syntax.exact_amount:
            if not self._amount_fields():
                return None
            domain += self._amount_domain(syntax.exact_amount)
        if syntax.date_from or syntax.date_to:
            dated = self._date_domain(syntax.date_from, syntax.date_to)
            if dated is None:
                return None
            domain += dated
        if syntax.status:
            clauses = []
            for name in dict.fromkeys(filter(None, (config.get("state"), *STATUS_FIELDS))):
                if not usable(name):
                    continue
                kind = Model._fields[name].type
                if kind == "selection":
                    keys = self._selection_keys(name, syntax.status.replace("_", " "))
                    if keys:
                        clauses.append([(name, "in", keys)])
                elif kind == "many2one":
                    clauses.append([(name, "ilike", search_text.escape_like(syntax.status))])
            if not clauses:
                return None
            domain += _any_of(clauses)
        if syntax.owner:
            name = config.get("owner") or "user_id"
            if not usable(name) or Model._fields[name].type != "many2one":
                return None
            if search_text.fold(syntax.owner) in ("me", "my", "mine"):
                domain.append((name, "=", self.env.uid))
            else:
                domain.append((name, "ilike", search_text.escape_like(syntax.owner)))
        return domain

    def _base_domain(self, request):
        filters = self._filter_domain(request.syntax)
        if filters is None:
            return None
        if (
            not request.targeted and not request.tokens
            and (request.syntax.date_from or request.syntax.date_to)
            and self._get_search_fields_config().get("date") == "create_date"
        ):
            # "today" asks for documents, not for products entered today.
            return None
        domain = self._get_company_domain(request.company_ids) + list(request.scope) + filters
        if not (request.syntax.date_from or request.syntax.date_to):
            domain += self.period_domain(request.period)
        for token in request.syntax.excluded:
            clause = self._token_domain(token)
            if clause != NOTHING:
                domain += ["!"] + _as_single(clause)
        return domain

    def _match_domain(self, request):
        """Every word must match some field, in any order and across fields."""
        clauses = [
            self._token_domain(token, decimal_point=request.decimal_point) for token in request.tokens]
        if not clauses:
            return []
        if request.match_any:
            return _any_of(clauses)
        return [leaf for clause in clauses for leaf in _as_single(clause)]

    def _executable(self, domain, request):
        """The same domain, with related-record conditions the database can index.

        "partner_id ilike x" becomes a subquery that PostgreSQL cannot combine
        with the document's own indexes, and every provider would repeat it. A few
        matching contacts are looked up once and compared by id. For a word that
        matches many, each document checks its own contact instead."""
        model_fields = self.env[self._get_target_model()]._fields
        converted = []
        for leaf in domain:
            if self._is_elsewhere(leaf):
                leaf = self._text_elsewhere(tuple(leaf), request)
            elif (
                isinstance(leaf, (tuple, list)) and leaf[1] == "ilike"
                and leaf[0] in model_fields and model_fields[leaf[0]].type == "many2one"
                and model_fields[leaf[0]].store
            ):
                leaf = self._related_condition(leaf[0], (leaf[2],), request)
            converted.append(leaf)
        return Domain(converted)

    def _is_elsewhere(self, leaf):
        """Whether this condition is on a text kept in another table, such as the
        name of a product variant."""
        if not isinstance(leaf, (tuple, list)) or leaf[1] not in ("ilike", "=ilike"):
            return False
        text = self.env[self._get_target_model()]._fields.get(leaf[0])
        return bool(text) and text.type in ("char", "text") and (text.inherited or not text.store)

    def _text_elsewhere(self, leaf, request):
        """Next to conditions on the record itself PostgreSQL cannot use any index
        for such a text, and reads both tables. On its own it can."""
        Model = self.env[self._get_target_model()]
        key = (Model._name, "text", leaf)
        if key not in request.related:
            ids = Model._search([leaf], limit=RELATED_LOOKUP_LIMIT + 1).get_result_ids()
            request.related[key] = list(ids) if len(ids) <= RELATED_LOOKUP_LIMIT else None
        ids = request.related[key]
        return leaf if ids is None else ("id", "in", ids)

    def _executable_match(self, base, match, request):
        """``base + match`` in a form that stays fast for common words.

        When a word matches thousands of contacts, checking every document for
        every word reads the whole table. The same documents are found faster as:
        those whose one contact matches all the words, or those with at least one
        word in a field of their own, which an index can find."""
        base = self._executable(base, request)
        full = self._executable(match, request)
        Model = self.env[self._get_target_model()]
        related = [
            line.field_name for line in self._search_lines()
            if line.field_type == "many2one" and line.match_mode in CONTAINS_MODES
            and Model._fields[line.field_name].store
        ]
        words = tuple(search_text.escape_like(token) for token in request.tokens)
        excluded = tuple(search_text.escape_like(token) for token in request.syntax.excluded)
        if (
            request.match_any or len(related) != 1 or len(words) + len(excluded) < 2 or not words
            or Model._fields[related[0]].comodel_name == Model._name
        ):
            return base & full
        comodel_name = Model._fields[related[0]].comodel_name
        if not any(
            request.related.get((comodel_name, (word,), ()), ()) is None for word in words + excluded
        ):
            return base & full
        own = Domain.OR(
            self._executable(self._token_domain(
                token, without=related[0], decimal_point=request.decimal_point), request)
            for token in request.tokens
        )
        return base & (self._related_condition(related[0], words, request, excluded) | (own & full))

    def _related_condition(self, name, values, request, excluded=()):
        """Documents whose related record matches every value and no excluded one."""
        Model = self.env[self._get_target_model()]
        comodel = self.env[Model._fields[name].comodel_name].with_context(active_test=False)
        if not has_access(comodel, "read"):
            return Domain.FALSE
        key = (comodel._name, values, excluded)
        if key not in request.related:
            query = self._named(comodel, values, excluded)
            query.limit = RELATED_LOOKUP_LIMIT + 1
            ids = query.get_result_ids()
            request.related[key] = list(ids) if len(ids) <= RELATED_LOOKUP_LIMIT else None
        ids = request.related[key]
        if ids is not None:
            return Domain(name, "in", ids)
        if comodel._name == Model._name:
            # Both sides would share one table alias.
            return Domain.AND(Domain(name, "ilike", value) for value in values)

        related = self._named(comodel, values, excluded)
        field = Model._fields[name]
        if field.inherited or Model._table in (comodel._table, *related._joins):
            return Domain(name, "in", related)
        related.add_where(SQL(
            "%s = %s", SQL.identifier(comodel._table, "id"), SQL.identifier(Model._table, name)))
        # The document itself, provided its own related record matches: the database then
        # looks at one related record per document instead of listing all that match.
        return Domain("id", "in", Query(None, "document", SQL(
            "(SELECT %s AS id WHERE EXISTS (%s))",
            SQL.identifier(Model._table, "id"), related.select(SQL("1")))))

    @staticmethod
    def _named(comodel, values, excluded):
        """The records whose name matches every value and no excluded one, as one flat
        query."""
        found = None
        for operator, names in (("ilike", values), ("not ilike", excluded)):
            for value in names:
                query = comodel._search([("display_name", operator, value)])
                if found is None:
                    found = query
                elif query._joins or found._joins or not query._where_clauses:
                    found.add_where(SQL(
                        "%s IN (%s)", SQL.identifier(comodel._table, "id"), query.select()))
                else:
                    found.add_where(query.where_clause)
        return found

    def fetch(self, request, pool_size, guard=nullcontext):
        """Candidate records for ranking.

        One query answers most searches. Only when it overflows the pool, or the
        query looks like a document number, do we ask separately for identity
        matches so the best answer cannot be cut off by the pool limit.

        ``guard`` opens a time-boxed savepoint. The follow-up queries run inside
        it: if one is too slow, the records already found are kept."""
        Model = self.env[self._get_target_model()]
        base = self._base_domain(request)
        if base is None or request.is_empty:
            return SearchHits(Model, NOTHING)
        match = self._match_domain(request)
        domain = base + match
        executable = self._executable_match(base, match, request)
        # Never ordered: "ORDER BY id LIMIT 40" makes PostgreSQL walk the table from
        # the end instead of using the indexes, 0.3 s for 50 matches in 180,000.
        ids = Model._search(executable, limit=pool_size + 1).get_result_ids()
        truncated = len(ids) > pool_size
        hits = SearchHits(Model.browse(sorted(ids, reverse=True)[:pool_size]), domain, truncated)

        def follow_up(query):
            try:
                with guard():
                    return query()
            except psycopg2.errors.QueryCanceled:
                hits.incomplete = True
                return None

        def few(extra):
            # Materialized, so that LIMIT does not talk PostgreSQL out of the
            # indexes for conditions that match only a handful of records.
            query = Model._search(self._executable(base + extra, request))
            self.env.cr.execute(SQL(
                "WITH matches AS MATERIALIZED (%s) SELECT id FROM matches ORDER BY id DESC LIMIT %s",
                query.select(), pool_size))
            return Model.browse([row[0] for row in self.env.cr.fetchall()])

        every_id = ids
        if truncated:
            every_id = follow_up(
                lambda: Model._search(executable, limit=COUNT_LIMIT + 1).get_result_ids())
        if truncated and every_id is not None:
            order = "id desc"
            dated = self._get_search_fields_config().get("date")
            if not request.tokens and dated and Model._fields[dated].store:
                # A list that only filters is read from the latest document down.
                order = "%s desc nulls last, id desc" % dated
            if len(every_id) > COUNT_LIMIT:
                # So many matches that walking the table finds the newest at once.
                every_id = None
                newest = follow_up(lambda: Model.search(executable, limit=pool_size, order=order))
                hits.count = COUNT_LIMIT
            elif order == "id desc":
                newest = Model.browse(sorted(every_id, reverse=True)[:pool_size])
            else:
                newest = follow_up(
                    lambda: Model.search([("id", "in", list(every_id))], limit=pool_size, order=order))
            hits.records = newest or hits.records
        identity = prefix = NOTHING
        if request.text and truncated:
            prefix = _any_of([
                [(line.field_name, "=ilike", search_text.escape_like(request.text) + "%")]
                for line in self._search_lines()
                if line.field_type in {"char", "text"} and line.match_mode in PREFIX_MODES
            ])
        if request.text and not request.match_any:
            # A text that equals the query also starts with it.
            identity = self._identity_domain(request, overflow=truncated and prefix == NOTHING)
        wanted = _any_of([clause for clause in (identity, prefix) if clause != NOTHING])
        outside = Model
        if wanted != NOTHING:
            best = follow_up(lambda: few(wanted)) or Model
            if prefix != NOTHING and not request.match_any and len(best) >= pool_size:
                # So many texts start this way that an equal one may be cut off.
                exact = self._identity_domain(request)
                best = (follow_up(lambda: few(exact)) or Model) | best
            outside = best - hits.records
            if every_id is not None:
                outside -= Model.browse(every_id)
            elif outside:
                found = follow_up(lambda: Model.browse(
                    Model._search(executable & Domain("id", "in", outside.ids)).get_result_ids()))
                outside -= found or Model
            if outside:
                hits.domain = base + (_any_of([match, wanted]) if match else [])
            hits.records = best | hits.records
        counted = len(every_id) if every_id is not None else hits.count
        hits.count = min(max(len(hits.records), counted + len(outside)), COUNT_LIMIT)
        hits.records = filtered_access(hits.records, "read")
        return hits

    def fuzzy_words(self, tokens, limit=40):
        """Words from own text fields that look like the given tokens. Uses the
        pg_trgm index when present; otherwise samples the newest records."""
        Model = self.env[self._get_target_model()]
        names = [
            line.field_name for line in self._search_lines()
            if line.field_type == "char" and line.match_mode in CONTAINS_MODES
            and Model._fields[line.field_name].store
            # Numbers are not words: there is nothing to correct in them.
            and line.display_role != "reference" and line.field_name not in NUMBER_FIELDS
        ]
        if not names:
            return []
        company_domain = self._get_company_domain()
        if self.env.registry.has_trigram:
            # Swapped letters in a short word share few trigrams ("deks"/"desk").
            # Retrieve loosely, though a low bar is slow on large tables; the
            # caller filters by edit distance.
            threshold = "0.3" if min(map(len, tokens)) < 6 else "0.45"
            self.env.cr.execute(
                "SELECT set_config('pg_trgm.word_similarity_threshold', %s, true)", [threshold])
            query = Model._search(company_domain)
            unaccent = self.env.registry.unaccent
            scores = []
            clauses = []
            for name in names:
                # Parenthesised: "<%" and the "->>" of translated fields share
                # one precedence level.
                column = SQL("(%s)", unaccent(query.table[name]))
                for token in tokens:
                    needle = unaccent(SQL("%s", token))
                    clauses.append(SQL("%s <%% %s", needle, column))
                    scores.append(SQL("COALESCE(word_similarity(%s, %s), 0)", needle, column))
            query.add_where(SQL("(%s)", SQL(" OR ").join(clauses)))
            query.order = SQL("GREATEST(%s) DESC", SQL(", ").join(scores))
            query.limit = limit
            records = Model.browse(query.get_result_ids())
        else:
            records = Model.search(company_domain, limit=200, order="id desc")
        records = filtered_access(records, "read")
        # As written, accents included: without the unaccent extension only the
        # stored spelling finds the record again.
        return [
            word.lower() for record in records for name in names
            for word in re.findall(r"\w+", record[name] or "")
        ]

    # ------------------------------------------------------------------
    # Ranking
    # ------------------------------------------------------------------

    def score(self, record, request):
        """Return (match tier, points) for a candidate.

        Points come in bands: exact, prefix, word start, related record, mid-word.
        Field weight and coverage add up to 90 points, enough to order records
        inside a band without letting any of them pass an exact match. The record's own
        number comes before records that only quote it, however recent those are."""
        text = search_text.fold(request.text)
        if not text:
            # Filters only ("overdue invoices"): every hit answers the question,
            # an amount equal to the last cent best.
            wanted = request.syntax.exact_amount
            return 3, 330 if wanted and self._found_amount(record, (wanted[0], wanted[0] + 0.01)) else 300
        variants = {search_text.fold(variant) for variant in request.variants} - {text}
        document = request.document_number
        reference_names = {line.field_name for line in self._reference_lines()}
        best_tier, best = 4, 300
        token_scores = {token: 0.0 for token in request.tokens}

        for line in self._search_lines():
            value = record[line.field_name]
            if value is None or value is False or (isinstance(value, str) and not value):
                continue
            related = line.field_type == "many2one"
            raw = self._field_text(line, value)
            folded = search_text.fold(raw)
            if not folded:
                continue
            bonus = min(line.weight, 200) * 0.25 + 40 * min(1, len(text) / len(folded))

            if line.field_type in NUMERIC_FIELD_TYPES | {"date", "datetime"}:
                # Retrieval already required equality for these fields.
                if any(self._numeric_equal(value, token) for token in request.tokens):
                    best_tier, best = min((best_tier, best), (1, 900 + bonus), key=lambda pair: -pair[1])
                    token_scores = dict.fromkeys(token_scores, 1.0)
                continue

            outcome = None
            own_number = OWN_NUMBER_POINTS if line.field_name in reference_names else 0
            if folded == text:
                outcome = (2, 720) if related else (1, 1000 + own_number)
            elif not related and folded in variants:
                outcome = (1, 950 + own_number)
            elif (
                document and line.field_name in reference_names
                and line.match_mode in CONTAINS_MODES
                and search_text.trailing_number(raw) == document[1]
                and re.sub(r"[\W_]", "", folded).startswith(document[0])
            ):
                outcome = (1, 900)
            elif folded.startswith(text):
                outcome = (2, 640) if related else (3, 800)
            elif text in folded:
                at_word = bool(re.search(r"(?<![^\W_])" + re.escape(text), folded))
                if related:
                    outcome = (2, 560 if at_word else 460)
                else:
                    outcome = (3, 700) if at_word else (4, 500)
            if outcome and outcome[1] + bonus > best:
                best_tier, best = outcome[0], outcome[1] + bonus

            field_words = search_text.words(raw)
            for token in request.tokens:
                needle = search_text.fold(token)
                if needle in field_words or needle == folded:
                    quality = 1.0
                elif any(word.startswith(needle) for word in field_words):
                    quality = 0.8
                elif needle in folded:
                    quality = 0.5
                else:
                    digits = search_text.phone_digits(token)
                    quality = 0.9 if digits and digits in re.sub(r"\D", "", raw) else 0.0
                quality *= 0.8 if related else 0.9 + 0.1 * min(line.weight, 140) / 140
                token_scores[token] = max(token_scores[token], quality)

        for token in request.tokens:
            wanted = search_text.bare_amount(token, request.decimal_point)
            if not wanted or not self._found_amount(record, wanted):
                continue
            is_equal = bool(self._found_amount(record, (wanted[0], wanted[0] + 0.01)))
            token_scores[token] = max(token_scores[token], 1.0 if is_equal else 0.8)
            if len(request.tokens) == 1 and best < (780 if is_equal else 620):
                # Below the document of that number, above numbers that contain it.
                best_tier, best = 2, 780 if is_equal else 620

        if token_scores:
            combined = 300 + 400 * sum(token_scores.values()) / len(token_scores)
            if combined > best:
                best_tier, best = 4 if combined < 500 else 3, combined
        return best_tier, round(best)

    def document_date(self, record):
        value = self._safe_value(record, self._get_search_fields_config().get("date"))
        if not value and record._name == "account.move" and record.move_type == "entry":
            value = self._safe_value(record, "date")
        return value

    def document_day(self, record):
        """The date as 2026-12-24 in the time zone of the user, or an empty text."""
        value = self.document_date(record)
        if isinstance(value, datetime):
            value = fields.Datetime.context_timestamp(record, value)
        return str(value)[:10] if value else ""

    def _found_amount(self, record, span):
        """(field, value) of the first amount inside [lowest, below), or None."""
        for name in self._amount_fields():
            value = self._safe_value(record, name)
            if value is not False and value is not None and span[0] <= value < span[1]:
                return name, value
        return None

    def _amount_reason(self, record, spans, formatted, currency):
        """Why an amount matched, highlighted in the total or named if it is
        another amount of the document."""
        found = next(filter(None, (self._found_amount(record, span) for span in spans)), None)
        if not found:
            return None
        name, value = found
        is_total = name == self._amount_fields()[0]
        text = formatted["formatted_amount"] if is_total else currency.format(value)
        return {
            "field_label": record.fields_get([name], ["string"])[name]["string"],
            "value": text, "start": 0, "end": len(text), "matched_text": text,
            "kind": "exact", "row_slot": "amount" if is_total else None,
        }

    @staticmethod
    def _numeric_equal(value, token):
        if hasattr(value, "isoformat"):
            return value.isoformat().startswith(token)
        try:
            return abs(float(value) - float(token.replace(",", ""))) < 0.005
        except ValueError:
            return False

    def _field_text(self, line, value):
        if line.field_type == "many2one":
            try:
                return value.display_name or ""
            except AccessError:
                return ""
        if line.field_type == "selection":
            return self._selection_label(line.field_name, value)
        return str(value)

    def _selection_label(self, field_name, value):
        description = self.env[self._get_target_model()]._fields[field_name].get_description(
            self.env, ["selection"])
        return str(dict(description.get("selection") or []).get(value, value or ""))

    def _safe_value(self, record, field_name):
        """A field the user may not read is shown empty, never fatal."""
        if not field_name or field_name not in record._fields:
            return False
        try:
            return record[field_name]
        except (AccessError, MissingError):
            return False

    def _display_value(self, value):
        if not value:
            return ""
        if hasattr(value, "display_name"):
            try:
                return value.display_name or ""
            except (AccessError, MissingError):
                return ""
        return str(value)

    def _get_readable_search_fields(self):
        """Odoo filters field descriptions by the current user's field groups."""
        if self._readable_search_fields is None:
            names = [line.field_name for line in self._active_lines().filtered("use_in_search")]
            self._readable_search_fields = self.env[self._get_target_model()].fields_get(
                names, attributes=["string"],
            ) if names else {}
        return self._readable_search_fields

    def _match_span(self, field_name, value, term, variants):
        """Locate the best evidence for a match: whole query, then its number
        forms, then its longest matching word."""
        span = search_text.find_span(value, term) if term else None
        if span:
            start, end = span
            if search_text.fold(value) == search_text.fold(term):
                return "exact", start, end
            return ("prefix" if start == 0 else "contains"), start, end
        for variant in sorted(map(str, variants), key=len, reverse=True):
            span = search_text.find_span(value, variant)
            if span:
                return ("normalized", *span)
        for token in sorted(search_text.tokenize(term)[0], key=len, reverse=True):
            span = search_text.find_span(value, token)
            if not span and self._is_phone_field(field_name):
                span = search_text.find_digit_span(value, search_text.phone_digits(token))
            if span:
                return ("word", *span)
        return None

    @staticmethod
    def _snippet(value, start, end, max_length=120):
        """Keep the matched text in a short, plain-text context window."""
        if end - start > max_length:
            return None
        if len(value) <= max_length:
            return value, start, end
        left = max(0, start - 35)
        right = min(len(value), max(left + max_length, end + 35))
        left = max(0, right - max_length)
        prefix = "…" if left else ""
        suffix = "…" if right < len(value) else ""
        return prefix + value[left:right] + suffix, start - left + len(prefix), end - left + len(prefix)

    def _match_reason(self, record, parsed_query, formatted):
        term = (parsed_query or {}).get("term") or ""
        if not term or not self.configuration.field_ids:
            return None
        labels = self._get_readable_search_fields()
        variants = (parsed_query or {}).get("padded_variants") or []
        reasons = []
        config = self._get_search_fields_config()
        reference_field = (config.get("primary") or [None])[0]
        for line in self._active_lines().filtered("use_in_search"):
            field_name = line.field_name
            if field_name not in labels or field_name not in record._fields:
                continue
            try:
                value = record[field_name]
                if isinstance(value, models.BaseModel):
                    if not value.exists():
                        continue
                    check_access(value, "read")
                if value is None or value is False or (isinstance(value, str) and not value):
                    continue
                raw_value = self._display_value(value)
            except (AccessError, MissingError, AttributeError, ValueError, TypeError):
                continue
            span = self._match_span(field_name, raw_value, term, variants)
            if not span:
                continue
            kind, start, end = span
            if line.field_type in {"integer", "float", "monetary"}:
                if self._numeric_equal(value, term):
                    kind = "exact"
            clipped = self._snippet(raw_value, start, end)
            if not clipped:
                continue
            safe_value, start, end = clipped
            matched_text = safe_value[start:end]
            if field_name == reference_field and matched_text.casefold() in formatted["reference"].casefold():
                row_slot = "reference"
            elif line.display_role == "partner" and matched_text.casefold() in formatted["partner_name"].casefold():
                row_slot = "partner"
            elif line.display_role == "amount" and matched_text.casefold() in formatted["formatted_amount"].casefold():
                row_slot = "amount"
            elif line.display_role == "date" and matched_text.casefold() in formatted["date_formatted"].casefold():
                row_slot = "date"
            elif line.display_role == "state" and matched_text.casefold() in formatted["state_label"].casefold():
                row_slot = "state"
            else:
                row_slot = None
            priority = {"exact": 5, "normalized": 4, "prefix": 3, "contains": 2, "word": 1}[kind]
            reasons.append((
                priority, line.weight, int(field_name == reference_field), -line.sequence, -line.id,
                {
                    "field_label": labels[field_name].get("string") or _("Search field"),
                    "value": safe_value,
                    "start": start,
                    "end": end,
                    "matched_text": matched_text,
                    "kind": kind,
                    "row_slot": row_slot,
                },
            ))
        return max(reasons)[-1] if reasons else None

    def _format_search_result(self, record, parsed_query=None, match_tier=None, score=None):
        config = self._get_search_fields_config()
        reference = self._display_value(self._safe_value(record, config.get("primary", [None])[0]))
        title = self._display_value(self._safe_value(record, config.get("title")))
        subtitle = self._display_value(self._safe_value(record, config.get("subtitle")))
        reference = reference or record.display_name or "#%s" % record.id
        title = title or record.display_name or reference

        partner = self._safe_value(record, config.get("partner"))
        owner = self._safe_value(record, config.get("owner"))
        amount = self._safe_value(record, config.get("amount"))
        # False stands for no amount. 0.0 == False, but zero is an amount.
        has_amount = amount is not False and amount not in (None, "")
        currency = self._safe_value(record, config.get("currency")) or self.env.company.currency_id
        state_value = self._safe_value(record, config.get("state"))
        state_label = self._display_value(state_value)
        if config.get("state") and config["state"] in record._fields and state_value not in (False, None, ""):
            field_def = record._fields[config["state"]]
            try:
                selection = dict(field_def.get_description(self.env).get("selection", []))
                state_label = selection.get(state_value, state_label)
            except (AttributeError, TypeError, ValueError) as exc:
                _logger.debug(
                    "Global Search could not resolve selection label provider=%s field=%s category=%s",
                    self.configuration.key,
                    config["state"],
                    type(exc).__name__,
                )

        if config.get("state") in record._fields and record._fields[config["state"]].type == "boolean":
            # An "active" flag used as status: only the exception is worth showing.
            state_label = "" if state_value else _("Archived")
        status_tone = "muted"
        if config.get("state") == "state":
            state_label, status_tone = presentation.status(record, state_value, state_label)

        formatted_amount = ""
        if has_amount:
            try:
                formatted_amount = currency.format(float(amount))
            except (TypeError, ValueError):
                formatted_amount = str(amount)

        date_raw = self.document_day(record)
        match_label = {1: "exact", 2: "related", 3: "strong", 4: "partial"}.get(match_tier, "general")
        result = {
            "id": record.id,
            "model": record._name,
            "reference": reference,
            "display_name": title,
            "model_label": self.configuration.name,
            "entity_type": presentation.document_type(record, self.configuration.name),
            "family": self._get_family(),
            "icon": config["icon"],
            "module_icon": config["module_icon"],
            "partner_name": self._display_value(partner),
            "owner_name": self._display_value(owner),
            "state": str(state_value or ""),
            "state_label": state_label,
            "status_tone": status_tone,
            "amount": float(amount) if has_amount and isinstance(amount, (int, float)) else None,
            "formatted_amount": formatted_amount,
            # When a product was entered into Odoo is not a date about the product.
            "date_formatted": (
                presentation.company_date(self.env, date_raw) if date_raw and config.get("date") != "create_date" else ""),
            "secondary_reference": subtitle,
            "match_type": match_label,
            "score": int(score or 0),
            # Tells the browser whether this belongs under Invoices or Bills.
            "move_type": self._safe_value(record, "move_type") or "",
            "action": {
                "type": "ir.actions.act_window",
                "res_model": record._name,
                "res_id": record.id,
                "views": [[False, "form"]],
                "target": "current",
            },
        }
        reason = self._match_reason(record, parsed_query, result)
        spans = (parsed_query or {}).get("amount_spans")
        if spans and not (reason and reason["kind"] in ("exact", "normalized")):
            reason = self._amount_reason(record, spans, result, currency) or reason
        result["match_reason"] = reason
        return result

    def attachment_field_names(self):
        if not self.configuration.attachment_search:
            return []
        # Only administrators may read the list of fields of Odoo.
        return self.configuration.sudo().attachment_field_ids.mapped("name")
