"""Geometry shared by the structural DOCX and rendered PDF paper audits."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any

# Same custom extent as the format-spec schema and DOCX page writer.
MIN_MM, MAX_MM = 0.009, 558.8
PDF_TOLERANCE_PT = 2.0
_TWIPS_PER_MM = Fraction(7200, 127)
_NAMED_MM = {
    "a4": (210.0, 297.0),
    "letter": (215.9, 279.4),
    "legal": (215.9, 355.6),
}


def _twips(mm: float) -> int:
    # Match the writer's nearest-twip quantization, without a double-round.
    return int(Fraction(str(mm)) * _TWIPS_PER_MM + Fraction(1, 2))


def mm_from_twips(value: int) -> float:
    return float(value / _TWIPS_PER_MM)


def _points(mm: float) -> float:
    return mm * 72 / 25.4


def docx_geometry_is_observable(pair: tuple[int, int]) -> bool:
    return all(0 < edge <= _twips(MAX_MM) for edge in pair)


def observed_pdf_dimensions(width: Any, height: Any) -> tuple[float, float] | None:
    limit = _points(MAX_MM) + PDF_TOLERANCE_PT
    if not all(type(edge) in (int, float) and 0 < edge <= limit for edge in (width, height)):
        return None
    return float(width), float(height)


@dataclass(frozen=True)
class PaperSize:
    pair_mm: tuple[float, float]
    orientation: str | None
    name: str | None

    @property
    def ordered_mm(self) -> tuple[float, float]:
        width, height = self.pair_mm
        # An explicit orientation reorders dimensions just as the DOCX writer does.
        if ((self.orientation == "portrait" and width > height)
                or (self.orientation == "landscape" and width < height)):
            return height, width
        return width, height

    @property
    def expected_twips(self) -> tuple[int, int]:
        width, height = self.ordered_mm
        return _twips(width), _twips(height)

    @property
    def expected_pt(self) -> tuple[float, float]:
        width, height = self.ordered_mm
        return _points(width), _points(height)

    @property
    def named_portrait_pt(self) -> tuple[float, float]:
        width, height = self.pair_mm
        return round(_points(width), 2), round(_points(height), 2)

    def matches_docx(self, actual_twips: tuple[int, int]) -> bool:
        if self.name is None:
            return actual_twips == self.expected_twips
        # Preserve the established A4 structural tolerance for named sizes.
        return all(abs(mm_from_twips(a) - b) < 1
                   for a, b in zip(actual_twips, self.ordered_mm, strict=True))

    def matches_pdf(self, actual_pt: tuple[float, float]) -> bool:
        if self.name is None:
            candidates = (self.expected_pt,)
        else:
            # The existing named-size PDF check accepts either rotation; its
            # separate orientation check still enforces any explicit policy.
            width, height = self.named_portrait_pt
            candidates = ((width, height), (height, width))
        return any(all(abs(a - b) <= PDF_TOLERANCE_PT
                       for a, b in zip(actual_pt, pair, strict=True))
                   for pair in candidates)


def parse_paper_size(size: Any, orientation: Any = None) -> PaperSize:
    if orientation is not None and orientation not in ("portrait", "landscape"):
        raise ValueError("paper size requires a recognized explicit orientation")
    if isinstance(size, str):
        name = size.strip().casefold().replace(" ", "")
        if name not in _NAMED_MM:
            raise ValueError("unrecognized named paper size")
        return PaperSize(_NAMED_MM[name], orientation, name)
    if not isinstance(size, list) or len(size) != 2 or any(
        type(edge) not in (int, float) or not MIN_MM <= edge <= MAX_MM for edge in size
    ):
        raise ValueError("custom paper size must be two finite width/height numbers in the supported millimetre range")
    return PaperSize((float(size[0]), float(size[1])), orientation, None)
