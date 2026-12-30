"""What the user typed, and more forgiving readings of it when nothing matches."""
import logging
import re
import time
from collections import Counter
from dataclasses import replace

import psycopg2

from odoo import _, api, fields, models
from odoo.tools import format_date
from odoo.tools.misc import babel_locale_parse, formatLang

from . import presentation, search_text
from .compat import language
from .configured_provider import SearchRequest, shortcut_scope
from .query_interpreter import GlobalQueryInterpreter

_logger = logging.getLogger(__name__)


class GlobalSearchManagerQuery(models.AbstractModel):
    _inherit = 'global.search.manager'

    # -- Creating a record -------------------------------------------------------

    @api.model
    def _create_key(self):
        """What this user types after a shortcut to create a record."""
        return self._create_setting()[1]

    @api.model
    def _create_setting(self):
        """(key to press or None, text to type)."""
        return self.env.user._global_search_create()

    @api.model
    def _pressed_create(self, text):
        """What the create key opens after "so", for users who press a key."""
        press, key = self._create_setting()
        if not press or not re.fullmatch(r'[A-Za-z0-9_\-]+', text):
            return None
        parsed_query = self._parse_query(text + key)
        if parsed_query['mode'] != 'create':
            return None
        return self._quick_create_response(text, parsed_query, time.monotonic())['results'][0]

    @api.model
    def _create_target(self, prefix, providers):
        """(model, label) that a shortcut creates, or None. Administrators switch
        this off per provider."""
        configurations = [provider.configuration for provider in providers]
        chosen = next((item for item in configurations if prefix in item._get_prefixes()), None)
        if chosen is None:
            # A shortcut that is not in the settings, such as FAC for an invoice.
            known = GlobalQueryInterpreter.CANONICAL_SHORTCODES.get(prefix.upper())
            chosen = known and next((item for item in configurations if item.model_name == known[0]), None)
        if not chosen or not chosen.allow_quick_create or not self._model_has_access(chosen.model_name, 'create'):
            return None
        return chosen.model_name, chosen.name

    # -- Reading -----------------------------------------------------------------

    @api.model
    def _parse_query(self, query, providers=None):
        """What the user typed: the kind of query, the model it is limited to and
        the words that are left to find."""
        if providers is None:
            providers = self._get_registered_providers()
        raw = (query or '').strip()
        parsed = GlobalQueryInterpreter._parse(raw)
        if not raw:
            return parsed

        # "so+", "inv +": create a record.
        create_prefix = search_text.create_prefix(raw, self._create_key())
        target = create_prefix and self._create_target(create_prefix.lower(), providers)
        if target:
            return dict(
                parsed, mode='create', is_shorthand=True, is_create_shortcut=True, is_intent=False, intent_data=None,
                prefix=create_prefix.upper(), canonical_shortcode=create_prefix.upper(),
                target_model=target[0], model_label=target[1], term='+')

        intent = self.env['global.search.rule.service']._match_intent(raw)
        if intent:
            parsed.update({
                'mode': 'intent',
                'is_intent': True,
                'is_shorthand': True,
                'intent_data': intent,
                'target_model': intent['target_model'],
                'term': raw,
            })
        intent = parsed['intent_data']
        if parsed['is_intent']:
            titles = self.env['global.query.interpreter']._titles()
            intent['title'] = titles.get(intent['title'], intent['title'])
            intent['model_label'] = titles.get(intent['model_label'], intent['model_label'])

        # The shortcuts of the providers. They may contain digits, underscores or
        # dashes, so a separator is needed: ordinary references are not split.
        # "purchase orders to approve" is a question, not the "purchase" shortcut.
        # A loosely recognised document name still yields to an explicit shortcut.
        match = re.match(r'^([A-Za-z0-9_-]+)(?:\s*[:#]\s*|\s+)(.+)$', raw)
        if match and (not intent or (intent['intent'] == 'entity_for_partner' and not intent.get('linked'))):
            prefix, term = match.group(1), match.group(2).strip()
            provider = next((item for item in providers if prefix.lower() in item._get_shorthand_prefixes()), None)
            if provider is not None:
                model = provider._get_target_model()
                parsed.update({
                    'mode': 'customer' if model == 'res.partner' else 'typed',
                    'is_shorthand': True,
                    'is_intent': False,
                    'intent_data': None,
                    'canonical_shortcode': prefix.upper(),
                    'prefix': prefix.upper(),
                    'target_model': model,
                    'term': term,
                    'padded_variants': GlobalQueryInterpreter.expand_number(term),
                })

        # A target the user cannot search (app missing, disabled, or restricted)
        # must not swallow the query.
        if parsed['target_model'] and not any(
                provider._get_target_model() == parsed['target_model'] for provider in providers):
            parsed = self._as_universal(parsed, parsed['clean_query'] or raw)
        return parsed

    @api.model
    def _as_universal(self, parsed_query, text):
        """The same query without its shortcut, intent, or target model."""
        return dict(
            parsed_query, mode='universal', is_shorthand=False, is_intent=False, intent_data=None,
            is_create_shortcut=False, prefix=None, canonical_shortcode=None, target_model=None,
            model_label=None, term=text, padded_variants=self._reference_variants(text),
        )

    @api.model
    def _reference_variants(self, text):
        # "inv8", "INV 2026 8", "26". Not "falcon 827ccb", which would only add
        # comparisons that cannot match.
        if re.fullmatch(r'[A-Za-z]{0,6}[\s\-#/_:]*\d[\d\s\-/]*', text):
            return GlobalQueryInterpreter.normalize_reference(text)
        return [text] if text else []

    @api.model
    def _user_locale(self):
        """How people here write dates and amounts: the day order comes from the
        company's language, month names and separators from the user's."""
        lang = language(self.env, self.env.lang or 'en_US')
        date_format = presentation.company_date_format(self.env)
        months = ()
        if lang.code and not lang.code.startswith('en'):
            names = babel_locale_parse(lang.code).months
            months = tuple(sorted({
                (search_text.fold(name).strip('.'), number)
                for context in names.values() for width in ('wide', 'abbreviated')
                for number, name in context.get(width, {}).items()
                if not name.strip('.').isdigit()
            }))
        currencies = {
            mark for currency in self.env['res.currency'].search([])
            for mark in (currency.name, currency.symbol)
            # "R 100" is more often a code than an amount in rand.
            if mark and (len(mark) > 2 or not mark.isalpha())
        }
        return search_text.Locale(
            day_first=0 <= date_format.find('d') < date_format.find('m'),
            decimal_point=lang.decimal_point or '.',
            months=months, currencies=tuple(sorted(currencies)),
        )

    @api.model
    def _describe_filters(self, syntax):
        """How amounts and dates in the query were read, so that 3/4 is never
        taken for March 4 when April 3 was meant without anyone noticing."""
        def number(value):
            return formatLang(self.env, value, digits=0 if float(value).is_integer() else 2)

        def day(value):
            # The month in letters: 03/04 would only repeat the question.
            return format_date(self.env, value, date_format='d MMM yyyy')

        parts = []
        if syntax.exact_amount:
            parts.append(_("Amount %s", number(round(syntax.exact_amount[0] + 0.005, 2))))
        bounds = {operator[0]: number(value) for operator, value in syntax.amounts}
        if len(bounds) == 2:
            parts.append(_("Amount from %(low)s to %(high)s", low=bounds['>'], high=bounds['<']))
        elif '>' in bounds:
            parts.append(_("Amount over %s", bounds['>']))
        elif bounds:
            parts.append(_("Amount under %s", bounds['<']))
        start, end = syntax.date_from, syntax.date_to
        if start and start == end:
            parts.append(_("Dated %s", day(start)))
        elif start and end:
            parts.append(_("Dated %(start)s to %(end)s", start=day(start), end=day(end)))
        elif start:
            parts.append(_("Dated %s or later", day(start)))
        elif end:
            parts.append(_("Dated %s or earlier", day(end)))
        return ' · '.join(parts)

    @api.model
    def _build_request(self, syntax, company_ids, scope=None, match_any=False, typed=None,
                       targeted=False, decimal_point='.', period=None):
        variants = self._reference_variants(syntax.text)
        if typed and typed not in variants:
            variants = variants + [typed]
        return SearchRequest(
            syntax=syntax, variants=variants,
            company_ids=list(company_ids), scope=list(scope or []), match_any=match_any,
            targeted=targeted, decimal_point=decimal_point, period=period,
        )

    # -- Fallbacks ---------------------------------------------------------------

    @api.model
    def _search_with_fallbacks(self, raw_query, parsed_query, providers, search, budget):
        """Run the query as asked, then progressively more forgiving readings.

        Returns (outcome, the parsed query that produced it, notices). Every
        relaxation is reported, so a result is never passed off as an exact
        answer to a question it does not answer."""
        today = fields.Date.context_today(self)
        company_ids = search['company_ids']
        intent = parsed_query.get('intent_data') if parsed_query.get('is_intent') else None
        target_model = parsed_query.get('target_model')
        targets = providers
        if target_model:
            targets = [p for p in providers if p._get_target_model() == target_model]

        locale = search['locale']

        def syntax_for(text, **options):
            return search_text.parse_syntax(text, today, **{'locale': locale, **options})

        def request_for(syntax, scope=None, **options):
            return self._build_request(
                syntax, company_ids, scope, targeted=bool(target_model),
                decimal_point=locale.decimal_point, period=search['period'], **options)

        def with_text(parsed, syntax):
            variants = self._reference_variants(syntax.text)
            spans = [syntax.exact_amount] + [
                search_text.bare_amount(token, locale.decimal_point) for token in syntax.tokens]
            return dict(parsed, term=syntax.text, padded_variants=variants,
                        amount_spans=[span for span in spans if span])

        if intent:
            syntax = syntax_for(intent.get('residual') or '')
            scope = intent.get('domain') or []
        elif parsed_query.get('mode') == 'status':
            syntax = search_text.QuerySyntax(status=parsed_query['term'])
            scope = []
        elif target_model:
            syntax = syntax_for(parsed_query['term'])
            scope = shortcut_scope(target_model, parsed_query.get('prefix'))
        else:
            syntax = syntax_for(parsed_query['term'])
            scope = []

        # Operational questions ("overdue invoices", "vendor bills this month") must
        # never be widened: an empty answer is the correct answer. With a name in it
        # ("invoices for acme") the words may mean something else.
        strict = bool(intent and (intent.get('intent') != 'entity_for_partner' or not syntax.tokens))

        parsed = with_text(parsed_query, syntax)
        reading = self._describe_filters(syntax)
        read_as = [{'type': 'filter', 'text': reading}] if reading else []
        # "INV/2026/00008" reads as a shortcut plus a number, but it is also the
        # complete reference, so the text as typed stays an exact candidate.
        typed = raw_query if target_model and not intent and re.search(r'\d', raw_query) else None
        outcome = self._collect(
            request_for(syntax, scope, typed=typed), targets, search)
        if outcome['candidates']:
            return outcome, parsed, read_as

        # Dates come in every shape. Before giving up on the words, read them as a
        # date in the less certain forms too, then with day and month swapped.
        words = intent.get('residual') if intent else parsed_query['term']
        tried = [syntax]
        for order in (locale, replace(locale, day_first=not locale.day_first)):
            if parsed_query.get('mode') == 'status' or not words:
                break
            dated = syntax_for(words, locale=order, loose=True)
            if dated in tried or not (dated.date_from or dated.date_to):
                continue
            tried.append(dated)
            result = self._collect(request_for(dated, scope), targets, search)
            if result['candidates']:
                return result, with_text(parsed_query, dated), [
                    {'type': 'filter', 'text': self._describe_filters(dated)}]

        def widened_notice(text):
            return {'type': 'widened', 'text': text}

        universal = self._as_universal(parsed_query, raw_query)
        literal = syntax_for(raw_query, filters=False)
        if not strict:
            if scope:
                relaxed = self._collect(request_for(syntax), targets, search)
                if relaxed['candidates']:
                    prefix = (parsed_query.get('prefix') or '').lower()
                    return relaxed, parsed, read_as + [widened_notice(
                        _("Nothing matches the \"%s\" shortcut. Showing related documents.", prefix)
                        if prefix else _("Nothing matches exactly. Showing related documents."))]
            if target_model or literal != syntax:
                widened = self._collect(request_for(literal), providers, search)
                if widened['candidates']:
                    notices = []
                    if target_model:
                        label = targets[0]._get_search_fields_config().get('model_label', '') if targets else ''
                        notices.append(widened_notice(
                            _("Nothing found in %s. Showing matches from all areas.", label or target_model)))
                    return widened, with_text(universal, literal), notices

        # Nothing matches as typed: these passes get a time budget of their own.
        search = dict(search, deadline=time.monotonic() + budget)
        # Words the company said mean the same: "client" also finds customers.
        for tokens in self.env['global.search.synonym']._alternatives(syntax.tokens):
            if time.monotonic() >= search['deadline']:
                break
            other = replace(syntax, tokens=tokens, text=' '.join(tokens))
            result = self._collect(request_for(other, scope), targets, search)
            if result['candidates']:
                return result, with_text(parsed_query, other), read_as + [{
                    'type': 'corrected',
                    'text': _("Showing results for \"%(other)s\", which means the same as \"%(typed)s\"",
                              other=other.text, typed=syntax.text),
                    'query': other.text,
                }]
        corrected = self._correct_spelling(syntax.tokens, targets or providers, search)
        if corrected:
            fixed = replace(syntax, tokens=corrected, text=' '.join(corrected))
            # Looking up the spelling must not use up the time of the answer.
            search['deadline'] = max(search['deadline'], time.monotonic() + budget / 2)
            result = self._collect(request_for(fixed, scope), targets, search)
            if result['candidates']:
                return result, with_text(parsed_query, fixed), read_as + [{
                    'type': 'corrected',
                    'text': _("Showing results for \"%s\"", fixed.text),
                    'query': fixed.text,
                }]
        if not strict and len(literal.tokens) > 1:
            useful = [token for token in (corrected or literal.tokens) if len(token) > 2]
            partial = replace(literal, tokens=useful, text=' '.join(useful))
            if useful:
                result = self._collect(
                    request_for(partial, match_any=True), providers, search)
                if result['candidates']:
                    return result, with_text(universal, partial), [{
                        'type': 'partial',
                        'text': _("No record matches every word. Showing the closest matches."),
                    }]
        return outcome, parsed, []

    @api.model
    def _correct_spelling(self, tokens, providers, search):
        """Replace misspelled words with the closest word that exists in data the
        user can read. Returns the corrected tokens, or None if unchanged."""
        folded = {token: search_text.fold(token) for token in tokens}
        # A word that contacts contain is spelled right.
        known = {
            words[0] for (_model, words, _excluded), ids in search['related'].items()
            if words != "text" and len(words) == 1 and ids != []
        }
        unknown = [
            token for token in tokens
            if search_text.allowed_edits(folded[token]) and search_text.escape_like(token) not in known
        ]
        if not unknown:
            return None
        best = {}
        for provider in providers:
            if time.monotonic() >= search['deadline']:
                continue
            try:
                with self._bounded_query(search['deadline']):
                    candidates = Counter(provider.fuzzy_words([folded[token] for token in unknown]))
            except psycopg2.Error as exc:
                _logger.info("Global Search spelling lookup skipped provider=%s category=%s",
                             provider._name, type(exc).__name__)
                continue
            for token in unknown:
                allowed = search_text.allowed_edits(folded[token])
                for word, frequency in candidates.items():
                    distance = search_text.edit_distance(folded[token], search_text.fold(word), allowed)
                    if distance <= allowed:
                        # Fewest edits, then same first letter, then most common.
                        rank = (distance, word[0] != token[0].lower(), -frequency, word)
                        if token not in best or rank < best[token]:
                            best[token] = rank
        corrected = []
        for token in tokens:
            distance, *_rest, word = best.get(token, (0, token))
            corrected.append(token if not distance and word == token.lower() else word)
        return corrected if corrected != tokens else None
