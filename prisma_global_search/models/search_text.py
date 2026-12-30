"""Pure text helpers for Global Search. No ORM access, so everything here is
unit-testable and shared by query parsing, ranking, and highlighting."""
import calendar
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache

MAX_TOKENS = 8
MAX_QUERY_LENGTH = 200

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

# What a user types after a shortcut to create a record, unless they chose another.
CREATE_KEY = "+"
# Keys that can be pressed after a shortcut in place of typing a sign.
CREATE_PRESSES = ("enter", "shift", "shift+enter")


def is_create_text(text):
    """A digit is a document number, "/" opens the menus and quotes mark literal
    text. Brackets are how a key to press is stored."""
    return bool(re.fullmatch(r"[^\W\d_]{1,10}|[^\w\s\"'“”/<>]{1,3}", text or ""))


def split_create_key(stored):
    """(key to press or None, text to type) of a stored setting."""
    stored = (stored or "").strip()
    press = stored[1:-1] if stored.startswith("<") else ""
    if press in CREATE_PRESSES:
        return press, CREATE_KEY
    return None, stored if is_create_text(stored) else CREATE_KEY


def create_prefix(text, key=CREATE_KEY):
    """The shortcut in "so+" or "so +", or None. A word needs a space: "so new"."""
    key = (key or "").strip() or CREATE_KEY
    gap = r"\s+" if key.isalpha() else r"\s*"
    match = re.fullmatch(r"([A-Za-z0-9_\-]+)%s%s" % (gap, re.escape(key)), (text or "").strip(), re.IGNORECASE)
    return match and match.group(1)


def fold(value):
    """Case- and accent-insensitive form of a value."""
    return fold_with_map(value)[0]


def fold_with_map(value):
    """Return the folded text and, per folded character, its source index."""
    chars, positions = [], []
    for index, char in enumerate(str(value or "")):
        for part in unicodedata.normalize("NFKD", char):
            if unicodedata.combining(part):
                continue
            for lowered in part.casefold():
                chars.append(lowered)
                positions.append(index)
    return "".join(chars), positions


def find_span(value, needle):
    """Locate ``needle`` in ``value`` ignoring case and accents, preferring the
    start of a word. Returns source offsets or None."""
    folded, positions = fold_with_map(value)
    target = fold(needle)
    if not target or not folded:
        return None
    start = folded.find(target)
    if start < 0:
        return None
    probe = start
    while probe >= 0:
        if probe == 0 or not folded[probe - 1].isalnum():
            start = probe
            break
        probe = folded.find(target, probe + 1)
    return positions[start], positions[start + len(target) - 1] + 1


def find_digit_span(value, digits):
    """Locate a digit sequence in a formatted number such as +971 4 555 1234."""
    source = [(char, index) for index, char in enumerate(str(value or "")) if char.isdigit()]
    start = "".join(char for char, _index in source).find(digits)
    if not digits or start < 0:
        return None
    return source[start][1], source[start + len(digits) - 1][1] + 1


def clean_input(value):
    """Bounded, single-spaced text PostgreSQL accepts: no NUL or other control
    characters, no unpaired surrogates from a truncated emoji."""
    text = str(value or "")[:MAX_QUERY_LENGTH].encode("utf-8", "ignore").decode()
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())


def words(value):
    return _WORD_RE.findall(fold(value))


def escape_like(value):
    """Make user text literal inside a LIKE pattern."""
    return re.sub(r"([\\%_])", r"\\\1", str(value or ""))


def phone_digits(value):
    """Digits of a phone-like token without its trunk or 00 prefix, else ''."""
    if not re.fullmatch(r"\+?[\d\s().\-]+", value or ""):
        return ""
    digits = re.sub(r"\D", "", value)
    return digits.lstrip("0") if len(digits) >= 5 else ""


def trailing_number(value):
    match = re.search(r"(\d+)\W*$", str(value or ""))
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# Typo tolerance
# ---------------------------------------------------------------------------

def allowed_edits(token):
    """Edits tolerated for a token. Codes and short words must match as typed."""
    if any(char.isdigit() for char in token) or len(token) < 4:
        return 0
    return 1 if len(token) < 8 else 2


def edit_distance(left, right, limit=2):
    """Damerau-Levenshtein (adjacent swaps cost 1), or limit + 1 when exceeded."""
    if left == right:
        return 0
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    before_previous, previous = None, list(range(len(right) + 1))
    for row, left_char in enumerate(left, start=1):
        current = [row]
        for column, right_char in enumerate(right, start=1):
            cost = int(left_char != right_char)
            best = min(previous[column] + 1, current[column - 1] + 1, previous[column - 1] + cost)
            if (
                before_previous is not None and column > 1
                and left_char == right[column - 2] and left[row - 2] == right_char
            ):
                best = min(best, before_previous[column - 2] + 1)
            current.append(best)
        if min(current) > limit:
            return limit + 1
        before_previous, previous = previous, current
    return min(previous[-1], limit + 1)


# ---------------------------------------------------------------------------
# Query syntax
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Locale:
    """How the user writes numbers and dates. Hashable, so patterns are built
    once per locale."""
    day_first: bool = False
    decimal_point: str = "."
    months: tuple = ()        # ((folded name, number), ...) besides English
    currencies: tuple = ()    # symbols and codes


DEFAULT_LOCALE = Locale()


@dataclass
class QuerySyntax:
    """Structured filters lifted out of a query, plus the remaining free text."""
    text: str = ""
    tokens: list = field(default_factory=list)
    excluded: list = field(default_factory=list)
    amounts: list = field(default_factory=list)   # [(operator, number)]
    # Whole amounts to find, as (lowest, below) around what was typed.
    exact_amount: tuple = None
    date_from: date = None
    date_to: date = None                          # inclusive
    status: str = ""
    owner: str = ""

    @property
    def has_filters(self):
        return bool(
            self.amounts or self.exact_amount or self.date_from or self.date_to
            or self.status or self.owner)


_STATUS_RE = re.compile(r'(?<!\S)(?:is|status|state):(?:"([^"]+)"|(\S+))', re.IGNORECASE)
_OWNER_RE = re.compile(r'(?<!\S)(?:by|owner|user|salesperson):(?:"([^"]+)"|(\S+))', re.IGNORECASE)
_QUOTED_RE = re.compile(r'(?<!\S)(-?)"([^"]+)"')


# -- Amounts ----------------------------------------------------------------

_DIGITS = r"\d[\d.,]*(?<=\d)"
_PLAIN_NUMBER_RE = re.compile(_DIGITS)
# 31,750 or 1,23,456.50 or 31.750,00: nothing but an amount is written this way.
_GROUPED_RE = re.compile(r"\d{1,3}(?:(?:,\d{2,3})*,\d{3}(?:\.\d+)?|(?:\.\d{3})+,\d+|(?:\.\d{3}){2,})")


def parse_number(text, decimal_point="."):
    """Value of a number with either separator convention, or None."""
    if not _PLAIN_NUMBER_RE.fullmatch(text or ""):
        return None
    last = max(text.rfind("."), text.rfind(","))
    if last >= 0:
        separator, tail = text[last], len(text) - last - 1
        other = "." if separator == "," else ","
        is_decimal = text.count(separator) == 1 and (
            other in text or tail != 3 or separator == decimal_point)
        whole, fraction = (text[:last], text[last + 1:]) if is_decimal else (text, "")
        text = re.sub(r"[.,]", "", whole) + ("." + fraction if fraction else "")
    return float(text)


def amount_span(text, decimal_point="."):
    """Amounts a typed number stands for, as (lowest, below). Without decimals
    that includes the cents: 31750 finds 31,750.40."""
    number = parse_number(text, decimal_point)
    if number is None:
        return None
    has_decimals = not number.is_integer() or bool(re.search(r"[.,]\d{1,2}$", text))
    return number - 0.005, number + (0.005 if has_decimals else 0.995)


def bare_amount(token, decimal_point="."):
    """The amounts a word may stand for when it is just a number. One or two
    digits are a document number, never worth reading as an amount."""
    if len(re.sub(r"\D", "", token or "")) < 3 or len(token) > 16:
        return None
    return amount_span(token, decimal_point)


@lru_cache(maxsize=32)
def _amount_patterns(locale):
    currency = "|".join(sorted(
        map(re.escape, {"$", "€", "£", "¥", "₹", *locale.currencies}), key=len, reverse=True))
    mark = r"(?:%s)" % currency
    number = r"(?:%s\s?)?(%s)\s?([km])?(?:\s?%s)?" % (mark, _DIGITS, mark)
    label = r"(?:(?:amount|total)\s*:?\s*)?"

    def pattern(text):
        return re.compile(r"(?<!\S)%s(?!\S)" % text, re.IGNORECASE)

    return {
        "range": pattern(label + number + r"\s?\.\.\s?" + number),
        # "and" may already be gone: document names drop filler words.
        "between": pattern(label + r"between\s+" + number + r"(?:\s+(?:and|to))?\s+" + number),
        "compare": pattern(label + r"(>=|<=|>|<)\s*" + number),
        "words": pattern(label + r"(over|above|more than|under|below|less than)\s+" + number),
        "exact": pattern(r"(?:(?:amount|total)(?:\s*[:=]\s*|\s+)|=\s*)" + number),
        "marked": pattern(r"(?:%s\s?(%s)\s?([km])?|(%s)\s?([km])?\s?%s)" % (mark, _DIGITS, _DIGITS, mark)),
        "grouped": pattern(r"(%s)()" % _GROUPED_RE.pattern),
    }


_MULTIPLIERS = {"k": 1_000, "m": 1_000_000}


def _take_amounts(rest, result, locale):
    """Lift amount conditions into ``result``; returns the remaining text."""
    patterns = _amount_patterns(locale)

    def value(digits, suffix):
        return parse_number(digits, locale.decimal_point) * _MULTIPLIERS.get((suffix or "").lower(), 1)

    def take_range(match):
        # In "5..10k" both ends are thousands.
        low = value(match.group(1), match.group(2) or match.group(4))
        high = value(*match.group(3, 4))
        result.amounts += [(">=", min(low, high)), ("<=", max(low, high))]
        return " "

    def take_compare(match):
        operator = match.group(1).lower()
        operator = {"over": ">", "above": ">", "more than": ">"}.get(
            operator, operator if operator[0] in "<>" else "<")
        result.amounts.append((operator, value(*match.group(2, 3))))
        return " "

    def take_exact(match):
        if result.exact_amount:
            return match.group(0)
        digits, suffix = next(
            pair for pair in zip(match.groups()[::2], match.groups()[1::2]) if pair[0])
        if suffix:
            amount = value(digits, suffix)
            result.exact_amount = (amount - 0.005, amount + 0.005)
        else:
            result.exact_amount = amount_span(digits, locale.decimal_point)
        return " "

    for name, take in (
        ("range", take_range), ("between", take_range), ("compare", take_compare),
        ("words", take_compare), ("exact", take_exact), ("marked", take_exact), ("grouped", take_exact),
    ):
        rest = patterns[name].sub(take, rest)
    return rest


# -- Dates ------------------------------------------------------------------

_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): number for number, name in enumerate(calendar.month_abbr) if name})
_MONTHS["sept"] = 9
_YEAR = r"(?:19|20)\d{2}"
_WEEKDAYS = {name.lower(): number for number, name in enumerate(calendar.day_name)}
_WEEKDAYS.update({name.lower(): number for number, name in enumerate(calendar.day_abbr)})
_WEEKDAYS.update({"tues": 1, "weds": 2, "thur": 3, "thurs": 3})


def _one_of(names):
    return "(?:%s)" % "|".join(sorted(map(re.escape, names), key=len, reverse=True))


@lru_cache(maxsize=64)
def _date_patterns(locale, loose=False):
    """Every way to write a date. ``loose`` adds the forms that may as well be a
    name, a code or a number ("december", "dec20", "20122026"); they are tried
    only when the words themselves find nothing."""
    months = {**_MONTHS, **dict(locale.months)}
    month_name = _one_of(months)
    if loose:
        # "decem 20", but not "jui", which may be juin or juillet.
        shortened = {}
        for name, number in months.items():
            for length in range(3, len(name)):
                shortened.setdefault(name[:length], set()).add(number)
        months = {**{name: min(numbers) for name, numbers in shortened.items() if len(numbers) == 1}, **months}
    month, weekday = _one_of(months), _one_of(_WEEKDAYS)
    day = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
    unit = r"(?:week|month|quarter|year)"
    gap = r"[\s\-/.,]" + ("*" if loose else "+")
    to = r"\s*(?:-|–|to|until|till)\s*"
    # "dec 20 26" ends in a year, "1 dec 24 dec" in another day.
    year = r"(?:[\s\-/.,]*(%s)|[\s\-/.,]*(?:[\s\-/.,]|')'?([12]\d|3[0-5])(?![\s\-/.]*(?:of\s+)?%s))?" % (_YEAR, month)
    forms = [
        ("day", r"(today|yesterday|tomorrow)"),
        ("unit", r"(this|last|next)\s+(%s)" % unit),
        ("count", r"(last|past|next)\s+(\d{1,3})\s+(days?|weeks?|months?)"),
        ("weekday", r"(last|this|next)\s+(%s)" % weekday),
        ("iso", r"(%s)[-/.](\d{1,2})[-/.](\d{1,2})" % _YEAR),
        ("numeric", r"(\d{1,2})\s?([-/.])\s?(\d{1,2})\s?\2\s?(%s)" % _YEAR),
        ("numeric", r"(\d{1,2})(%s)(\d{1,2})\2(\d{2})" % ("[-/.]" if loose else "/")),
        ("days_month", r"(%s)%s(%s)(?:\s+of\s+|%s)(%s)\.?%s" % (day, to, day, gap, month, year)),
        ("month_days", r"(%s)\.?\s+(%s)%s(%s)%s" % (month, day, to, day, year)),
        ("day_month", r"(%s)(?:\s+of\s+|%s)(%s)\.?%s" % (day, gap, month, year)),
        ("month_day", r"(%s)\.?%s(%s)%s" % (month, gap, day, year)),
        ("year_month_day", r"(%s)%s(%s)\.?%s(%s)" % (_YEAR, gap, month, gap, day)),
        ("month_year", r"(%s)\.?(?:%s|')(%s)" % (month, gap, _YEAR)),
        ("month_year", r"(%s)\.?\s?'(\d{2})" % month),
        ("year_month", r"(%s)%s(%s)" % (_YEAR, gap, month)),
        ("month_number", r"(0?[1-9]|1[0-2])[-/](%s)" % _YEAR),
        ("quarter", r"q([1-4])\s+(%s)" % _YEAR),
        # A lone "june" may be a person, and "2026" part of a number.
        ("in", r"in\s+(?:(%s)|(%s))" % (month, _YEAR)),
    ]
    if loose:
        forms += [
            ("numeric", r"(\d{1,2})(\s+)(\d{1,2})\s+(%s)" % _YEAR),
            ("numeric", r"(\d{1,2})([-/.])(\d{1,2})()"),
            ("compact", r"(\d{8})"),
            ("year_month_number", r"(%s)[-/](0?[1-9]|1[0-2])" % _YEAR),
            ("weekday", r"()(%s)" % weekday),
            # In full: "marc" is a person.
            ("month", r"(%s)" % month_name),
        ]
    # Backreferences inside one form would shift once the forms are joined.
    point = "|".join(form.replace(r"\2", "[-/.]") for _name, form in forms)
    point = "(?:%s)" % re.sub(r"(?<!\\)\((?!\?)", "(?:", point)
    lead = r"(?:(?:the|%s)\.?,?\s+)?" % weekday
    full = re.compile(
        r"(?<!\S)(?:(since|after|before|until|till|from|between)\s+|(?:on|in|during|dated|date)\s+|date:\s*)?"
        r"%s(%s)(?:(?:\s*\.\.\s*|\s+(?:(?:to|and|until|till|-|–)\s+)?)%s(%s))?(?!\S)" % (lead, point, lead, point),
        re.IGNORECASE)
    return full, [(name, re.compile(form, re.IGNORECASE)) for name, form in forms], months


def _month_start(day, offset=0):
    index = day.year * 12 + day.month - 1 + offset
    return date(index // 12, index % 12 + 1, 1)


def _shift_months(day, offset):
    start = _month_start(day, offset)
    return start.replace(day=min(day.day, calendar.monthrange(start.year, start.month)[1]))


def _span(start, months):
    return start, _month_start(start, months) - timedelta(days=1)


def _resolve_point(text, today, locale, loose=False):
    """One date expression as an inclusive (from, to) pair. Raises ValueError for
    a day that does not exist."""
    _full, forms, months = _date_patterns(locale, loose)
    name, match = next(
        ((name, match) for name, pattern in forms if (match := pattern.fullmatch(text))), (None, None))
    if not match:
        raise ValueError(text)  # e.g. 12/24.2026
    groups = match.groups()

    def ordinal(value):
        return int(re.match(r"\d+", value).group())

    def full_year(value):
        return int(value) + (2000 if len(value) == 2 else 0)

    def numeric(first, second, year, day_first):
        # 24/12 and 12/24 can each be read one way only.
        if first > 12 or second > 12:
            day_first = first > 12
        return past_or_today(*((first, second) if day_first else (second, first)), year)

    def past_or_today(day_number, month_number, year):
        if year:
            return date(full_year(year), month_number, day_number)
        # Records are about the past: without a year, the latest such day.
        for candidate in range(today.year, today.year - 8, -1):
            try:
                day = date(candidate, month_number, day_number)
            except ValueError:
                continue
            if day <= today:
                return day
        raise ValueError(text)

    if name == "day":
        day = today + timedelta(days={"today": 0, "yesterday": -1, "tomorrow": 1}[groups[0].lower()])
        return day, day
    if name == "unit":
        step, unit = {"last": -1, "this": 0, "next": 1}[groups[0].lower()], groups[1].lower()
        if unit == "week":
            start = today + timedelta(days=7 * step - today.weekday())
            return start, start + timedelta(days=6)
        length = {"month": 1, "quarter": 3, "year": 12}[unit]
        return _span(_month_start(today, step * length - (today.month - 1) % length), length)
    if name == "count":
        count, unit = int(groups[1]), groups[2].lower()
        count = count if groups[0].lower() == "next" else -count
        other = (
            _shift_months(today, count) if unit.startswith("month")
            else today + timedelta(days=count * (7 if unit.startswith("week") else 1)))
        return min(today, other), max(today, other)
    if name == "iso":
        day = date(*map(int, groups))
        return day, day
    if name == "numeric":
        # Dots are only used day first.
        day = numeric(int(groups[0]), int(groups[2]), groups[3], locale.day_first or groups[1] == ".")
        return day, day
    if name == "compact":
        digits = groups[0]
        if re.match(_YEAR, digits) and 1 <= int(digits[4:6]) <= 12:
            day = date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))
        elif re.match(_YEAR, digits[4:]):
            day = numeric(int(digits[:2]), int(digits[2:4]), digits[4:], locale.day_first)
        else:
            raise ValueError(text)
        return day, day
    if name == "weekday":
        which, number = groups[0].lower(), _WEEKDAYS[groups[1].lower()]
        if which == "this":
            day = today + timedelta(days=number - today.weekday())
        elif which == "next":
            day = today + timedelta(days=(number - today.weekday() - 1) % 7 + 1)
        else:
            back = (today.weekday() - number) % 7
            day = today - timedelta(days=back or (7 if which == "last" else 0))
        return day, day
    if name in ("days_month", "month_days"):
        first, second, month = groups[:3] if name == "days_month" else (*groups[1:3], groups[0])
        first, second = sorted((ordinal(first), ordinal(second)))
        start = past_or_today(first, months[fold(month)], groups[3] or groups[4])
        return start, start.replace(day=second)
    if name in ("day_month", "month_day"):
        number, month = groups[:2] if name == "day_month" else groups[1::-1]
        day = past_or_today(ordinal(number), months[fold(month)], groups[2] or groups[3])
        return day, day
    if name == "year_month_day":
        day = date(int(groups[0]), months[fold(groups[1])], ordinal(groups[2]))
        return day, day
    if name in ("month_year", "year_month"):
        month, year = groups if name == "month_year" else groups[::-1]
        return _span(date(full_year(year), months[fold(month)], 1), 1)
    if name == "year_month_number":
        return _span(date(int(groups[0]), int(groups[1]), 1), 1)
    if name == "month_number":
        return _span(date(int(groups[1]), int(groups[0]), 1), 1)
    if name == "quarter":
        return _span(date(int(groups[1]), 3 * int(groups[0]) - 2, 1), 3)
    if name == "in" and groups[1]:
        return _span(date(int(groups[1]), 1, 1), 12)
    return _span(past_or_today(1, months[fold(groups[0])], None), 1)


def _written_order(text):
    """True for 24/12/2026, False for 12/24/2026, None when both are possible."""
    match = re.match(r"(\d{1,2})[-/.\s]+(\d{1,2})(?!\d)", text or "")
    first, second = map(int, match.groups()) if match else (0, 0)
    return None if first <= 12 and second <= 12 else first > 12


def resolve_date_range(match, today, locale=DEFAULT_LOCALE, loose=False):
    """Convert a match of the date pattern to an inclusive (from, to) pair; an
    open end is None."""
    bound, first, second = match.groups()
    if second:
        # In "1/12/2026 - 24/12/2026" the second date tells how to read the first.
        order = next((o for o in map(_written_order, (first, second)) if o is not None), None)
        if order is not None:
            locale = replace(locale, day_first=order)
    start, end = _resolve_point(first, today, locale, loose)
    if second:
        def without_year(text):
            return not re.match(r"today|yesterday|tomorrow|last|this|next|past", text, re.IGNORECASE) and (
                _resolve_point(text, date(2016, 12, 31), locale, loose)
                != _resolve_point(text, date(2020, 12, 31), locale, loose))

        other_start, other_end = _resolve_point(second, today, locale, loose)
        if without_year(first) and not without_year(second):
            # "1 dec to 24 dec 2025": the year counts for both.
            start, end = _resolve_point(first, other_end, locale, loose)
        elif without_year(second) and other_end < start:
            # "20 dec to 5 jan" ends after it starts.
            other_start, other_end = _resolve_point(second, _shift_months(start, 12), locale, loose)
        return min(start, other_start), max(end, other_end)
    return {
        "since": (start, None), "from": (start, None),
        "after": (end + timedelta(days=1), None),
        "before": (None, start - timedelta(days=1)),
        "until": (None, end), "till": (None, end),
    }.get((bound or "").lower(), (start, end))


def find_date_phrase(text, locale=DEFAULT_LOCALE):
    match = _date_patterns(locale)[0].search(text)
    return match and match.span()


def _take_dates(rest, result, today, locale, loose=False):
    # "12/20" alone is a day; "pipe 1/2" and "3/4" are sizes unless nothing else fits.
    alone = re.fullmatch(r"(on\s+|date:?\s*)?(\d{1,2})/(\d{1,2})", rest.strip(), re.IGNORECASE)
    if alone:
        above, below = int(alone[2]), int(alone[3])
        loose = loose or bool(alone[1]) or not (above < below and below in (2, 4, 8, 16, 32))
    match = _date_patterns(locale, loose)[0].search(rest)
    if not match:
        return rest
    if re.fullmatch(r"[^\W\d]{1,3}", match.group()) and match.group() != rest.strip():
        return rest  # "sun power", "jan smith"
    try:
        result.date_from, result.date_to = resolve_date_range(match, today, locale, loose)
    except (ValueError, OverflowError):
        return rest  # e.g. 2026-02-31: keep the words literal
    return rest[:match.start()] + " " + rest[match.end():]


def tokenize(text):
    """Split free text into (tokens, excluded), honouring quotes and -word."""
    tokens, excluded = [], []

    def take_quoted(match):
        (excluded if match.group(1) else tokens).append(match.group(2).strip())
        return " "

    rest = _QUOTED_RE.sub(take_quoted, text or "").replace('"', " ")
    for part in rest.split():
        if part.startswith("-") and len(part) > 2 and part[1].isalpha():
            excluded.append(part[1:])
        elif any(char.isalnum() for char in part):
            tokens.append(part.strip(",;"))
    tokens = [token for token in dict.fromkeys(tokens) if token]
    return tokens[:MAX_TOKENS], [token for token in dict.fromkeys(excluded) if token][:MAX_TOKENS]


def parse_syntax(text, today, filters=True, locale=DEFAULT_LOCALE, loose=False):
    """Lift supported filters out of free text. ``filters=False`` keeps every
    word literal, which is how the engine retries when filters match nothing.
    ``loose`` also reads dates that look like a name or a number."""
    text = " ".join((text or "")[:MAX_QUERY_LENGTH].split())
    result = QuerySyntax()
    if filters:
        def take_status(match):
            result.status = match.group(1) or match.group(2)
            return " "

        def take_owner(match):
            result.owner = match.group(1) or match.group(2)
            return " "

        # What stands in quotes is text, whatever it looks like.
        quoted = []

        def protect(match):
            quoted.append(match.group(0))
            return "\x00%d\x00" % (len(quoted) - 1)

        rest = _STATUS_RE.sub(take_status, text)
        rest = _OWNER_RE.sub(take_owner, rest)
        rest = _QUOTED_RE.sub(protect, rest)
        # Dates first: "between 1.12.2026 and 24.12.2026" holds no amounts.
        rest = _take_dates(rest, result, today, locale, loose)
        rest = _take_amounts(rest, result, locale)
        rest = re.sub(r"\x00(\d+)\x00", lambda match: quoted[int(match.group(1))], rest)
        text = " ".join(rest.split())
    result.tokens, result.excluded = tokenize(text)
    result.text = " ".join(result.tokens)
    return result
