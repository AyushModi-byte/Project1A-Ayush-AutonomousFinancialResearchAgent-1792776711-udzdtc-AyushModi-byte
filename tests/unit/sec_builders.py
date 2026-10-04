"""Tiny HTML builders for the SEC parser tests.

Each helper produces the markup pattern one real filing used (the docstrings say which), so a test
can isolate one variance at a time instead of depending on a 2 MB document to show it.
"""

from __future__ import annotations

from tools.sec_html import ParsedDocument, html_to_document

BOLD = "font-weight:700"
ITALIC = "font-style:italic"


def p(text: str) -> str:
    """A plain paragraph: ``<div>``, no emphasis."""
    return f"<div>{text}</div>"


def strong(text: str) -> str:
    """A fully emphasised paragraph: how TSLA, AAPL, NVDA and PLTR print Item and risk headlines."""
    return f'<div><span style="{BOLD}">{text}</span></div>'


def italic(text: str) -> str:
    """A fully italic paragraph."""
    return f'<div><span style="{ITALIC}">{text}</span></div>'


def lead_in(headline: str, body: str) -> str:
    """A bold opening sentence inside an ordinary paragraph: how MSFT prints some risk headlines."""
    return f'<div><span style="{BOLD}">{headline}</span> {body}</div>'


def row(*cells: str) -> str:
    """A table row, as a table of contents prints ``Item 1A. | Risk Factors | 12``."""
    cols = "".join(f"<td>{cell}</td>" for cell in cells)
    return f"<table><tr>{cols}</tr></table>"


def build(*parts: str) -> ParsedDocument:
    """Parse ``parts`` concatenated into one document."""
    return html_to_document("<html><body>" + "".join(parts) + "</body></html>")


#: A paragraph long enough that a section made of a few of them has a clearly larger span than a
#: table-of-contents row, which is what the longest-span rule keys on.
FILLER = "Narrative text describing the matter at some length. " * 4


def filler(count: int = 3) -> str:
    """``count`` plain paragraphs of body text."""
    return "".join(p(f"{FILLER}{i}") for i in range(count))


def ten_k_toc() -> str:
    """A table of contents whose every row carries an Item title, which is the hard case."""
    return (
        row("Item 1.", "Business", "3")
        + row("Item 1A.", "Risk Factors", "10")
        + row("Item 7.", "Management's Discussion and Analysis", "30")
        + row("Item 8.", "Financial Statements and Supplementary Data", "45")
    )
