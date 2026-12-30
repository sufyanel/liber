"""Collecting, ranking and grouping the records a search finds."""
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta

import psycopg2

from odoo import _, api, models
from odoo.tools import html2plaintext

from . import presentation, search_text, stock_card
from .configured_provider import COUNT_LIMIT, NOTE_MESSAGE_TYPES, shortcut_create_context

_logger = logging.getLogger(__name__)


NOTE_LIMIT = 40
# Kinds of records without a row on screen that still get a "View all".
MAX_HIDDEN_GROUPS = 10

# Small preferences between equally good matches.
STATE_BOOSTS = {
    **dict.fromkeys(('sale', 'purchase', 'posted', 'assigned', 'done', 'active'), 15),
    **dict.fromkeys(('draft', 'sent', 'waiting', 'confirmed', 'progress', 'to approve'), 5),
    **dict.fromkeys(('cancel', 'cancelled', 'archived'), -15),
}
# Working in one of these apps puts its other documents first too.
RELATED_APPS = (('sale',), ('account', 'invoice'), ('stock',), ('purchase',), ('partner',), ('product',))


class GlobalSearchManagerResults(models.AbstractModel):
    _inherit = 'global.search.manager'

    # -- Collecting --------------------------------------------------------------

    @api.model
    def _collect(self, request, providers, search):
        """Query providers in order until the deadline and keep the best hits."""
        outcome = {'candidates': [], 'totals': {}, 'skipped': [], 'deadline': search['deadline']}
        request.related = search['related']
        for provider in providers:
            label = provider.configuration.name
            provider_started = time.monotonic()
            if provider_started >= search['deadline']:
                outcome['skipped'].append(label)
                continue
            # Half of what is left: one slow area cannot starve the others.
            share = provider_started + (search['deadline'] - provider_started) / 2
            try:
                with self._bounded_query(share):
                    self._collect_configured(
                        provider, request, search, outcome, lambda share=share: self._bounded_query(share))
                if outcome['totals'].get(provider._get_target_model(), {}).get('incomplete'):
                    outcome['skipped'].append(label)
            except psycopg2.errors.QueryCanceled:
                _logger.warning("Global Search provider timed out provider=%s", provider._name)
                outcome['skipped'].append(label)
            except Exception as exc:  # noqa: BLE001 the other areas are still a good answer
                _logger.warning(
                    "Global Search provider failed provider=%s category=%s",
                    provider._name, type(exc).__name__, exc_info=True,
                )
                outcome['skipped'].append(label)
            provider_ms = round((time.monotonic() - provider_started) * 1000, 2)
            if provider_ms >= search['slow_ms']:
                _logger.warning(
                    "Global Search slow provider provider=%s duration_ms=%s", provider._name, provider_ms)
        if request.tokens and not request.match_any:
            for collect in (self._collect_attachments, self._collect_notes):
                if time.monotonic() >= search['deadline']:
                    break
                try:
                    with self._bounded_query(search['deadline']):
                        collect(providers, request, outcome)
                except psycopg2.Error as exc:
                    _logger.info("Global Search extra lookup skipped category=%s", type(exc).__name__)
        # A product and its template are the same thing to the person searching.
        variants = {
            c['record'].product_tmpl_id.id for c in outcome['candidates']
            if c['record']._name == 'product.product'
        } if any(c['record']._name == 'product.template' for c in outcome['candidates']) else set()
        if variants:
            outcome['candidates'] = [
                c for c in outcome['candidates']
                if c['record']._name != 'product.template' or c['record'].id not in variants
            ]
        return outcome

    @api.model
    def _collect_configured(self, provider, request, search, outcome, guard):
        cap = min(search['per_provider'], provider.configuration._get_effective_limit(self.env.company))
        hits = provider.fetch(request, pool_size=min(100, max(40, cap * 4)), guard=guard)
        scored = []
        for record in hits.records:
            tier, score = provider.score(record, request)
            if (record._name, record.id) in search['recent']:
                score += 30
            # Without words every hit scores the same: keep the latest documents.
            day = '' if request.tokens else str(provider.document_date(record) or '')
            scored.append((score, day, record.id, tier, record))
        if not scored:
            return
        scored.sort(key=lambda item: item[:3], reverse=True)
        outcome['totals'][provider._get_target_model()] = {
            'count': max(len(scored), hits.count), 'incomplete': hits.incomplete, 'domain': hits.domain}
        outcome['candidates'].extend(
            {'record': record, 'provider': provider, 'match_tier': tier, 'base_score': score}
            for score, _day, _id, tier, record in scored[:cap]
        )

    @api.model
    def _collect_attachments(self, providers, request, outcome):
        """Records whose attachment metadata contains every word."""
        Attachment = self.env['ir.attachment']
        settings = {}
        for provider in providers:
            names = [name for name in provider.attachment_field_names() if name in Attachment._fields]
            if names:
                settings[provider._get_target_model()] = (provider, names)
        if not settings:
            return
        names = sorted({name for _provider, fnames in settings.values() for name in fnames})
        domain = [('res_model', 'in', list(settings)), ('res_id', '>', 0)]
        for token in request.tokens:
            domain += ['|'] * (len(names) - 1) + [
                (name, 'ilike', search_text.escape_like(token)) for name in names]
        attachments = {}
        for attachment in Attachment.search(domain, limit=12, order='id desc'):
            _provider, allowed = settings[attachment.res_model]
            text = ' '.join(search_text.fold(attachment[name]) for name in allowed)
            if all(search_text.fold(token) in text for token in request.tokens):
                attachments.setdefault(attachment.res_model, {}).setdefault(attachment.res_id, attachment)
        existing = {(c['record']._name, c['record'].id): c for c in outcome['candidates']}
        for model_name, by_record in attachments.items():
            provider = settings[model_name][0]
            base = provider._base_domain(request)
            if base is None:
                continue
            # Searching the parents applies their record rules, company and filters.
            for record in self.env[model_name].search(base + [('id', 'in', list(by_record))]):
                attachment = by_record[record.id]
                candidate = existing.get((model_name, record.id))
                if candidate is None:
                    candidate = {'record': record, 'provider': provider, 'match_tier': 4, 'base_score': 450}
                    outcome['candidates'].append(candidate)
                candidate['attachment_match'] = attachment.name

    @api.model
    def _collect_notes(self, providers, request, outcome):
        """Records whose log notes, messages or emails contain every word. Only
        what people wrote: automatic messages repeat field values."""
        if 'mail.message' not in self.env or not any(len(token) > 2 for token in request.tokens):
            return
        by_model = {
            provider._get_target_model(): provider for provider in providers
            if 'message_ids' in self.env[provider._get_target_model()]._fields
        }
        if not by_model:
            return
        known = {(c['record']._name, c['record'].id) for c in outcome['candidates']}
        domain = [
            ('message_type', 'in', list(NOTE_MESSAGE_TYPES)), ('model', 'in', list(by_model)), ('res_id', '>', 0),
        ] + [('body', 'ilike', search_text.escape_like(token)) for token in request.tokens]
        notes = {}
        # Odoo leaves out messages of documents the user cannot open.
        for message in self.env['mail.message'].search(domain, limit=NOTE_LIMIT, order='id desc'):
            key = (message.model, message.res_id)
            if key in known or message.res_id in notes.get(message.model, {}):
                continue
            text = ' '.join(html2plaintext(message.body or '', include_references=False).split())
            spans = [search_text.find_span(text, token) for token in request.tokens]
            if all(spans):  # else a word was part of the markup
                notes.setdefault(message.model, {})[message.res_id] = (message, text, spans)
        for model_name, by_record in notes.items():
            provider = by_model[model_name]
            base = provider._base_domain(request)
            if base is None:
                continue
            # Searching the parents applies their record rules, company and filters.
            for record in self.env[model_name].search(base + [('id', 'in', list(by_record))]):
                message, text, spans = by_record[record.id]
                clipped = provider._snippet(text, *max(spans, key=lambda span: span[1] - span[0]))
                if not clipped:
                    continue
                value, start, end = clipped
                is_note = message.is_internal or not message.subtype_id or message.subtype_id.internal
                outcome['candidates'].append({
                    'record': record, 'provider': provider, 'match_tier': 4, 'base_score': 420,
                    'note_match': {
                        'field_label': _('Log note') if is_note else _('Message'),
                        'value': value, 'start': start, 'end': end, 'matched_text': value[start:end],
                        'kind': 'contains', 'row_slot': None,
                    },
                })

    # -- Ranking -----------------------------------------------------------------

    @api.model
    def _ranking_boost(self, item, config, current_model):
        """Points for the state, for a recent change and for the app the user is in."""
        record = item['record']
        boost = 10 if item.get('attachment_match') else 0
        state_field = config.get('state')
        if state_field and state_field in record._fields:
            boost += STATE_BOOSTS.get(record[state_field], 0)
        if 'write_date' in record._fields and record.write_date:
            age = datetime.now() - record.write_date
            boost += 10 if age <= timedelta(days=30) else 5 if age <= timedelta(days=90) else 0
        if current_model == record._name:
            boost += 35
        elif current_model and any(
                any(word in current_model for word in app) and app[0] in record._name for app in RELATED_APPS):
            boost += 20
        return boost

    @api.model
    def _rank_candidates(self, candidates, parsed_query, current_model=None):
        """The candidates, best first, with their final score. The score of the match
        decides; the rest only orders similar matches."""
        current_model = current_model.lower() if isinstance(current_model, str) else None
        # Best first, then newest. Ids of different models say nothing about each
        # other, so a list that only filters ("today", "over 5k") goes by date.
        by_date = not parsed_query.get('term')
        ranked = []
        for item in candidates:
            provider = item['provider']
            boost = self._ranking_boost(item, provider._get_search_fields_config(), current_model)
            # Capped below the gap between an exact document number and everything else.
            item = dict(item, score=item['base_score'] + min(60, boost))
            day = provider.document_day(item['record']) if by_date else ''
            ranked.append((item['score'], day, item['record'].id, item))
        ranked.sort(key=lambda row: row[:3], reverse=True)
        return [item for _score, _day, _id, item in ranked]

    @api.model
    def _as_result(self, item, parsed_query):
        """One ranked candidate for the browser. Costly, so only for what is shown."""
        result = item['provider']._format_search_result(
            item['record'], parsed_query=parsed_query, match_tier=item['match_tier'], score=item['score'])
        if item.get('attachment_match'):
            result['attachment_match'] = item['attachment_match']
        if item.get('note_match'):
            result['match_reason'] = item['note_match']
        return result

    @api.model
    def _is_single_exact_document(self, results, parsed_query):
        """True when the query names one document, e.g. "inv 8" or "S00026"."""
        if not results or parsed_query.get('is_intent') or parsed_query.get('mode') == 'customer':
            return False
        top = results[0]
        if top.get('model') == 'res.partner' or top.get('match_type') != 'exact':
            return False

        def number(text):
            return re.sub(r'[\W_]', '', str(text or '')).lower()

        typed = number(parsed_query.get('term'))
        others = [other for other in results[1:] if other.get('match_type') == 'exact']
        if top.get('model') == 'product.product':
            # Odoo keeps a product twice, as such and as its variant.
            template = self.env['product.product'].browse(top['id']).product_tmpl_id.id
            others = [other for other in others if (other.get('model'), other.get('id')) != (
                'product.template', template)]
        if typed and number(top.get('reference')) == typed:
            # Its invoice and delivery quote the order's number; they do not bear it.
            others = [other for other in others if number(other.get('reference')) == typed]
        if others:
            return False
        # Only a document number is precise enough to open a preview, except
        # after an explicit shortcut.
        # Goods are also looked up by names and codes without a digit.
        return bool(parsed_query.get('is_shorthand') or top.get('model') in stock_card.CARD_MODELS
                    or re.search(r'\d', parsed_query.get('term') or ''))

    # -- Response sections -------------------------------------------------------

    @api.model
    def _create_context(self, model_name, prefix):
        context = {'clear_breadcrumbs': True, **shortcut_create_context(model_name, prefix)}
        if model_name == 'res.partner':
            context['default_is_company'] = False
        return context

    @api.model
    def _quick_create_response(self, query, parsed_query, started):
        target_model = parsed_query['target_model']
        model_label = parsed_query.get('model_label') or _('Record')
        configuration = self.env['global.search.provider.config'].search(
            [('model_name', '=', target_model)], limit=1)
        context = self._create_context(target_model, parsed_query.get('prefix'))
        model_label = presentation.new_document_name(self.env, target_model, context, model_label)
        create_label = _('New %s', model_label)
        prefixes = configuration._get_prefixes()
        if configuration.quick_create_label and context == self._create_context(
                target_model, prefixes[0] if prefixes else None):
            # "bill" and "inv" share their settings; the label is for the first one.
            create_label = configuration.quick_create_label
        title = _('Create New %s', model_label)
        action = {
            'type': 'ir.actions.act_window',
            'name': create_label,
            'res_model': target_model,
            'views': [[False, 'form']],
            'target': 'current',
            'context': context,
        }
        result = {
            'model': target_model,
            'id': 0,
            'reference': title,
            'display_name': title,
            'model_label': model_label,
            'create_label': create_label,
            'module_icon': presentation.app_icon(self.env, target_model, configuration.module_icon or ''),
            'family': 'quick_create',
            'partner_name': '',
            'icon': 'fa-plus-circle',
            'state': 'new',
            'state_label': _('Create'),
            'match_type': 'quick_create',
            'score': 1000,
            'action': action,
            'is_create_shortcut': True,
        }
        return self._empty_response(
            query,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
            parsed_shorthand={
                'is_shorthand': True,
                'is_create_shortcut': True,
                'prefix': parsed_query.get('prefix'),
                'model': target_model,
                'model_label': model_label,
                'term': '+',
            },
            results=[result],
            total_count=1,
        )

    @api.model
    def _build_grouped_results(self, ranked, limit, totals):
        """{model: what "View all" says and opens} for every kind of record of which more
        was found than is on screen. The list uses the search domain itself, so it
        really has all matches."""
        shown = Counter(item['record']._name for item in ranked[:limit])
        by_model = {}
        for item in ranked:
            by_model.setdefault(item['record']._name, []).append(item)
        groups = {}
        for position, (model_name, items) in enumerate(by_model.items()):
            total = totals.get(model_name) or {}
            count = max(len(items), total.get('count', 0))
            if count <= shown[model_name] or not shown[model_name] and position >= MAX_HIDDEN_GROUPS:
                continue
            provider = items[0]['provider']
            groups[model_name] = {
                'family': provider._get_family(),
                'model': model_name,
                'label': provider.configuration.name,
                'count': shown[model_name],
                'total_count': count,
                'has_more': count >= COUNT_LIMIT,
                'action': {
                    'type': 'ir.actions.act_window',
                    'name': provider.configuration.name,
                    'res_model': model_name,
                    'views': [[False, 'list'], [False, 'form']],
                    'domain': total['domain'] if count > len(items) else [
                        ('id', 'in', [item['record'].id for item in items])],
                    'target': 'current',
                },
            }
        return groups
