"""What the terms of a found picture allow (#1100)."""

import pytest

from rushes.footage import terms

CC = "https://creativecommons.org/licenses/"


@pytest.mark.parametrize(
    ("name", "url", "why"),
    [
        ("CC BY-NC 4.0", CC + "by-nc/4.0/", "paid use"),
        ("CC BY-NC-SA 3.0", "", "paid use"),
        ("CC BY-ND 4.0", CC + "by-nd/4.0", "changes"),
        ("CC BY-SA 4.0", CC + "by-sa/4.0/", "whole video"),
        ("cc-by-sa-3.0", "", "whole video"),
        ("GFDL", "", "not known"),
        ("Fair use", "", "not known"),
        ("CC BY", "", "not known"),
        ("CC BY 9.9", CC + "by/9.9/", "not known"),
        ("", "", "not known"),
        ("Copyrighted free use, ask first", "https://example.com/by/4.0", "not known"),
    ],
)
def test_what_is_never_offered(name, url, why):
    got, said = terms.of(name, url)
    assert got is None and why in said


@pytest.mark.parametrize(
    ("name", "url", "known", "credit"),
    [
        ("CC BY 4.0", CC + "by/4.0/", "CC-BY-4.0", True),
        ("cc-by-2.5", "", "CC-BY-2.5", True),
        ("CC BY 3.0 us", CC + "by/3.0/us/deed.en", "CC-BY-3.0", True),
        ("CC0", "http://creativecommons.org/publicdomain/zero/1.0/deed.en", "CC0-1.0", False),
        ("Public domain", "", "public-domain", False),
        ("", "http://creativecommons.org/licenses/publicdomain/", "public-domain", False),
    ],
)
def test_who_asks_for_credit(name, url, known, credit):
    got, _ = terms.of(name, url)
    assert (got["id"], got["credit"]) == (known, credit) and terms.allowed(got)


def test_kept_terms_are_checked_again():
    assert not terms.allowed({"id": "CC-BY-NC-4.0"}) and not terms.allowed(None) and not terms.allowed({})


def test_text_of_a_library_is_one_plain_line():
    assert terms.plain('<a href="x">Jane</a>\n<b>Doe</b> &lt;x&gt; \u202ecba') == "Jane Doe x cba"
    assert len(terms.plain("word " * 100, 50)) <= 50
