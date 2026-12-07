"""Hardcoded BYU-Pathway 2027-2029 academic block schedule for term reports."""

from dataclasses import dataclass
import datetime
import re
from typing import Optional, Tuple


BLOCK_ID_RE = re.compile(
    r"^\s*(\d{4})\s*[_ -]*\s*(?:term|block)\s*[_ -]*\s*([1-6])\s*$",
    re.IGNORECASE,
)


def previous_term(year: int, term: int) -> Tuple[int, int]:
    """Return the (year, term) immediately preceding (year, term)."""
    if not 1 <= term <= 6:
        raise ValueError(f"Term must be between 1 and 6, got {term}.")
    if term == 1:
        return (year - 1, 6)
    return (year, term - 1)


def format_block_id(year: int, term: int) -> str:
    """Return canonical storage/report identifier, e.g. '2027_Term1'."""
    if not 1 <= term <= 6:
        raise ValueError(f"Term must be between 1 and 6, got {term}.")
    return f"{year}_Term{term}"


def parse_block_id(value: str) -> Tuple[int, int]:
    """Parse strings like '2026_Term6' or '2026 Term 6' into (year, term)."""
    match = BLOCK_ID_RE.match(str(value or ""))
    if not match:
        raise ValueError(
            f"Invalid block/term label '{value}'. Expected format like '2026_Term6' or '2026 Term 6'."
        )
    return (int(match.group(1)), int(match.group(2)))


def format_block_label(value) -> str:
    """Format a block id string or (year, term) tuple as '2026 Block 6'."""
    if isinstance(value, tuple) and len(value) == 2:
        year, term = int(value[0]), int(value[1])
    else:
        year, term = parse_block_id(str(value))
    return f"{year} Block {term}"


def normalize_block_id(value: str) -> str:
    """Normalize any accepted block label to canonical 'YYYY_TermN'."""
    year, term = parse_block_id(value)
    return format_block_id(year, term)


def block_sort_key(block_name: str) -> Optional[Tuple[int, int]]:
    """Return (year, term) sort key for valid canonical block folder names, else None."""
    match = re.fullmatch(r"(\d{4})_Term([1-6])", str(block_name or ""))
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)))


@dataclass(frozen=True)
class TermBlock:
    year: int
    term: int
    start_date: datetime.date

    @property
    def block_id(self) -> str:
        return format_block_id(self.year, self.term)

    @property
    def display_label(self) -> str:
        return f"{self.year} Block {self.term}"

    @property
    def previous_year_term(self) -> Tuple[int, int]:
        return previous_term(self.year, self.term)

    @property
    def previous_block_id(self) -> str:
        prev_year, prev_term = self.previous_year_term
        return format_block_id(prev_year, prev_term)

    @property
    def previous_display_label(self) -> str:
        prev_year, prev_term = self.previous_year_term
        return f"{prev_year} Block {prev_term}"

    @property
    def week1_end_date(self) -> datetime.date:
        return self.start_date + datetime.timedelta(days=6)

    def contains_week1(self, day: datetime.date) -> bool:
        return self.start_date <= day <= self.week1_end_date


# Confirmed BYU-Pathway block start Mondays (2027-2029).
BLOCK_SCHEDULE = (
    # 2027
    TermBlock(2027, 1, datetime.date(2027, 1, 4)),
    TermBlock(2027, 2, datetime.date(2027, 3, 1)),
    TermBlock(2027, 3, datetime.date(2027, 5, 3)),
    TermBlock(2027, 4, datetime.date(2027, 6, 28)),
    TermBlock(2027, 5, datetime.date(2027, 8, 30)),
    TermBlock(2027, 6, datetime.date(2027, 10, 25)),
    # 2028
    TermBlock(2028, 1, datetime.date(2028, 1, 3)),
    TermBlock(2028, 2, datetime.date(2028, 2, 28)),
    TermBlock(2028, 3, datetime.date(2028, 5, 8)),
    TermBlock(2028, 4, datetime.date(2028, 6, 26)),
    TermBlock(2028, 5, datetime.date(2028, 9, 4)),
    TermBlock(2028, 6, datetime.date(2028, 10, 30)),
    # 2029
    TermBlock(2029, 1, datetime.date(2029, 1, 8)),
    TermBlock(2029, 2, datetime.date(2029, 2, 26)),
    TermBlock(2029, 3, datetime.date(2029, 5, 7)),
    TermBlock(2029, 4, datetime.date(2029, 6, 25)),
    TermBlock(2029, 5, datetime.date(2029, 9, 3)),
    TermBlock(2029, 6, datetime.date(2029, 10, 29)),
)


def active_block_for_week1(day: Optional[datetime.date] = None) -> Optional[TermBlock]:
    """Return the scheduled TermBlock if `day` falls within its Week 1 (Mon-Sun), else None."""
    target = day or datetime.date.today()
    for block in BLOCK_SCHEDULE:
        if block.contains_week1(target):
            return block
    return None


def get_block(year: int, term: int) -> Optional[TermBlock]:
    """Look up a scheduled TermBlock by (year, term)."""
    for block in BLOCK_SCHEDULE:
        if block.year == year and block.term == term:
            return block
    return None
