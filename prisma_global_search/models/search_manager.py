"""The search behind the command palette: reads the query, asks every search
provider, ranks what they find and builds the answer for the browser.

The model is split over several files that all extend ``global.search.manager``:

- ``search_manager``: access rights, providers, the search itself, start screen
- ``search_manager_contact``: the card of a contact
- ``search_manager_preview``: the preview and the flow of one document
- ``search_manager_query``: what the user typed, and more forgiving readings of it
- ``search_manager_results``: collecting, ranking and grouping the records"""
import logging
import time
from contextlib import contextmanager

import psycopg2

from odoo import _, api, models

from . import presentation, search_text
from .compat import filtered_access, has_access, has_field_access
from .configured_provider import ConfiguredSearchProvider

_logger = logging.getLogger(__name__)

PARAM_PREFIX = 'prisma_global_search.'
# System parameters: (default, lowest, highest).
SETTINGS = {
    'min_query_length': (2, 1, 20),
    'max_results': (25, 1, 100),
    'max_results_per_provider': (10, 1, 50),
    'timeout_ms': (700, 100, 10000),
    'slow_query_ms': (500, 100, 10000),
    'zero_query_ttl': (30, 0, 3600),
}


class GlobalSearchManager(models.AbstractModel):
    _name = 'global.search.manager'
    _description = 'Global Search Manager'

    @api.model
    def _settings(self):
        """The limits of the search. They apply to everyone, but only administrators
        may read system parameters."""
        params = self.env['ir.config_parameter'].sudo()
        settings = {}
        for name, (default, lowest, highest) in SETTINGS.items():
            try:
                value = int(params.get_str(PARAM_PREFIX + name, default))
            except (TypeError, ValueError):
                value = default
            settings[name] = max(lowest, min(value, highest))
        return settings

    # -- Access rights -----------------------------------------------------------

    @api.model
    def _is_readable(self, record, field_name):
        """Apps limit single fields to some groups, such as the recruiter of a job position."""
        field = record._fields.get(field_name)
        return bool(field) and has_field_access(record, field)

    @api.model
    def _model_has_access(self, model_name, operation="read"):
        """Whether the user may do this with records of a model, if it is installed."""
        return bool(model_name) and model_name in self.env and has_access(self.env[model_name], operation)

    @api.model
    def _only_readable(self, records):
        """The records that still exist and that the user may open."""
        return filtered_access(records.exists(), 'read')

    @api.model
    def _format_currency(self, currency, amount):
        return (currency or self.env.company.currency_id).format(amount or 0.0)

    # -- Providers ---------------------------------------------------------------

    @api.model
    def _get_registered_providers(self):
        """The search providers this user can use, in their order. What an
        administrator switched off stays off, also when that is everything."""
        configurations = self.env['global.search.provider.config'].search([], order='sequence, id')
        # One query for the fields of all providers instead of one for each.
        configurations.field_ids.mapped('sequence')
        providers = [ConfiguredSearchProvider(self.env, configuration) for configuration in configurations]
        return [
            provider for provider in providers
            if provider._search_provider_enabled() and self._model_has_access(provider._get_target_model())
        ]

    @contextmanager
    def _bounded_query(self, deadline):
        """Isolate a block of queries: a failure or a PostgreSQL timeout rolls
        back only this block, so one slow provider cannot stall or poison the
        rest of the search."""
        cr = self.env.cr
        budget = max(50, int((deadline - time.monotonic()) * 1000))
        # A search opens about a hundred of these, so each end is one round trip.
        # On large tables PostgreSQL also spends 0.4 s compiling (JIT) a query that
        # then runs in 0.05 s; off until the end of this transaction.
        cr.execute(
            "SAVEPOINT enterprise_search; "
            "WITH old AS MATERIALIZED (SELECT current_setting('statement_timeout') AS value) "
            "SELECT value, set_config('statement_timeout', %s, true), set_config('jit', 'off', true) "
            "FROM old", [str(budget)])
        previous = cr.fetchone()[0]
        try:
            yield
            cr.execute(
                "SELECT set_config('statement_timeout', %s, true); RELEASE SAVEPOINT enterprise_search", [previous])
        except BaseException:
            # Of nested blocks PostgreSQL takes the innermost.
            cr.execute("ROLLBACK TO SAVEPOINT enterprise_search; RELEASE SAVEPOINT enterprise_search")
            raise

    @api.model
    def _keep_deadline(self, deadline):
        """Between the queries of a bounded block: PostgreSQL's timeout is for one
        statement, so each next one gets only the time that is left."""
        if deadline is None:
            return
        left = int((deadline - time.monotonic()) * 1000)
        if left <= 0:
            raise TimeoutError
        self.env.cr.execute("SELECT set_config('statement_timeout', %s, true)", [str(left)])

    # -- Search ------------------------------------------------------------------

    @api.model
    def _empty_response(self, query, **extra):
        response = {
            'success': True,
            'query': query,
            'duration_ms': 0.0,
            'parsed_shorthand': {
                'is_shorthand': False, 'prefix': None, 'model': None, 'model_label': '', 'term': '',
            },
            'partner_focus': {'has_match': False, 'is_unique': False, 'partner': None, 'disambiguation': []},
            'chain': None,
            'document_detail': None,
            'results': [],
            'grouped_results': {},
            'total_count': 0,
            'notices': [],
            'incomplete': False,
        }
        response.update(extra)
        return response

    @api.model
    def execute_search(self, query, limit=15, include_chain=False, current_model=None, recent=None,
                       date_from=None, date_to=None):
        """
        Execute the cross-module search across all active providers.

        :param query: str (search query text)
        :param limit: int (maximum ranked results to return)
        :param include_chain: bool (whether to fetch document chain for top result)
        :param current_model: str (active model for contextual ranking priority)
        :param recent: list of (model, id) the user opened lately; ranking hint only
        :param date_from, date_to: period chosen in the window, both inclusive; a
            period typed in the query replaces it
        :return: dict conforming to JSON-RPC contract
        """
        started = time.monotonic()
        config = self._settings()
        raw_query = search_text.clean_input(query)
        quick_create = self._pressed_create(raw_query)
        if len(raw_query) < config['min_query_length']:
            return self._empty_response(query, quick_create=quick_create)

        limit = min(max(1, int(limit or 15)), config['max_results'])
        providers = self._get_registered_providers()
        parsed_query = self._parse_query(raw_query, providers)

        if parsed_query['mode'] == 'create':
            return self._quick_create_response(query, parsed_query, started)
        if not parsed_query.get('term'):
            return self._empty_response(query, quick_create=quick_create)

        company_ids = self.env.context.get('allowed_company_ids') or [self.env.company.id]
        budget = config['timeout_ms'] / 1000
        search = {
            'company_ids': company_ids,
            'limit': limit,
            'per_provider': min(config['max_results_per_provider'], limit),
            'slow_ms': config['slow_query_ms'],
            'deadline': started + budget,
            'current_model': current_model,
            'recent': {(model, res_id) for model, res_id in recent or []},
            'related': {},
            'locale': self._user_locale(),
            'period': (date_from, date_to) if date_from or date_to else None,
        }

        outcome, parsed_query, notices = self._search_with_fallbacks(
            raw_query, parsed_query, providers, search, budget)
        ranked = self._rank_candidates(outcome['candidates'], parsed_query, current_model=current_model)
        final_results = [self._as_result(item, parsed_query) for item in ranked[:limit]]
        if outcome['skipped']:
            notices.append({
                'type': 'incomplete',
                'text': _("Some areas were not fully searched in time: %s",
                          ', '.join(outcome['skipped'][:4])),
            })

        partner_focus = self._partner_focus_in_time(
            parsed_query, company_ids, outcome, outcome.get('deadline', search['deadline']), notices,
            period=search['period'])

        intent = parsed_query.get('intent_data') if parsed_query.get('is_intent') else None
        target_model = parsed_query.get('target_model')
        model_label = parsed_query.get('model_label') or ''
        if target_model:
            target_provider = next((p for p in providers if p._get_target_model() == target_model), None)
            if target_provider is not None and not intent:
                model_label = target_provider._get_search_fields_config().get('model_label', '')
        shorthand_meta = {
            'is_shorthand': parsed_query.get('is_shorthand', False),
            'mode': parsed_query.get('mode', 'universal'),
            'canonical_shortcode': parsed_query.get('canonical_shortcode'),
            'prefix': parsed_query.get('prefix'),
            'model': target_model,
            'target_model': target_model,
            'model_label': model_label,
            'term': parsed_query.get('term', ''),
        }
        if intent:
            shorthand_meta.update({
                'is_intent': True, 'intent': intent.get('intent'), 'title': intent.get('title'),
            })

        document_detail, chain_data = None, None
        if self._is_single_exact_document(final_results, parsed_query):
            document_detail, chain_data = self._inspect_document(
                final_results[0], with_chain=include_chain)

        response = self._empty_response(
            query,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
            parsed_shorthand=shorthand_meta,
            partner_focus=partner_focus,
            chain=chain_data,
            document_detail=document_detail,
            results=final_results,
            grouped_results=self._build_grouped_results(ranked, limit, outcome['totals']),
            total_count=max(len(ranked), sum(total['count'] for total in outcome['totals'].values())),
            notices=notices,
            incomplete=bool(outcome['skipped']),
        )
        response['quick_create'] = quick_create
        response['date_format'] = presentation.company_date_format(self.env)
        if intent:
            response['detected_intent'] = {
                key: value for key, value in intent.items() if key not in ('domain', 'residual')
            }
        return response

    @api.model
    def _inspect_document(self, top, with_chain=True):
        """(preview, flow) of the one document a search names."""
        try:
            # The document is in the results anyway, so a preview that fails, for
            # example in a customized app, must not take them away.
            with self.env.cr.savepoint():
                detail = self.get_document_details(top['model'], top['id'])
                chain = self.get_document_chain(top['model'], top['id']) if detail and with_chain else None
        except Exception:  # noqa: BLE001 see above
            _logger.warning("Global Search preview failed model=%s", top['model'], exc_info=True)
            return None, None
        return detail, chain if chain and chain['nodes'] else None

    # -- Start screen ------------------------------------------------------------

    @api.model
    def get_zero_query_suggestions(self, recent=None):
        """
        What the start screen shows: previous searches, records opened lately,
        what needs attention, and the key figures for those who may see them.
        """
        config = self._settings()
        period = self.env['global.search.period']._current()
        return {
            'searches': self.env['global.search.history'].latest(),
            'needs_attention': self.env['global.search.rule.service']._attention_alerts(period=period),
            'scope': self.env['global.search.work.scope']._current(),
            'financials': self.env['global.search.financials']._summary(period),
            'recent_records': self._recent_records(recent, limit=6, period=period),
            'min_query_length': config['min_query_length'],
            'ttl': config['zero_query_ttl'],
        }

    @api.model
    def _recent_records(self, hints=None, limit=6, period=None):
        """Records this user opened, then records they edited.

        The browser supplies identifiers only. Everything shown is read here
        under the user's current access rights, so a hint can never reveal a
        record its owner has since lost access to."""
        providers = {p._get_target_model(): p for p in self._get_registered_providers()}
        ordered = [
            (model, res_id) for model, res_id in dict.fromkeys(map(tuple, hints or []))
            if model in providers
        ][:20]
        readable = {}
        for model in {model for model, _id in ordered}:
            ids = [res_id for name, res_id in ordered if name == model]
            records = self._only_readable(self.env[model].browse(ids))
            records = records.filtered_domain(providers[model].period_domain(period))
            readable.update({(model, record.id): record for record in records})
        found = [readable[key] for key in ordered if key in readable][:limit]

        # First use on a device: fall back to records the user edited. write_uid
        # is not indexed, so this is strictly time-boxed.
        deadline = time.monotonic() + 0.4
        if len(found) < limit:
            edited = []
            for model in list(providers)[:8]:
                if time.monotonic() >= deadline:
                    break
                try:
                    with self._bounded_query(deadline):
                        edited += self.env[model].search(
                            [('write_uid', '=', self.env.uid)] + providers[model].period_domain(period),
                            order='write_date desc, id desc', limit=2)
                except psycopg2.Error as exc:
                    _logger.debug("Global Search recents skipped model=%s category=%s",
                                  model, type(exc).__name__)
            edited.sort(key=lambda record: record.write_date, reverse=True)
            found += [record for record in edited if record not in found][:limit - len(found)]
        return [
            providers[record._name]._format_search_result(record, match_tier=1, score=100)
            for record in found
        ]
