"""Read original forum documents; extract source tables, never statement cells."""

import html
import json
import re
from functools import lru_cache
from html.parser import HTMLParser
from importlib.resources import files

from ..verification import digest


def load(topic):
    doc = json.loads(
        files(__package__).joinpath("inputs", "settlement-posts", str(topic) + ".json").read_text()
    )
    proof = {k: v for k, v in doc.items() if k != "content_sha256"}
    if doc["topic_id"] != topic or digest(proof) != doc["content_sha256"]:
        raise ValueError("Official settlement document scope/hash differs")
    return doc


def text(cooked):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", cooked)).split())


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.heading = self.prime = ""
        self.tables = []
        self.table = self.row = self.cell = None
        self.caption = None
        self.caption_tag = None

    def handle_starttag(self, tag, attrs):
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6", "p"} and self.table is None:
            self.caption, self.caption_tag = [], tag
        if tag == "table":
            self.table = dict(heading=self.heading, prime=self.prime, rows=[])
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.caption is not None:
            self.caption.append(data)
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table["rows"].append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None
        if tag == self.caption_tag and self.caption is not None:
            caption = " ".join("".join(self.caption).split())
            if tag.startswith("h"):
                self.heading = caption
            if caption in {"Spark", "Grove", "Skybase", "Obex", "Osero", "Keel"}:
                self.prime = caption.lower()
            self.caption = self.caption_tag = None


def tables(topic, post=1):
    source = load(topic)
    selected = [p for p in source["posts"] if p["post_number"] == post]
    if len(selected) != 1:
        raise ValueError("Official source post is not unique")
    parser = Tables()
    parser.feed(selected[0]["cooked"])
    return parser.tables, source["content_sha256"]


@lru_cache(maxsize=72)
def own_demand(prime, month):
    """The posted month entitlement; corrections in the same post are separate."""
    from datetime import date
    from decimal import Decimal

    title_month = date.fromisoformat(month + "-01").strftime("%B %Y")
    matches = []
    for path in files(__package__).joinpath("inputs", "settlement-posts").iterdir():
        if not path.name.endswith(".json"):
            continue
        source = load(int(path.name[:-5]))
        if (
            not re.search(r"MSC\s*#\d+", source["title"], re.I)
            or "Reconciliation" in source["title"]
        ):
            continue
        for post in source["posts"]:
            body = text(post["cooked"])
            scope = re.search(
                rf"\b{re.escape(prime)} Settlement for {re.escape(title_month)}\b(.*?)(?=\b{re.escape(prime)} Settlement\s+(?:Mint|Send)\b)",
                body,
                re.I,
            )
            if not scope:
                continue
            values = re.findall(
                r"Demand Side Total\s*:?\s*([\d,]+(?:\.\d+)?)\s*USDS", scope[1], re.I
            )
            if len(values) != 1:
                raise ValueError("Posted own-month demand is ambiguous")
            matches.append(
                dict(
                    value=str(Decimal(values[0].replace(",", ""))),
                    source=source["url"] + "/" + str(post["post_number"]),
                    source_hash=source["content_sha256"],
                )
            )
    if len({r["value"] for r in matches}) > 1:
        raise ValueError("Competing posted entitlements need execution-based selection")
    return matches[-1] if matches else None
