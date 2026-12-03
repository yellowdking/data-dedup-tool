"""Helper patterns, path utilities, and built-in rule handlers for `parser.py`.

All rules are purely structural and all terminology is strictly neutral.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Callable, Sequence

from .normalizer import (
    NON_SEGMENT_TOKENS,
    is_false_positive,
    is_plausible_six_digit_date,
    normalize_serial_number,
    split_known_extension,
)

# Generic directory names skipped when climbing ancestor folders during Stage 3 fallback.
GENERIC_DIR_NAMES: frozenset[str] = frozenset(
    {
        "video",
        "videos",
        "media",
        "movie",
        "movies",
        "data",
        "files",
        "downloads",
        "download",
        "new folder",
        "新建文件夹",
        "bdmv",
        "stream",
        "video_ts",
        "audio_ts",
        "cd1",
        "cd2",
        "cd3",
        "cd4",
        "part1",
        "part2",
        "part3",
        "disc1",
        "disc2",
        "disk1",
        "disk2",
        "sub",
        "subs",
        "subtitle",
        "subtitles",
        "中字",
        "中文字幕",
        "字幕",
        "4k",
        "8k",
        "2k",
        "vr",
        "hd",
        "fhd",
        "uhd",
        "qhd",
        "sd",
        "4320p",
        "2160p",
        "1440p",
        "1080p",
        "720p",
        "480p",
        "tmp",
        "temp",
        "backup",
        "sample",
        "trailer",
        "extras",
        "bonus",
    }
)
_RE_GENERIC_PART_DIR = re.compile(r"^(?:cd|part|pt|disc|disk)[-_ ]?\d{1,2}$", re.IGNORECASE)

# Tokens allowed as the leading segment of a 3-segment code (e.g. `VIP-A-001`, `TOP-A-001`).
_ALLOWED_THREE_SEG_LEAD: frozenset[str] = frozenset(
    {"VIP", "TOP", "NO", "RANK", "PAGE", "ITEM", "NEW", "RAW", "SUB", "TEST"}
)

# Glued ASCII letter suffixes allowed immediately after a numeric serial without separator.
_RE_GLUED_ALPHA_TAIL = re.compile(r"^[A-Za-z]+")
_ALLOWED_GLUED_SINGLE_LETTERS: frozenset[str] = frozenset({"A", "B", "C", "D", "E", "F", "U", "R"})
_ALLOWED_GLUED_MULTI_TOKENS: frozenset[str] = frozenset(
    {
        "UC",
        "CH",
        "CHS",
        "CHT",
        "UNC",
        "CD",
        "PT",
        "PART",
        "DISC",
        "DISK",
        "HD",
        "FHD",
        "UHD",
        "SD",
        "VR",
        "SUB",
        "SUBS",
        "RAW",
        "FULL",
        "LEAK",
        "PL",
        "PS",
        "HHB",
        "SO",
        "RE",
    }
)
RESOLUTION_TAGS: frozenset[str] = frozenset({"8K", "4K", "FHD", "HD"})
_RE_SLASH_DATE = re.compile(r"(?<![A-Za-z0-9])(?:19|20)\d{2}/\d{1,2}/\d{1,2}(?![A-Za-z0-9])")


def is_generic_dir_name(name: str) -> bool:
    """Return True if a directory name is a generic container/quality/part folder."""
    low = name.strip().lower()
    if not low:
        return True
    return low in GENERIC_DIR_NAMES or bool(_RE_GENERIC_PART_DIR.match(low))


def has_invalid_alnum_tail(cleaned: str, end_pos: int) -> bool:
    """Return True if match ends right before glued ASCII letters that are not known tag/part suffixes."""
    tail_slice = cleaned[end_pos:]
    if not tail_slice:
        return False
    m_tail = _RE_GLUED_ALPHA_TAIL.match(tail_slice)
    if not m_tail:
        return False
    tok = m_tail.group(0).upper()
    if len(tok) == 1:
        if tok not in _ALLOWED_GLUED_SINGLE_LETTERS:
            return True
        if len(tail_slice) > 1 and tail_slice[1].isdigit():
            return True
        return False
    return tok not in _ALLOWED_GLUED_MULTI_TOKENS


@dataclass
class CandidateMatch:
    start: int
    end: int
    canonical_code: str
    prefix: str
    number: str
    raw_code: str
    rule_id: str
    confidence: float


# Composite prefix pattern (supports -, _, ., space, #, and No. separators).
_RE_COMPOSITE_FC2 = re.compile(
    r"(?<![A-Za-z0-9])FC2(?:[-_.\s#]*PPV)?[-_.\s]*(?:(?:No\.?|#)[-_.\s]*)?(\d{5,7})(?![0-9])",
    re.IGNORECASE,
)

# Three-segment & structured composite patterns (purely structural).
_RE_THREE_SEG_NUM = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{4,10})[-_\s]*(\d{4})[-_\s]+(\d{3,4})(?![0-9])"
)
_RE_ALPHA_FOUR_DIGIT_SUB = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]\d{4})[-_\s]*([A-Za-z]{2,4}\d{3,6})(?![0-9])"
)
_RE_THREE_SEG_ALPHA = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,4})([-_])([A-Za-z]{1,2})\2(\d{2,5})(?![0-9])"
)
_RE_ALPHA_SUB_PREFIX = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,5})([-_])([A-Za-z]\d{2,4})(?![A-Za-z0-9])"
)

# Bare six-digit date-indexed pattern (e.g. 010124-001, 010124_001).
_RE_DATE_INDEXED = re.compile(
    r"(?<![A-Za-z0-9])(\d{6})([-_])(\d{2,3})(?![0-9])"
)

# Number+Letter series prefixes with explicit separator (2-4 leading digits + 2-6 letters).
_RE_NUM_ALPHA_SEP = re.compile(
    r"(?<![A-Za-z0-9])(\d{2,4})([A-Za-z]{2,6})[-_\s]+(\d{2,5})(?![0-9])"
)

# Raw compact platform IDs (explicit prefix markers like h_1133 / n_1428 / 4k2_, or zero-padded digits).
_RE_RAW_COMPACT_EXPLICIT = re.compile(
    r"(?<![A-Za-z0-9])(?:[hn]_\d{2,4}|4k2_?)([A-Za-z]{2,6})(\d{3,5})(?:pl|ps|hhb|so|re|r)?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_RE_RAW_COMPACT_ZERO_PADDED = re.compile(
    r"(?<![A-Za-z0-9])(\d{1,3})?([A-Za-z]{2,6})(0\d{3,4})(pl|ps|hhb|so|re|r)?(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# Compact Number+Letter series without separator (e.g. 300ABC123, 200ABC001, 1000PRO1234).
_RE_NUM_ALPHA_COMPACT = re.compile(
    r"(?<![A-Za-z0-9])(\d{2,4})([A-Za-z]{2,6})(\d{3,4})(?![0-9])"
)

# Mixed letter-number prefixes with separator (e.g. A28-123, B2M-001, NO1-001).
_RE_MIXED_ALNUM = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{1,11})[-_](\d{2,5})(?![0-9])"
)

# Standard separated alphanumeric codes (hyphen, underscore, space, or dot).
_RE_STD_SEP = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,7})([-_\s.]+)(\d{2,6})(?![0-9])"
)

# Standard compact alphanumeric codes without separator (e.g. ABC123, ABC123C, ABC123UC, PRJ0042).
_RE_STD_COMPACT = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,6})(\d{3,5})(?![0-9])"
)

# Short single-letter codes: compact `n0123` / `k1234` and hyphenated `N-0123` / `K-1234`.
_RE_SHORT_PREFIX = re.compile(
    r"(?<![A-Za-z0-9])([nk])(\d{4})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_RE_SHORT_HYPHEN = re.compile(
    r"(?<![A-Za-z0-9-])([A-Za-z])[-_](\d{3,5})(?![0-9])"
)


def overlaps(span: tuple[int, int], occupied: list[tuple[int, int]]) -> bool:
    s, e = span
    for os_, oe in occupied:
        if s < oe and e > os_:
            return True
    return False


def merge_unique_tags(existing: list[str], extra: Sequence[str]) -> list[str]:
    """Merge tags while preserving order and avoiding duplicates."""
    merged = list(existing)
    for tag in extra:
        if tag not in merged:
            merged.append(tag)
    return merged


def split_path_parts_without_anchor(path_str: str) -> tuple[bool, list[str]]:
    """Split a Windows/UNC/POSIX path into directory/file parts with drive/UNC/root anchor stripped."""
    s = path_str.strip()
    if not s:
        return False, []
    is_win = bool(re.match(r"^[A-Za-z]:[\\/]", s)) or s.startswith("\\\\") or s.startswith("//") or "\\" in s
    if is_win:
        p = PureWindowsPath(s)
        anchor = p.anchor
        parts = list(p.parts)
        if anchor and parts and parts[0] == anchor:
            parts = parts[1:]
        return True, [part for part in parts if part and not part.endswith(":")]
    p_posix = PurePosixPath(s)
    parts = [part for part in p_posix.parts if part and part != "/"]
    return False, parts


def is_anchor_like_dir(name: str) -> bool:
    s = name.strip()
    if not s:
        return True
    if s in {"/", "\\"} or s.startswith("\\\\") or s.startswith("//"):
        return True
    if re.match(r"^[A-Za-z]:[\\/]?$", s):
        return True
    return False


def locate_candidates_in_raw(
    norm_raw: str, candidates: Sequence[CandidateMatch]
) -> list[tuple[int, int]]:
    """Map candidate matches back to approximate spans in `norm_raw` so pre-cleaned tags survive."""
    raw_low = norm_raw.lower()
    spans: list[tuple[int, int]] = []
    cursor = 0
    for cand in candidates:
        needle = cand.raw_code.lower()
        pos = raw_low.find(needle, cursor) if needle else -1
        if pos == -1 and needle:
            pos = raw_low.find(needle)
        if pos != -1:
            spans.append((pos, pos + len(needle)))
            cursor = pos + len(needle)
        else:
            spans.append((cursor, cursor))
    return spans


def looks_like_file_path(text: str) -> bool:
    """Distinguish a file path (`ABC-123/1.mp4`) from multi-code separators or dates."""
    s = text.strip()
    if not s:
        return False
    s_low = s.lower()
    if "http://" in s_low or "https://" in s_low:
        return False
    if re.match(r"^[A-Za-z]:[\\/]", s) or s.startswith("\\\\") or s.startswith("//"):
        return True
    if s.startswith("/") and " / " not in s:
        return True
    if "\\" in s and " \\ " not in s:
        return True
    if "/" in s and " / " not in s and not _RE_SLASH_DATE.search(s):
        if s.startswith(("./", "../")):
            return True
        _, ext = split_known_extension(s.rsplit("/", 1)[-1])
        if ext:
            return True
    return False


# ---------------------------------------------------------------------------
# Built-in rule handlers
# ---------------------------------------------------------------------------


def _handle_composite_code(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_COMPOSITE_FC2.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        num = m.group(1)
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"FC2-PPV-{num}",
                prefix="FC2-PPV",
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_composite_code",
                confidence=0.98,
            )
        )


def _handle_three_segment(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_THREE_SEG_NUM.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        p1, seg1, seg2 = m.group(1).upper(), m.group(2), m.group(3)
        if p1 in NON_SEGMENT_TOKENS or is_false_positive(p1, seg1, m.group(0)):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{p1}-{seg1}-{seg2}",
                prefix=p1,
                number=f"{seg1}-{seg2}",
                raw_code=m.group(0),
                rule_id="builtin_three_segment",
                confidence=0.97,
            )
        )
    for m in _RE_ALPHA_FOUR_DIGIT_SUB.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        p, sub = m.group(1).upper(), m.group(2).upper()
        if is_false_positive(p, sub, m.group(0)):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{p}-{sub}",
                prefix=p,
                number=sub,
                raw_code=m.group(0),
                rule_id="builtin_three_segment",
                confidence=0.97,
            )
        )
    for m in _RE_THREE_SEG_ALPHA.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        p1, p2, num_raw = m.group(1).upper(), m.group(3).upper(), m.group(4)
        if p2 in NON_SEGMENT_TOKENS:
            continue
        if p1 in NON_SEGMENT_TOKENS:
            if p1 not in _ALLOWED_THREE_SEG_LEAD or len(num_raw) < 3:
                continue
        elif is_false_positive(p1, num_raw, m.group(0)):
            continue
        num = normalize_serial_number(num_raw)
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{p1}-{p2}-{num}",
                prefix=f"{p1}-{p2}",
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_three_segment",
                confidence=0.96,
            )
        )
    for m in _RE_ALPHA_SUB_PREFIX.finditer(cleaned):
        p1, sub = m.group(1).upper(), m.group(3).upper()
        if p1 in NON_SEGMENT_TOKENS or is_false_positive(p1, sub, m.group(0)):
            continue
        if sub[0] in {"N", "K"} and len(sub) == 5:
            continue
        if sub[0] == "V" or (sub[0] == "P" and len(sub) <= 3):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{p1}-{sub}",
                prefix=p1,
                number=sub,
                raw_code=m.group(0),
                rule_id="builtin_three_segment",
                confidence=0.95,
            )
        )


def _handle_date_indexed(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_DATE_INDEXED.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        date_part, sep, seq = m.group(1), m.group(2), m.group(3)
        if not is_plausible_six_digit_date(date_part):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{date_part}{sep}{seq}",
                prefix="DATE-SEQ",
                number=f"{date_part}{sep}{seq}",
                raw_code=m.group(0),
                rule_id="builtin_date_indexed",
                confidence=0.94,
            )
        )


def _handle_num_alpha_prefix(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_NUM_ALPHA_SEP.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        lead_digits, alpha_part, raw_num = m.group(1), m.group(2).upper(), m.group(3)
        if len(lead_digits) == 4 and lead_digits[:2] in {"19", "20"}:
            continue
        prefix = f"{lead_digits}{alpha_part}"
        num = normalize_serial_number(raw_num)
        if is_false_positive(prefix, num, m.group(0)):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_num_alpha_prefix",
                confidence=0.97,
            )
        )


def _handle_raw_compact_id(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_RAW_COMPACT_EXPLICIT.finditer(cleaned):
        prefix = m.group(1).upper()
        raw_num = m.group(2)
        if is_false_positive(prefix, raw_num, m.group(0)):
            continue
        num = normalize_serial_number(raw_num, from_raw_cid=True)
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_raw_compact_id",
                confidence=0.95,
            )
        )
    for m in _RE_RAW_COMPACT_ZERO_PADDED.finditer(cleaned):
        lead_digits = m.group(1) or ""
        alpha_part = m.group(2).upper()
        raw_num = m.group(3)
        trail_tag = m.group(4) or ""
        if len(raw_num) == 4 and not lead_digits and not trail_tag:
            continue
        if lead_digits and int(lead_digits) >= 200:
            prefix = f"{lead_digits}{alpha_part}"
        else:
            prefix = alpha_part
        if is_false_positive(prefix, raw_num, m.group(0)):
            continue
        is_bare_four = len(raw_num) == 4 and not lead_digits
        num = normalize_serial_number(raw_num, from_raw_cid=not is_bare_four)
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_raw_compact_id",
                confidence=0.94,
            )
        )


def _handle_num_alpha_compact(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_NUM_ALPHA_COMPACT.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        lead_digits, alpha_part, raw_num = m.group(1), m.group(2).upper(), m.group(3)
        if len(lead_digits) == 4 and lead_digits[:2] in {"19", "20"}:
            continue
        prefix = f"{lead_digits}{alpha_part}"
        num = normalize_serial_number(raw_num)
        if is_false_positive(prefix, num, m.group(0)):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_num_alpha_compact",
                confidence=0.92,
            )
        )


def _handle_mixed_alnum_prefix(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_MIXED_ALNUM.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        prefix = m.group(1).upper()
        num = normalize_serial_number(m.group(2))
        if not (any(c.isalpha() for c in prefix) and any(c.isdigit() for c in prefix)):
            continue
        if is_false_positive(prefix, num, m.group(0)):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_mixed_alnum_prefix",
                confidence=0.95,
            )
        )


def _handle_standard_hyphen(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_STD_SEP.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        prefix = m.group(1).upper()
        sep = m.group(2)
        raw_num = m.group(3)
        if is_false_positive(prefix, raw_num, m.group(0)):
            continue
        is_weak_sep = "-" not in sep and "_" not in sep
        if is_weak_sep:
            if len(raw_num) < 3:
                continue
            if len(raw_num) == 4 and 1900 <= int(raw_num) <= 2099:
                continue
        num = normalize_serial_number(raw_num)
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_standard_hyphen",
                confidence=0.96 if not is_weak_sep else 0.90,
            )
        )


def _handle_standard_compact(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_STD_COMPACT.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        prefix = m.group(1).upper()
        raw_num = m.group(2)
        if is_false_positive(prefix, raw_num, m.group(0)):
            continue
        num = normalize_serial_number(raw_num)
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_standard_compact",
                confidence=0.88,
            )
        )


def _handle_short_prefix(cleaned: str, emit: Callable[[CandidateMatch], None]) -> None:
    for m in _RE_SHORT_PREFIX.finditer(cleaned):
        prefix = m.group(1).upper()
        num = m.group(2)
        if is_false_positive(prefix, num, m.group(0)):
            continue
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_short_prefix",
                confidence=0.85,
            )
        )
    for m in _RE_SHORT_HYPHEN.finditer(cleaned):
        if has_invalid_alnum_tail(cleaned, m.end()):
            continue
        prefix = m.group(1).upper()
        raw_num = m.group(2)
        if prefix == "P" or is_false_positive(prefix, raw_num, m.group(0)):
            continue
        num = normalize_serial_number(raw_num)
        emit(
            CandidateMatch(
                start=m.start(),
                end=m.end(),
                canonical_code=f"{prefix}-{num}",
                prefix=prefix,
                number=num,
                raw_code=m.group(0),
                rule_id="builtin_short_prefix",
                confidence=0.87,
            )
        )


BUILTIN_HANDLERS: dict[str, Callable[[str, Callable[[CandidateMatch], None]], None]] = {
    "builtin_composite_code": _handle_composite_code,
    "builtin_three_segment": _handle_three_segment,
    "builtin_date_indexed": _handle_date_indexed,
    "builtin_num_alpha_prefix": _handle_num_alpha_prefix,
    "builtin_raw_compact_id": _handle_raw_compact_id,
    "builtin_num_alpha_compact": _handle_num_alpha_compact,
    "builtin_mixed_alnum_prefix": _handle_mixed_alnum_prefix,
    "builtin_standard_hyphen": _handle_standard_hyphen,
    "builtin_standard_compact": _handle_standard_compact,
    "builtin_short_prefix": _handle_short_prefix,
}
