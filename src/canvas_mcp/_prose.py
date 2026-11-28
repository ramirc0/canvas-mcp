"""Turn the HTML that Canvas stores into plain text a reader can follow."""

import re
from html.parser import HTMLParser

BLOCKS = {"p", "div", "br", "tr", "table", "blockquote", "pre", "section", "hr"} | {
    f"h{level}" for level in range(1, 7)
}


class Reader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.links: list[str | None] = []
        self.depth = 0
        self.hidden = 0

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag in ("script", "style"):
            self.hidden += 1
        elif tag == "a":
            self.links.append(attributes.get("href"))
        elif tag in ("ul", "ol"):
            self.depth += 1
        elif tag == "li":
            self.parts.append("\n" + "  " * max(self.depth - 1, 0) + "- ")
        elif tag in ("td", "th"):
            self.parts.append(" | ")
        elif tag == "img" and attributes.get("alt"):
            self.parts.append(f"[image: {attributes['alt']}]")
        elif tag in BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(self.hidden - 1, 0)
        elif tag == "a" and self.links:
            link = self.links.pop()
            if link:
                self.parts.append(f" ({link})")
        elif tag in ("ul", "ol"):
            self.depth = max(self.depth - 1, 0)
            self.parts.append("\n")
        elif tag in BLOCKS and tag != "tr":
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(re.sub(r"\s+", " ", data))


def tidy(line: str) -> str:
    text = re.sub(r" {2,}", " ", line.strip()).removeprefix("| ")
    indent = len(line) - len(line.lstrip(" ")) if text.startswith("- ") else 0
    return " " * indent + text


def prose(html: str | None) -> str:
    """Return `html` as text: links as `text (href)`, table rows as `a | b`."""
    reader = Reader()
    reader.feed(html or "")
    reader.close()
    lines = [tidy(line) for line in "".join(reader.parts).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def excerpt(text: str, offset: int, limit: int) -> tuple[str, int]:
    """Return `limit` characters from `offset` and how many are left after."""
    return text[offset : offset + limit], max(len(text) - offset - limit, 0)
