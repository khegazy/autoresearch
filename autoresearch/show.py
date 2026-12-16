r"""R-SHOW: the one rule for showing agent-written text to a human (interface spec Section 7).

Agent text is every string an agent supplied, directly or through a record. It reaches the
professor, the owner or the stand-in only through :func:`show`, which first makes the text
display the way its bytes read, then escapes it for one medium:

``html_text``
    A field or note on a console page: HTML-escaped, nothing else.
``html_markdown``
    A body on a console page: CommonMark with raw HTML, links, link definitions, autolinks,
    images, headings and character references (``&amp;``, ``&#x202E;``) turned off. A link or an image is shown as the text the agent typed,
    with its full URL, and is never live; a heading is shown as text, so agent text cannot
    pass for a section the lab wrote (added to the spec's console rule).
``notebook``
    A body section of a notebook file: every line is a quoted block (``> ``), under a
    heading the lab writes, so agent text cannot pass for a lab section. ``\\``, ``<`` and
    ``[`` are backslash-escaped, so there is no raw HTML, no link and no image.
``slack`` and ``slack_code``
    A Slack message: ``&``, ``<`` and ``>`` become entities. ``slack_code`` puts each line
    in a code span, the fallback for a webhook that parses text anyway.
``text``
    Plain text for a terminal or an email body: nothing is escaped, and the control
    characters of the first step are already gone.

Sources: the console rules, Slack and email lines of Section 7 and its attack list; Slack,
"Formatting message text", Escaping text (https://docs.slack.dev/messaging/formatting-message-text/,
read 2026-12-13): "Slack uses &, <, and > as control characters"; CommonMark 0.31.2, Sec. 2.4
(backslash escapes: any ASCII punctuation character may be escaped) and Sec. 5.1 (a block
quote ends at the first line that does not continue it).
"""

import html
import re
import unicodedata
from email.message import EmailMessage

from markdown_it import MarkdownIt

# Content-Security-Policy of every console response (Section 7, "Console pages").
CONSOLE_CSP = (
    "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'"
)

# Shown as <U+XXXX>: format characters (Cf: bidirectional overrides U+202A to U+202E and
# U+2066 to U+2069, zero-width characters), which Section 7 names. Added by this module:
# unpaired surrogates (Cs; they cannot be written as UTF-8) and the line and paragraph
# separators U+2028 and U+2029 (Zl, Zp; an editor ends the line there, which would end a
# quoted block).
_SHOWN = {"Cf", "Cs", "Zl", "Zp"}
_MAX_BODY_LINE = (
    200  # characters; 4 bytes each, so a line stays under RFC 5322's 998 octets
)
# ``entity`` too: CommonMark 0.31.2 Sec. 2.5 decodes ``&#x202E;`` to the character itself, after the first step of
# ``show`` has run, so a reference would put a raw format character on the page. Turned off, it shows as typed.
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).disable(
    ["link", "image", "autolink", "reference", "heading", "lheading", "entity"]
)


def show(text: str, medium: str, *, heading: str | None = None) -> str:
    """Render agent text for one medium (interface spec Section 7, R-SHOW).

    Parameters
    ----------
    text : str
        Agent-written text.
    medium : str
        One of ``html_text``, ``html_markdown``, ``notebook``, ``slack``, ``slack_code``,
        ``text`` (module docstring).
    heading : str, optional
        Only for ``notebook``: the lab-written heading placed above the quoted block, as
        ``## <heading>``. It must be one line.

    Returns
    -------
    str
        The text with every format character shown as ``<U+XXXX>`` (and the other
        characters of :data:`_SHOWN`), every C0 and C1 control character removed except
        newline and tab (this removes every escape sequence, and carriage returns), then
        escaped for ``medium``.

    Raises
    ------
    TypeError
        If ``text`` is not a string.
    ValueError
        For an unknown ``medium``, or a ``heading`` that is not a single line or is given
        for another medium.
    """
    if not isinstance(text, str):
        raise TypeError(f"agent text must be a string, got {type(text).__name__}")
    if heading is not None and (
        medium != "notebook" or "\n" in heading or "\r" in heading
    ):
        raise ValueError("heading is one line and only for the notebook medium")
    text = "".join(
        f"<U+{ord(c):04X}>"
        if (kind := unicodedata.category(c)) in _SHOWN
        else ("" if kind == "Cc" and c not in "\n\t" else c)
        for c in text
    )
    if medium == "html_text":
        return html.escape(text, quote=True)
    if medium == "html_markdown":
        return _MARKDOWN.render(text)
    if medium == "notebook":
        escaped = re.sub(r"([\\<\[])", r"\\\1", text)
        quoted = "\n".join(f"> {line}".rstrip() for line in escaped.split("\n"))
        return quoted if heading is None else f"## {heading}\n\n{quoted}"
    if medium in ("slack", "slack_code"):
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        if medium == "slack_code":
            # A code span cannot hold a backtick: use the look-alike U+02CB.
            text = "\n".join(
                f"`{line.replace('`', chr(0x2CB))}`" if line else ""
                for line in text.split("\n")
            )
        return text
    if medium == "text":
        return text
    raise ValueError(f"unknown medium {medium!r}")


def slug(text: str) -> str:
    """Return a file-name slug of agent text: lower case ``[a-z0-9-]``, at most 60 characters.

    Interface spec Section 7, "File names". An empty result means nothing was left; the
    caller then names the file by its id alone.

    Parameters
    ----------
    text : str
        Agent text.

    Returns
    -------
    str
        Runs of other characters become one ``-``; leading and trailing ``-`` are removed.
    """
    return re.sub(r"[^a-z0-9]+", "-", text.lower())[:60].strip("-")


def slack_payload(text: str) -> dict[str, object]:
    """Build the webhook payload of one Slack message (Section 7, "Slack").

    Top-level ``text`` only, with ``parse: none``, both unfurl switches off, no
    ``link_names`` and no blocks, so a bare URL or a plain ``@here`` is neither a link nor
    a mention, if the webhook honours these fields. Slack's pages do not say that incoming
    webhooks do (docs.slack.dev, "Sending messages using incoming webhooks", read
    2026-12-13, lists only ``text`` and ``blocks``), which is why the ``slack_code`` medium
    of :func:`show` exists.

    Parameters
    ----------
    text : str
        The message: lab-written lines in which every agent string has passed :func:`show`
        with the medium ``slack`` or ``slack_code``.

    Returns
    -------
    dict
        The JSON object to post.
    """
    return {"text": text, "parse": "none", "unfurl_links": False, "unfurl_media": False}


def email_message(sender: str, owner: str, subject: str, body: str) -> EmailMessage:
    """Build one plain-text email with only the lab's header lines (Section 7, "Email").

    Parameters
    ----------
    sender, owner : str
        The ``From`` and ``To`` addresses; ``owner`` is the site file's ``mail.owner``.
    subject : str
        The fixed subject, ``[<lab name>] <event name>`` or ``[<lab name>] <n> events``.
    body : str
        Text whose agent strings have passed :func:`show` with the medium ``text``.

    Returns
    -------
    email.message.EmailMessage
        Headers ``From``, ``To``, ``Subject``, ``MIME-Version: 1.0``,
        ``Content-Type: text/plain; charset="utf-8"`` and
        ``Content-Transfer-Encoding: 8bit`` and no others. Body lines are cut at 200
        characters (RFC 5322 Sec. 2.1.1: at most 998 octets per line; RFC 2045 Sec. 2.8 and
        6.2: 8bit lines are short).

    Raises
    ------
    ValueError
        If an address is not a plain ``name@host`` address, or the subject holds a line
        break (the ``email`` package refuses a header value with one).
    """
    for address in (sender, owner):
        if not re.fullmatch(
            r"[A-Za-z0-9_+][A-Za-z0-9._+%-]*@[A-Za-z0-9][A-Za-z0-9.-]*", address
        ):
            raise ValueError(f"not a plain mail address: {address!r}")
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, owner, subject
    lines = (
        line[i : i + _MAX_BODY_LINE]
        for line in body.replace("\r", "").split("\n")
        for i in range(0, max(len(line), 1), _MAX_BODY_LINE)
    )
    message.set_content("\n".join(lines) + "\n", charset="utf-8", cte="8bit")
    return message
