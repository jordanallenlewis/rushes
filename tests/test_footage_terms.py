"""What the terms of a found picture allow (#1100)."""

import time

import pytest

from rushes.footage import stretch, terms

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
        ("CC BY 3.0 us", CC + "by/3.0/us/deed.en", "CC-BY-3.0-US", True),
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


@pytest.mark.parametrize(
    ("signs", "why"),
    [
        (("CC BY-NC 4.0", CC + "by/4.0/"), "paid use"),
        (("CC BY-NC-ND 4.0", "https://creativecommons.org/publicdomain/mark/1.0/"), "paid use"),
        (("CC BY-ND 4.0", "https://creativecommons.org/publicdomain/zero/1.0/"), "changes"),
        (("CC BY-SA 4.0", CC + "by/4.0/"), "whole video"),
        (("Public domain", CC + "by-nc/4.0/"), "paid use"),
        (("CC0", CC + "by-sa/3.0/"), "whole video"),
        (("CC BY 4.0", CC + "by/4.0/", "cc-by-nc-4.0"), "paid use"),
        (("CC BY 4.0", CC + "by/4.0/", "", "For non-commercial use only"), "paid use"),
        (("Attribution-NonCommercial 4.0", CC + "by/4.0/"), "paid use"),
        (("CC BY-NoDerivs 3.0", CC + "by/3.0/"), "changes"),
        (("Attribution ShareAlike", CC + "by/3.0/"), "whole video"),
        (("ccbync4.0", CC + "by/4.0/"), "paid use"),
        (("CC BY 4.0", CC + "by/3.0/"), "do not agree"),
        (("CC BY 4.0", "https://creativecommons.org/publicdomain/zero/1.0/"), "do not agree"),
        (("Public domain", CC + "by/4.0/"), "do not agree"),
        (("CC BY 3.0 de", CC + "by/3.0/us/"), "do not agree"),
        (("CC0", "https://creativecommons.org/publicdomain/mark/1.0/"), "do not agree"),
        (("Namensnennung, nicht kommerziell", CC + "by/4.0/"), "not known"),
        (("GFDL", CC + "by/4.0/"), "not known"),
        (("CC BY 4.0", "https://example.com/my-own-terms"), "not known"),
        (("CC BY 4.0", "https://example.com/?x=creativecommons.org/licenses/by/4.0/"), "not known"),
        (("CC BY 3.0 atlantis", ""), "not known"),
        (("", CC + "by/4.0/, " + CC + "by-nc/4.0/"), "paid use"),
        (("", CC + "publicdomain/", "Not for commercial use"), "paid use"),
        (("CC BY 4.0", "", "Free for personal use only"), "paid use"),
        (("CC BY 4.0", "", "No modifications allowed"), "changes"),
        (("", CC + "publicdomain/", "All rights reserved."), "not known"),
        (("Public domain", "", "In copyright"), "not known"),
        (("CC BY 4.0", "", "Ask the maker first"), "not known"),
    ],
)
def test_one_bad_sign_or_two_that_differ_are_enough(signs, why):
    got, said = terms.of(*signs)
    assert got is None and why in said


@pytest.mark.parametrize(
    ("signs", "known", "label", "url"),
    [
        (("CC BY 3.0 de", CC + "by/3.0/de/deed.en", "cc-by-3.0-de"), "CC-BY-3.0-DE", "CC BY 3.0 DE", CC + "by/3.0/de/"),
        (("CC BY 3.0 de", CC + "by/3.0/"), "CC-BY-3.0-DE", "CC BY 3.0 DE", CC + "by/3.0/de/"),
        (("CC BY 3.0 igo", CC + "by/3.0/igo/"), "CC-BY-3.0-IGO", "CC BY 3.0 IGO", CC + "by/3.0/igo/"),
        (("CC BY 4.0", CC + "by/4.0/deed.de"), "CC-BY-4.0", "CC BY 4.0", CC + "by/4.0/"),
        (("CC BY 4.0", CC + "by/4.0", "cc-by-4.0", "Creative Commons Attribution 4.0"), "CC-BY-4.0", "CC BY 4.0", CC + "by/4.0/"),
        (("", CC + "by/2.0/", "Creative Commons Attribution 2.0 Generic"), "CC-BY-2.0", "CC BY 2.0", CC + "by/2.0/"),
        (("", CC + "publicdomain/", "Creative Commons Public Domain license."), "public-domain", "Public domain", ""),
        (("CC BY 2.0", "http://creativecommons.org/licenses/by/2.0/legalcode"), "CC-BY-2.0", "CC BY 2.0", CC + "by/2.0/"),
    ],
)
def test_the_licence_of_a_country_keeps_its_own_address(signs, known, label, url):
    got, _ = terms.of(*signs)
    assert (got["id"], got["label"], got["url"]) == (known, label, url) and terms.allowed(got)


def test_terms_come_back_from_their_id_alone():
    for signs in (("CC BY 4.0",), ("CC BY 3.0 de",), ("CC0",), ("Public domain",)):
        whole, _ = terms.of(*signs)
        assert terms.whole({"id": whole["id"], "credit": False, "label": "x", "url": "javascript:x"}) == whole
    named = terms.named("Say thanks.")
    assert named["credit"] and terms.whole({"id": named["id"], "note": "Say thanks."}) == named
    for bad in ("CC-BY-NC-4.0", "CC-BY-SA-3.0-DE", "CC-BY-9.0", "CC-BY-4.0-DE", "", None, 7, ["CC0-1.0"]):
        assert terms.whole({"id": bad}) is None


def test_text_of_many_open_brackets_is_read_at_once():
    """Once this took a time that grew with the square of the length, and held every other thread up."""
    began = time.process_time()
    assert terms.plain("<" * 100_000 + "Jane") == "Jane"
    assert stretch.captions("00:01.000 --> 00:02.000\n" + "<" * 100_000 + "Jane")[0][2].endswith("Jane")
    assert time.process_time() - began < 1


def test_text_that_cannot_be_written_is_cleaned():
    assert terms.plain("A \ud800 walk\u2028here\x85") == "A walk here"


@pytest.mark.parametrize("words", ["Sunrise at Cape Hatteras, NC", "Waterfall with an ND filter", "Adelaide, SA", "2 ND street"])
def test_a_place_or_a_filter_is_no_licence(words):
    assert terms.forbidden({"title": words, "description": words}) == ""
    assert terms.forbidden({"title": words, "license": "CC BY-NC 4.0"}) != ""


@pytest.mark.parametrize("sign", ["NC", "cc-nc", "BY-SA", "CC BY ND 4.0"])
def test_the_letters_count_where_a_licence_is_named(sign):
    assert terms.of(sign)[0] is None
