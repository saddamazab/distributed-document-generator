"""Strict job boundary and one-page PDF layout for fictional plan estimates."""

from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
import re

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

SAMPLE = {
    "quote": "EX-4712",
    "revision": 1,
    "start": "2027-01-01",
    "base_count": 48,
    "plus_count": 12,
    "base_minor": 132500,
    "plus_minor": 188000,
}


class InvalidJob(ValueError):
    pass


def _unique_object(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise InvalidJob("duplicate-field")
    return fields


@dataclass(frozen=True)
class Estimate:
    quote: str
    revision: int
    start: str
    base_count: int
    plus_count: int
    base_minor: int
    plus_minor: int

    @classmethod
    def parse(cls, raw: bytes):
        if len(raw) > 4096:
            raise InvalidJob("oversized")
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        except InvalidJob:
            raise
        except (ValueError, RecursionError) as exc:
            raise InvalidJob("bad-json") from exc
        if type(data) is not dict or data.keys() != SAMPLE.keys():
            raise InvalidJob("unexpected-fields")
        if type(data["quote"]) is not str or not re.fullmatch(r"EX-[0-9]{4,8}", data["quote"]):
            raise InvalidJob("bad-reference")
        try:
            if date.fromisoformat(data["start"]).isoformat() != data["start"]:
                raise InvalidJob("bad-date")
        except (TypeError, ValueError) as exc:
            raise InvalidJob("bad-date") from exc
        for name, low, high in [
            ("revision", 1, 999), ("base_count", 0, 5000), ("plus_count", 0, 5000),
            ("base_minor", 1, 10_000_000), ("plus_minor", 1, 10_000_000),
        ]:
            if type(data[name]) is not int or not low <= data[name] <= high:
                raise InvalidJob("bad-" + name)
        if data["base_count"] + data["plus_count"] == 0:
            raise InvalidJob("empty-estimate")
        return cls(**data)

    @property
    def key(self):
        return f"{self.quote}-v{self.revision}"

    @property
    def fingerprint(self):
        content = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return sha256(content.encode()).hexdigest()

    @property
    def total(self):
        return self.base_count * self.base_minor + self.plus_count * self.plus_minor


def price(minor: int) -> str:
    return f"{minor // 100:,}.{minor % 100:02}"


def render(job: Estimate) -> bytes:
    output = BytesIO()
    width, height = A4
    pdf = Canvas(output, pagesize=A4, invariant=1)
    pdf.setTitle("Team cover estimate | " + job.key)
    pdf.setAuthor("Document worker simulation")
    navy, mint, teal = "#102F44", "#9AE7CE", "#086558"
    ink, gray, pale = "#14374E", "#496675", "#EAF6F2"
    white = "#FFFFFF"
    left, right = 44, width - 44

    def box(x, top, w, h, color):
        pdf.setFillColor(HexColor(color))
        pdf.rect(x, height - top - h, w, h, stroke=0, fill=1)

    def text(x, top, label, size=11, color=ink, bold=False, align="left"):
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        pdf.setFillColor(HexColor(color))
        draw = pdf.drawRightString if align == "right" else pdf.drawString
        draw(x, height - top, label)

    box(0, 0, width, 202, navy)
    # A simple stack of pages. All page text is selectable.
    for index in range(3):
        box(left + index * 4, 34 - index * 4, 20, 4, mint)
    text(85, 36, "BENEFIT STUDIO", 10, white, True)
    text(right, 36, "SYNTHETIC EXAMPLE", 9, mint, True, "right")
    text(left, 105, "Team cover estimate", 34, white, True)
    text(left, 140, "Annual cost for two benefit plans", 14, mint)
    text(left, 177, "REFERENCE   /   " + job.quote, 10, white, True)
    text(right, 177, f"REVISION  {job.revision:02}", 10, white, True, "right")

    text(left, 248, "START DATE", 9, gray, True)
    text(left, 273, job.start, 16, ink, True)
    text(228, 248, "MEMBERS", 9, gray, True)
    text(228, 273, f"{job.base_count + job.plus_count:,}", 16, ink, True)
    text(403, 248, "CURRENCY", 9, gray, True)
    text(403, 273, "SAR", 16, ink, True)

    text(left, 340, "Annual premium by plan", 18, ink, True)
    cols = (left, 216, 366, right)
    for x, item in zip(cols, ("PLAN", "MEMBERS", "PER MEMBER", "SUBTOTAL")):
        text(x, 381, item, 9, gray, True, "left" if x == left else "right")
    for pos, (plan, count, rate) in enumerate([
        ("Core", job.base_count, job.base_minor),
        ("Plus", job.plus_count, job.plus_minor),
    ]):
        y = 393 + pos * 53
        box(left, y, right - left, 1, "#CADBD9")
        text(left, y + 32, plan, 12, ink, True)
        for x, value in zip(cols[1:], (f"{count:,}", price(rate), price(rate * count))):
            text(x, y + 32, value, 12, ink, False, "right")

    box(left, 504, right - left, 82, pale)
    box(left, 504, 4, 82, teal)
    text(left + 18, 550, "Annual total", 14, teal, True)
    text(right - 18, 553, f"SAR {price(job.total)}", 22, teal, True, "right")
    text(left, 646, "How to read this estimate", 13, ink, True)
    text(left, 674, "Each subtotal is the member count multiplied by the annual rate for that plan.", 11, gray)
    text(left, 695, "The figures are fictional. This document provides no insurance coverage.", 11, gray)
    box(left, 759, right - left, 1, "#CADBD9")
    text(left, 788, "DOCUMENT WORKER   /   " + job.key, 9, gray, True)
    text(right, 788, "1  /  1", 9, gray, True, "right")
    pdf.showPage()
    pdf.save()
    return output.getvalue()
