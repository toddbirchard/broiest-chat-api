"""Lightweight term/phrase frequency for spotting what chat is talking about."""

import re
from collections import Counter, defaultdict
from typing import Iterable
from urllib.parse import urlparse

_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9'_-]*[a-z0-9]|[a-z]", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\[(?:ip|email|phone)\]")

STOPWORDS = frozenset("""
    a about above after again against all am an and any are aren't as at be because been before being below
    between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each
    few for from further had hadn't has hasn't have haven't having he he'd he'll he's her here here's hers herself
    him himself his how how's i i'd i'll i'm i've if in into is isn't it it's its itself let's me more most
    mustn't my myself no nor not of off on once only or other ought our ours ourselves out over own same shan't she
    she'd she'll she's should shouldn't so some such than that that's the their theirs them themselves then there
    there's these they they'd they'll they're they've this those through to too under until up very was wasn't we
    we'd we'll we're we've were weren't what what's when when's where where's which while who who's whom why why's
    with won't would wouldn't you you'd you'll you're you've your yours yourself yourselves
    im ive dont doesnt didnt cant wont isnt wasnt youre thats whats theres hes shes theyre lets ill id
    just like get got go going gonna gotta wanna yeah yea yes ya yep nah nope ok okay oh ah uh um hmm lol lmao lmfao
    rofl haha hahaha lmaooo lmaoo lolol omg wtf tho though also even still really much many one two
    now then today know think see say said make made want need well back way time thing things good bad
    u ur r im y n k ppl rn tbh idk imo smh bro bros dude man guys guy shit fuck fucking damn
    s t d ll m re ve
    """.split())


def tokenize(text: str, exclude: frozenset[str] = frozenset()) -> list[str]:
    """Lowercase word tokens, minus URLs, redaction placeholders, stopwords, pure numbers and `exclude`d words.

    `exclude` must be lowercase; a possessive (`broiestbot's`) counts as the word itself.
    """
    text = _PLACEHOLDER.sub(" ", _URL.sub(" ", text))
    words = []
    for match in _TOKEN.finditer(text.lower()):
        word = match.group(0).strip("'_-")
        if len(word) < 3 or word in STOPWORDS or word.isdigit() or word.removesuffix("'s") in exclude:
            continue
        words.append(word)
    return words


def link_domains(text: str) -> list[str]:
    """Domains of any links in a message (`www.` stripped)."""
    domains = []
    for url in _URL.findall(text):
        host = urlparse(url if "://" in url else f"http://{url}").hostname or ""
        host = host.removeprefix("www.")
        if host:
            domains.append(host)
    return domains


class TermStats:
    """Accumulates per-message term, bigram and link-domain counts.

    Each term counts at most once per message, so one user spamming a word doesn't dominate.
    Words in `exclude` (lowercase, e.g. bot names) are never counted.
    """

    def __init__(self, exclude: Iterable[str] = ()) -> None:
        self.exclude = frozenset(word.lower() for word in exclude)
        self.terms: Counter[str] = Counter()
        self.bigrams: Counter[str] = Counter()
        self.domains: Counter[str] = Counter()
        self.term_rooms: dict[str, set[str]] = defaultdict(set)
        self.messages = 0

    def add(self, room: str, text: str) -> None:
        self.messages += 1
        words = tokenize(text, self.exclude)
        unique_terms = set(words)
        unique_bigrams = {f"{a} {b}" for a, b in zip(words, words[1:]) if a != b}
        self.terms.update(unique_terms)
        self.bigrams.update(unique_bigrams)
        self.domains.update(set(link_domains(text)))
        for term in unique_terms | unique_bigrams:
            self.term_rooms[term].add(room)

    def add_all(self, rows: Iterable[tuple[str, str]]) -> "TermStats":
        for room, text in rows:
            self.add(room, text)
        return self


def rising_score(current: int, previous: int, current_total: int, previous_total: int) -> float:
    """How much more often a term appears now than in the previous window, normalised for chat volume.

    Add-one smoothing keeps brand-new terms finite and stops rare terms from dominating.
    """
    current_rate = (current + 1) / max(current_total, 1)
    previous_rate = (previous + 1) / max(previous_total, 1)
    return round(current_rate / previous_rate, 2)
