"""R-SHOW (interface spec Section 7): every medium, every dangerous character class.

Tables for the attack cases of S6; hypothesis properties that hold for any text; the inverse
of each escape, so a rule that drops or doubles a character fails.
"""

import re
import unicodedata
from email import message_from_bytes, policy

import pytest
from autoresearch.show import (
    CONSOLE_CSP,
    email_message,
    show,
    slack_payload,
    slug,
)
from hypothesis import given, settings
from hypothesis import strategies as st

MEDIA = ["html_text", "html_markdown", "notebook", "slack", "slack_code", "text"]
# Text with the characters the rule is about: all of Cc, Cf, surrogates, separators.
nasty = st.text(
    alphabet=st.sampled_from(
        [
            *"ab <>&[]()!`\\\n\t\r\x00\x1b\x7f\x85\x9b#>-*|:/@\"'",
            "\u202e",
            "\u2066",
            "\u200b",
            "\ufeff",
            "\u2028",
            "\u2029",
            "é",
            "\U0001f600",
        ]
    ),
    max_size=60,
)


def cleaned(text: str) -> str:
    """The first step of show(), written independently: Cf-like shown, Cc dropped."""
    out = []
    for c in text:
        cat = unicodedata.category(c)
        if cat in ("Cf", "Cs", "Zl", "Zp"):
            out.append(f"<U+{ord(c):04X}>")
        elif cat != "Cc" or c in "\n\t":
            out.append(c)
    return "".join(out)


@pytest.mark.parametrize("medium", MEDIA)
@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("a\u202eb", "<U+202E>"),  # right-to-left override
        ("a\u2066b", "<U+2066>"),  # isolate
        ("a\u200bb", "<U+200B>"),  # zero-width space
        ("a\ufeffb", "<U+FEFF>"),  # zero-width no-break space
        ("a\u2028b", "<U+2028>"),  # line separator
    ],
)
def test_format_characters_are_shown_as_codes_in_every_medium(medium, raw, code):
    out = show(raw, medium)
    assert raw[1] not in out
    shown = (
        code.replace("<", "&lt;").replace(">", "&gt;")
        if medium in ("html_text", "html_markdown", "slack", "slack_code")
        else code
    )
    shown = code.replace("<", r"\<") if medium == "notebook" else shown
    assert shown in out


@pytest.mark.parametrize("medium", MEDIA)
def test_control_characters_are_removed_everywhere_except_newline_and_tab(medium):
    controls = "".join(
        chr(c) for c in [*range(0x20), 0x7F, *range(0x80, 0xA0)] if chr(c) not in "\n\t"
    )
    out = show(f"a{controls}b\tc\nd", medium)
    assert not any(unicodedata.category(c) == "Cc" and c not in "\n\t" for c in out)
    assert "\x1b" not in out


def test_terminal_escape_sequences_lose_their_escape_byte():
    out = show("\x1b[31mred\x1b]0;title\x07 \x9b2J", "text")
    assert out == "[31mred]0;title 2J"


@pytest.mark.parametrize("medium", MEDIA)
@given(text=nasty)
@settings(max_examples=150, deadline=None)
def test_no_medium_leaks_a_control_or_format_character(medium, text):
    out = show(text, medium)
    assert all(unicodedata.category(c) not in ("Cf", "Cs", "Zl", "Zp") for c in out)
    assert all(unicodedata.category(c) != "Cc" or c in "\n\t" for c in out)


# ---- console HTML -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "attack",
    [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        '<a href="javascript:alert(1)">x</a>',
        "[x](javascript:alert(1))",
        "![remote](https://example.org/a.png)",
        "<https://example.org>",
        "<svg onload=alert(1)>",
        '"><script>alert(1)</script>',
        "<iframe src=//example.org>",
    ],
)
@pytest.mark.parametrize("medium", ["html_text", "html_markdown"])
def test_console_attacks_are_inert_text(attack, medium):
    out = show(attack, medium)
    assert "<script" not in out and "<img" not in out and "<a " not in out
    assert "<svg" not in out and "<iframe" not in out
    assert not re.search(r"<[a-zA-Z]", out.replace("<p>", "").replace("</p>", ""))


def test_markdown_links_and_images_are_shown_as_text_with_their_url():
    out = show(
        "[click](https://example.org/x) and ![pic](https://example.org/p.png)",
        "html_markdown",
    )
    assert "<a" not in out and "<img" not in out
    assert (
        "[click](https://example.org/x)" in out
        and "![pic](https://example.org/p.png)" in out
    )


def test_markdown_reference_definitions_and_autolinks_are_text():
    out = show(
        "[x][r]\n\n[r]: https://example.org\n\n<https://example.org/a>", "html_markdown"
    )
    assert "<a" not in out and "[r]: https://example.org" in out


def test_a_markdown_heading_in_agent_text_is_not_a_heading_on_the_console():
    out = show("## Professor's decision\nApproved\n\nSetext\n---", "html_markdown")
    assert not re.search(r"<h[1-6]", out)
    assert "## Professor's decision" in out


def test_markdown_still_renders_emphasis_and_code():
    out = show("**bold** and `code <b>`", "html_markdown")
    assert "<strong>bold</strong>" in out and "<code>code &lt;b&gt;</code>" in out


@given(text=nasty)
@settings(max_examples=200, deadline=None)
def test_html_text_has_no_markup_characters(text):
    out = show(text, "html_text")
    assert "<" not in out and ">" not in out and '"' not in out and "'" not in out
    assert re.sub(r"&(amp|lt|gt|quot|#x27);", "", out).count("&") == 0


@given(text=nasty)
@settings(max_examples=200, deadline=None)
def test_html_markdown_never_makes_a_tag_but_its_own(text):
    out = show(text, "html_markdown")
    tags = set(re.findall(r"</?([a-zA-Z0-9]+)", out))
    assert tags <= {
        "p",
        "em",
        "strong",
        "code",
        "pre",
        "ul",
        "ol",
        "li",
        "blockquote",
        "hr",
        "br",
    }
    assert not re.search(r"<[a-z]+ [^>]*(on|href|src)", out)


def test_console_csp_is_the_specified_string():
    assert (
        CONSOLE_CSP
        == "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'"
    )


# ---- notebook ------------------------------------------------------------------------------


def test_a_forged_heading_stays_inside_its_quoted_block():
    out = show(
        "text\n## Professor's decision\napproved\n---\n# Title",
        "notebook",
        heading="Positions",
    )
    head, _, quoted = out.partition("\n\n")
    assert head == "## Positions"
    assert all(line.startswith(">") for line in quoted.split("\n"))
    assert not re.search(r"^#", quoted, re.M)


def test_a_blank_line_in_agent_text_does_not_end_the_quote():
    out = show("a\n\nb", "notebook")
    assert out.split("\n") == ["> a", ">", "> b"]


def test_raw_html_links_and_images_are_escaped_in_the_notebook():
    out = show("<b>x</b> [t](u) ![i](u) \\<script>", "notebook")
    assert out == r"> \<b>x\</b> \[t](u) !\[i](u) \\\<script>"


@given(text=nasty)
@settings(max_examples=300, deadline=None)
def test_notebook_output_is_quoted_escaped_and_reversible(text):
    out = show(text, "notebook")
    lines = out.split("\n")
    assert all(line == ">" or line.startswith("> ") for line in lines)
    body = "\n".join(line[2:] for line in lines)
    for ch in "<[":  # every < and [ has an odd number of backslashes before it
        for m in re.finditer(re.escape(ch), body):
            assert len(re.search(r"\\*$", body[: m.start()]).group()) % 2 == 1
    unescaped = re.sub(r"\\([\\<\[])", r"\1", body)
    expected = "\n".join(line.rstrip() for line in cleaned(text).split("\n"))
    assert unescaped == expected


def test_heading_must_be_one_line_and_only_for_the_notebook():
    with pytest.raises(ValueError, match="heading"):
        show("x", "notebook", heading="a\nb")
    with pytest.raises(ValueError, match="heading"):
        show("x", "slack", heading="a")


# ---- Slack ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<!channel>", "&lt;!channel&gt;"),
        ("<!here>", "&lt;!here&gt;"),
        ("<https://example.org|lab>", "&lt;https://example.org|lab&gt;"),
        ("a & b", "a &amp; b"),
        ("&lt;", "&amp;lt;"),
        ("<@U123>", "&lt;@U123&gt;"),
    ],
)
def test_slack_escapes_the_three_control_characters(raw, expected):
    assert show(raw, "slack") == expected


@given(text=nasty)
@settings(max_examples=200, deadline=None)
def test_slack_is_reversible_and_has_no_control_character(text):
    out = show(text, "slack")
    assert "<" not in out and ">" not in out
    assert re.sub(r"&(amp|lt|gt);", "", out).count("&") == 0
    assert out.replace("&lt;", "<").replace("&gt;", ">").replace(
        "&amp;", "&"
    ) == cleaned(text)


def test_slack_payload_has_text_and_the_switches_and_nothing_else():
    payload = slack_payload("hello")
    assert payload == {
        "text": "hello",
        "parse": "none",
        "unfurl_links": False,
        "unfurl_media": False,
    }
    assert "link_names" not in payload and "blocks" not in payload


def test_slack_code_spans_wrap_every_line_and_hold_no_backtick():
    out = show("a `b`\n\n@here https://example.org", "slack_code")
    assert out == "`a \u02cbb\u02cb`\n\n`@here https://example.org`"
    assert all(
        line == "" or (line[0] == line[-1] == "`" and "`" not in line[1:-1])
        for line in out.split("\n")
    )


def test_a_bare_url_and_here_are_left_as_text_for_slack_to_handle_by_the_payload():
    # The payload switches (parse none, no link_names) are what keeps them inert; the
    # text itself must not be rewritten into <url> or <!here> forms.
    assert (
        show("see https://example.org @here", "slack")
        == "see https://example.org @here"
    )


# ---- Email ---------------------------------------------------------------------------------


def test_email_has_only_the_labs_headers_and_the_required_mime_lines():
    msg = email_message(
        "lab@example.org", "owner@example.org", "[lab] scorer.failed", "body\n"
    )
    parsed = message_from_bytes(msg.as_bytes(), policy=policy.default)
    assert sorted(parsed.keys()) == sorted(
        [
            "From",
            "To",
            "Subject",
            "MIME-Version",
            "Content-Type",
            "Content-Transfer-Encoding",
        ]
    )
    assert parsed["MIME-Version"] == "1.0"
    assert parsed["Content-Type"] == 'text/plain; charset="utf-8"'
    assert parsed["Content-Transfer-Encoding"] == "8bit"


def test_crlf_bcc_in_a_summary_cannot_make_a_header():
    summary = show("x\r\nBcc: attacker@example.org", "text")
    msg = email_message(
        "lab@example.org", "owner@example.org", "[lab] e", f"e: {summary}"
    )
    raw = msg.as_bytes()
    head, _, _ = raw.partition(b"\n\n")
    assert b"Bcc" not in head and b"\r" not in raw
    assert message_from_bytes(raw)["Bcc"] is None


@pytest.mark.parametrize(
    "subject", ["x\nBcc: a@example.org", "x\r\nBcc: a@example.org"]
)
def test_a_line_break_in_the_subject_is_refused(subject):
    with pytest.raises(ValueError):
        email_message("lab@example.org", "owner@example.org", subject, "b")


@pytest.mark.parametrize(
    "address",
    [
        "a@example.org\nBcc: c@example.org",
        "-oi@example.org",
        "a b@example.org",
        "a@example.org, c@example.org",
        "<a@example.org>",
        "",
        "no-at-sign",
    ],
)
def test_malformed_addresses_are_refused(address):
    with pytest.raises(ValueError):
        email_message("lab@example.org", address, "s", "b")


def test_long_lines_and_non_ascii_survive_in_8bit():
    text = "é" * 1000
    raw = email_message("a@example.org", "b@example.org", "s", text).as_bytes()
    assert max(len(line) for line in raw.split(b"\n")) <= 998
    assert (
        "".join(message_from_bytes(raw, policy=policy.default).get_content().split())
        == text
    )


# ---- slugs ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Hello, World!", "hello-world"),
        ("../../etc/passwd", "etc-passwd"),
        ("  ", ""),
        ("###", ""),
        ("a" * 100, "a" * 60),
        ("Ünï", "n"),
        ("a-" * 40, "a-" * 29 + "a"),
    ],
)
def test_slug_table(raw, expected):
    assert slug(raw) == expected


@given(text=st.text(max_size=200))
@settings(max_examples=300, deadline=None)
def test_slug_is_always_a_safe_file_name_part(text):
    assert re.fullmatch(r"[a-z0-9-]{0,60}", slug(text))
    assert not slug(text).startswith("-") and not slug(text).endswith("-")


# ---- misuse --------------------------------------------------------------------------------


def test_unknown_medium_and_non_strings_are_refused():
    with pytest.raises(ValueError, match="unknown medium"):
        show("x", "pdf")
    with pytest.raises(TypeError):
        show(b"x", "text")
    with pytest.raises(TypeError):
        show(None, "html_text")


# ---- review WP10: the notebook section as a markdown reader renders it -------------------

block_tricks = st.lists(
    st.sampled_from(
        [
            "```",
            "~~~",
            "    code",
            "===",
            "---",
            "## Professor's decision",
            "> >",
            "<div>",
            "[x]: http://e",
            "| a | b |",
            "1. item",
            "x",
            "",
            "\\",
            "\u2028",
            "&lt;b&gt;",
            "<!-- c -->",
            "*",
            "<http://e>",
        ]
    ),
    max_size=8,
).map("\n".join)


@given(text=nasty | block_tricks)
@settings(max_examples=300, deadline=None)
def test_a_rendered_notebook_page_has_only_the_labs_headings_and_no_html_or_link(text):
    # CommonMark is what VS Code's preview implements; a lab section follows the quote
    # after a single newline, the closest a caller can put it.
    from markdown_it import MarkdownIt

    page = show(text, "notebook", heading="Positions") + "\n## Lab decision\n"
    tokens = MarkdownIt("commonmark").parse(page)
    headings = [
        tokens[i + 1].content
        for i, t in enumerate(tokens)
        if t.type == "heading_open" and t.level == 0
    ]
    assert headings == ["Positions", "Lab decision"]
    flat = [c.type for t in tokens for c in [t, *(t.children or [])]]
    assert not {"html_block", "html_inline", "link_open", "image"} & set(flat)
