"""Unit tests for redaction and term extraction (no database)."""

import pytest

from chats.scrub import redact
from chats.topics import TermStats, link_domains, rising_score, tokenize


@pytest.mark.parametrize(
    "text, expected",
    [
        ("my ip is 192.168.1.20 lol", "my ip is [ip] lol"),
        ("server at 10.0.0.1:8080", "server at [ip]:8080"),
        ("v6 2001:0db8:85a3:0000:0000:8a2e:0370:7334 here", "v6 [ip] here"),
        ("v6 short fe80::1ff:fe23:4567:890a here", "v6 short [ip] here"),
        ("loopback ::1", "loopback [ip]"),
        ("mail carol@example.com now", "mail [email] now"),
        ("call (555) 867-5309 now", "call [phone] now"),
        ("call 555.867.5309", "call [phone]"),
        ("intl +44 20 7946 0958", "intl [phone]"),
    ],
)
def test_redacts_sensitive_values(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "kickoff at 12:30:45 tonight",
        "score was 3-1 in 2026",
        "version 1.2.3",
        "@broiestbro hello",
        "https://x.com/user/status/1867243560981234567",
        "std::vector is fine",
        "",
    ],
)
def test_leaves_ordinary_text_alone(text):
    assert redact(text) == text


def test_tokenize_drops_urls_stopwords_numbers_and_placeholders():
    words = tokenize("LOL the Pizza https://imgur.com/abc is 100 [ip] pineapple's")
    assert words == ["pizza", "pineapple's"]


def test_link_domains():
    assert link_domains("see https://www.youtube.com/watch?v=1 and www.imgur.com/x") == ["youtube.com", "imgur.com"]


def test_term_stats_counts_each_term_once_per_message():
    stats = TermStats().add_all([("a", "pizza pizza pizza party"), ("b", "pizza")])
    assert stats.terms["pizza"] == 2
    assert stats.bigrams["pizza party"] == 1
    assert stats.term_rooms["pizza"] == {"a", "b"}
    assert stats.messages == 2


def test_term_stats_excludes_given_words_case_insensitively():
    stats = TermStats(["BROIESTBOT", "LmaoLover"]).add_all(
        [("a", "@BroiestBot weather pls"), ("a", "lmaolover's memes slap"), ("a", "broiestbot meme")]
    )
    assert "broiestbot" not in stats.terms and "lmaolover's" not in stats.terms
    assert not [bigram for bigram in stats.bigrams if "broiestbot" in bigram or "lmaolover" in bigram]
    assert stats.terms["meme"] == 1 and stats.terms["memes"] == 1


def test_rising_score_normalises_for_volume():
    assert rising_score(10, 10, 100, 100) == 1.0
    assert rising_score(10, 10, 100, 200) == 2.0  # same count, half the chatter: relatively hotter
    assert rising_score(9, 0, 100, 100) == 10.0
