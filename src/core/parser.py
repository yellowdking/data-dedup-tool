"""Four-stage multi-pattern code extraction engine.

Stages:
1. Pre-cleaning & tag/extension extraction
2. Ordered structural rule matching (custom rules -> composite -> multi-segment ->
   date-indexed -> number+alpha -> raw compact ID -> mixed prefix -> standard -> short prefix)
   with non-overlapping span masking to support multiple distinct codes on a single line
3. Parent-folder fallback when the filename itself carries no valid catalog code
4. Confidence scoring & structured ParseResult assembly

All rules are purely structural and all terminology is strictly neutral.
"""

from __future__ import annotations

import re
from pathlib import PureWindowsPath
from typing import Callable, Collection, Optional, Sequence

from .io_utils import normalize_companion_extensions
from .models import CustomRule, ParseResult, ScannedItem
from .normalizer import (
    PRIMARY_FILE_EXTENSIONS,
    clean_text,
    extract_part,
    extract_tags,
    normalize_width,
    split_known_extension,
)
from .parser_helpers import (
    BUILTIN_HANDLERS,
    RESOLUTION_TAGS,
    CandidateMatch,
    has_invalid_alnum_tail,
    is_anchor_like_dir,
    is_generic_dir_name,
    locate_candidates_in_raw,
    looks_like_file_path,
    merge_unique_tags,
    overlaps,
    split_path_parts_without_anchor,
)
from .rules import RuleRegistry

_RE_COMPACT_ITEM_FILE_FALLBACK = re.compile(
    r"(?<![A-Za-z0-9])(ITEM)(\d{3,5})(?![0-9])", re.IGNORECASE
)
_RE_MANUAL_ALNUM_FALLBACK = re.compile(r"^([A-Z0-9]*[A-Z]+)[-_.\s]*(\d+)$")
_DEFAULT_MANUAL_PARSER: Optional["CodeParser"] = None


def _get_default_manual_parser() -> "CodeParser":
    global _DEFAULT_MANUAL_PARSER
    if _DEFAULT_MANUAL_PARSER is None:
        _DEFAULT_MANUAL_PARSER = CodeParser()
    return _DEFAULT_MANUAL_PARSER


def normalize_manual_code(raw: str) -> tuple[str, str, str]:
    """Normalize manually entered code text into ``(canonical_code, prefix, number)``."""
    text = normalize_width(str(raw or "").replace("\r", " ").replace("\n", " ")).strip()
    text = " ".join(text.split())
    if not text:
        return "", "", ""

    res = _get_default_manual_parser().parse_single(text)
    if res.recognized and res.canonical_code:
        return res.canonical_code, res.prefix, res.number

    up = text.upper()
    if "-" in up and " " not in up:
        left, right = up.rsplit("-", 1)
        left, right = left.strip(), right.strip()
        if left and right:
            return f"{left}-{right}", left, right

    m_alnum = _RE_MANUAL_ALNUM_FALLBACK.match(up)
    if m_alnum:
        prefix, number = m_alnum.group(1), m_alnum.group(2)
        return f"{prefix}-{number}", prefix, number

    if up.isdigit():
        return up, "", up
    return up, up, ""


class CodeParser:
    """Multi-stage catalog code extraction engine."""

    def __init__(self, rule_registry: Optional[RuleRegistry] = None) -> None:
        self.registry = rule_registry or RuleRegistry()

    @staticmethod
    def normalize_manual_code(raw: str) -> tuple[str, str, str]:
        """Normalize manually entered code text into ``(canonical_code, prefix, number)``."""
        return normalize_manual_code(raw)

    def _collect_candidates(self, cleaned: str) -> list[CandidateMatch]:
        """Run all enabled rules in priority order with span masking."""
        if not cleaned:
            return []

        occupied: list[tuple[int, int]] = []
        candidates: list[CandidateMatch] = []

        def _try_add(cand: CandidateMatch) -> None:
            if cand.start >= cand.end:
                return
            if overlaps((cand.start, cand.end), occupied):
                return
            occupied.append((cand.start, cand.end))
            candidates.append(cand)

        for rule in self.registry.get_enabled_rules_cached():
            if not rule.is_builtin:
                self._apply_custom_rule(rule, cleaned, _try_add)
            else:
                handler = BUILTIN_HANDLERS.get(rule.id)
                if handler is not None:
                    handler(cleaned, _try_add)

        candidates.sort(key=lambda c: c.start)
        return candidates

    def _apply_custom_rule(
        self,
        rule: CustomRule,
        cleaned: str,
        emit: Callable[[CandidateMatch], None],
    ) -> None:
        regex = self.registry.get_compiled_pattern(rule)
        if regex is None:
            return
        for m in regex.finditer(cleaned):
            if m.start() == m.end():
                continue
            canonical, prefix, number = RuleRegistry.format_custom_match(rule, m)
            if not canonical:
                continue
            emit(
                CandidateMatch(
                    start=m.start(),
                    end=m.end(),
                    canonical_code=canonical,
                    prefix=prefix,
                    number=number,
                    raw_code=m.group(0),
                    rule_id=rule.id,
                    confidence=0.99,
                )
            )

    def _apply_builtin_rule(
        self,
        rule_id: str,
        cleaned: str,
        emit: Callable[[CandidateMatch], None],
    ) -> None:
        """Dispatch a single built-in extraction rule by ID."""
        handler = BUILTIN_HANDLERS.get(rule_id)
        if handler is not None:
            handler(cleaned, emit)

    def _get_ancestor_candidates_with_context(
        self,
        parent_dir: str,
        full_path: str,
        source_type: str = "",
        source_name: str = "",
    ) -> tuple[list[str], list[str]]:
        """Collect non-generic ancestor dirs (filtered BEFORE slicing) and skipped context dirs."""
        dirs: list[str] = []
        skipped: list[str] = []

        clamped_from_root = False
        if source_type == "folder" and source_name and full_path:
            is_win_fp, fp_parts = split_path_parts_without_anchor(full_path)
            is_win_rt, rt_parts = split_path_parts_without_anchor(source_name)
            if is_win_fp == is_win_rt:
                cmp_fp = [p.lower() for p in fp_parts] if is_win_fp else fp_parts
                cmp_rt = [p.lower() for p in rt_parts] if is_win_rt else rt_parts
                same_anchor = True
                if is_win_fp:
                    same_anchor = (
                        PureWindowsPath(full_path).anchor.lower()
                        == PureWindowsPath(source_name).anchor.lower()
                    )
                if same_anchor and len(fp_parts) > len(rt_parts) and cmp_fp[: len(rt_parts)] == cmp_rt:
                    rel_dirs = fp_parts[len(rt_parts) : -1]
                    meaningful = [
                        d for d in rel_dirs if not is_anchor_like_dir(d) and not is_generic_dir_name(d)
                    ]
                    skipped = [d for d in rel_dirs if is_generic_dir_name(d)]
                    for folder in reversed(meaningful[-2:]):
                        if folder not in dirs:
                            dirs.append(folder)
                    clamped_from_root = True

        if not clamped_from_root:
            if parent_dir and not is_anchor_like_dir(parent_dir):
                if is_generic_dir_name(parent_dir):
                    skipped.append(parent_dir)
                else:
                    dirs.append(parent_dir)
            if full_path:
                _, parts = split_path_parts_without_anchor(full_path)
                ancestors = parts[:-1]
                meaningful = [
                    p for p in ancestors if not is_anchor_like_dir(p) and not is_generic_dir_name(p)
                ]
                for p in ancestors[-4:]:
                    if not is_anchor_like_dir(p) and is_generic_dir_name(p) and p not in skipped:
                        skipped.append(p)
                for folder in reversed(meaningful[-2:]):
                    if folder not in dirs:
                        dirs.append(folder)

        return dirs, skipped

    def _get_ancestor_candidates(
        self,
        parent_dir: str,
        full_path: str,
        source_type: str = "",
        source_name: str = "",
    ) -> list[str]:
        """Collect candidate parent/grandparent directory names for Stage 3 fallback."""
        dirs, _ = self._get_ancestor_candidates_with_context(
            parent_dir, full_path, source_type=source_type, source_name=source_name
        )
        return dirs

    def parse_line(
        self,
        text: str,
        parent_dir: str = "",
        full_path: str = "",
        source_name: str = "",
        source_type: str = "txt",
        line_number: int = 0,
        file_size: int = 0,
        file_ext: str = "",
    ) -> list[ParseResult]:
        """Parse a single line/filename into one or more ParseResult objects."""
        raw_text = (text or "").strip()
        if not raw_text:
            return []

        display_name = raw_text
        norm_raw = normalize_width(display_name)
        if not file_ext:
            _, detected_ext = split_known_extension(norm_raw)
            file_ext = detected_ext

        cleaned = clean_text(display_name)
        candidates = self._collect_candidates(cleaned)

        if not candidates and file_ext.lower() in PRIMARY_FILE_EXTENSIONS:
            for m in _RE_COMPACT_ITEM_FILE_FALLBACK.finditer(cleaned):
                if has_invalid_alnum_tail(cleaned, m.end()):
                    continue
                candidates.append(
                    CandidateMatch(
                        start=m.start(),
                        end=m.end(),
                        canonical_code=f"ITEM-{m.group(2)}",
                        prefix="ITEM",
                        number=m.group(2),
                        raw_code=m.group(0),
                        rule_id="builtin_standard_compact",
                        confidence=0.86,
                    )
                )

        # Stage 2: direct matches from the filename/line.
        if candidates:
            return self._assemble_stage2_results(
                candidates=candidates,
                cleaned=cleaned,
                raw_text=raw_text,
                norm_raw=norm_raw,
                display_name=display_name,
                parent_dir=parent_dir,
                full_path=full_path,
                source_name=source_name,
                source_type=source_type,
                line_number=line_number,
                file_size=file_size,
                file_ext=file_ext,
            )

        # Stage 3: parent-folder fallback when filename has no recognizable code.
        fallback_full_path = full_path
        if source_type in {"word", "excel"} and full_path.lower().endswith(
            (".docx", ".xlsx", ".xlsm", ".doc", ".xls")
        ):
            fallback_full_path = ""
        ancestors, skipped_dirs = self._get_ancestor_candidates_with_context(
            parent_dir,
            fallback_full_path,
            source_type=source_type,
            source_name=source_name,
        )
        skipped_blob = " ".join(skipped_dirs)
        for ancestor in ancestors:
            ancestor_cleaned = clean_text(ancestor)
            ancestor_cands = self._collect_candidates(ancestor_cleaned)
            if ancestor_cands:
                cand = ancestor_cands[0]
                ancestor_suffix = ancestor_cleaned[cand.end :]
                tags = extract_tags(
                    f"{ancestor} {skipped_blob} {raw_text}",
                    suffix=ancestor_suffix,
                    prefix=cand.prefix,
                )
                part = (
                    extract_part(raw_text)
                    or extract_part(" ".join(reversed(skipped_dirs)))
                    or extract_part(ancestor, suffix=ancestor_suffix)
                )
                return [
                    ParseResult(
                        canonical_code=cand.canonical_code,
                        prefix=cand.prefix,
                        number=cand.number,
                        raw_code=cand.raw_code,
                        raw_text=raw_text,
                        file_name=display_name,
                        parent_dir=parent_dir or ancestor,
                        full_path=full_path,
                        source_name=source_name,
                        source_type=source_type,
                        line_number=line_number,
                        file_size=file_size,
                        file_ext=file_ext,
                        tags=tags,
                        part=part,
                        matched_rule=cand.rule_id,
                        cleaned_text=cleaned,
                        confidence=round(max(0.65, cand.confidence - 0.18), 2),
                        from_parent=True,
                        recognized=True,
                        note="父目录回退识别",
                    )
                ]

        # Stage 4: unrecognized item (preserved for manual review/fix in UI).
        return [
            ParseResult(
                canonical_code="",
                prefix="",
                number="",
                raw_code="",
                raw_text=raw_text,
                file_name=display_name,
                parent_dir=parent_dir,
                full_path=full_path,
                source_name=source_name,
                source_type=source_type,
                line_number=line_number,
                file_size=file_size,
                file_ext=file_ext,
                tags=extract_tags(raw_text),
                part=extract_part(raw_text),
                matched_rule="",
                cleaned_text=cleaned,
                confidence=0.0,
                from_parent=False,
                recognized=False,
                note="未匹配有效编码",
            )
        ]

    def _assemble_stage2_results(
        self,
        *,
        candidates: list[CandidateMatch],
        cleaned: str,
        raw_text: str,
        norm_raw: str,
        display_name: str,
        parent_dir: str,
        full_path: str,
        source_name: str,
        source_type: str,
        line_number: int,
        file_size: int,
        file_ext: str,
    ) -> list[ParseResult]:
        """Assemble Stage 2 ParseResult objects, preserving tags and merging repeated-code mentions."""
        raw_spans = locate_candidates_in_raw(norm_raw, candidates)
        distinct_codes = {c.canonical_code for c in candidates}

        if len(distinct_codes) == 1:
            base_cand = candidates[0]
            merged_tags = extract_tags(raw_text, prefix=base_cand.prefix)
            parts_found: list[tuple[str, CandidateMatch]] = []

            for idx, cand in enumerate(candidates):
                next_clean_start = (
                    candidates[idx + 1].start if idx + 1 < len(candidates) else len(cleaned)
                )
                local_suffix = cleaned[cand.end : next_clean_start]
                r_start, r_end = raw_spans[idx]
                next_raw_start = (
                    raw_spans[idx + 1][0] if idx + 1 < len(raw_spans) else len(norm_raw)
                )
                raw_suffix = norm_raw[r_end:next_raw_start] if next_raw_start >= r_end else ""
                occ_tags = extract_tags(
                    norm_raw[r_start:next_raw_start] if next_raw_start > r_start else local_suffix,
                    suffix=raw_suffix or local_suffix,
                    prefix=cand.prefix,
                )
                merged_tags = merge_unique_tags(merged_tags, occ_tags)

                occ_part = extract_part(
                    norm_raw[r_start:next_raw_start]
                    if next_raw_start > r_start
                    else cleaned[cand.start : next_clean_start],
                    suffix=local_suffix,
                )
                if occ_part and all(existing_p != occ_part for existing_p, _ in parts_found):
                    parts_found.append((occ_part, cand))

            if not parts_found:
                global_part = extract_part(raw_text)
                parts_found.append((global_part, base_cand))

            return [
                ParseResult(
                    canonical_code=cand.canonical_code,
                    prefix=cand.prefix,
                    number=cand.number,
                    raw_code=cand.raw_code,
                    raw_text=raw_text,
                    file_name=display_name,
                    parent_dir=parent_dir,
                    full_path=full_path,
                    source_name=source_name,
                    source_type=source_type,
                    line_number=line_number,
                    file_size=file_size,
                    file_ext=file_ext,
                    tags=list(merged_tags),
                    part=part_val,
                    matched_rule=cand.rule_id,
                    cleaned_text=cleaned,
                    confidence=cand.confidence,
                    from_parent=False,
                    recognized=True,
                    note="",
                )
                for part_val, cand in parts_found
            ]

        first_raw_start = raw_spans[0][0] if raw_spans else 0
        leading_tags = extract_tags(norm_raw[:first_raw_start]) if first_raw_start > 0 else []
        leading_global = [t for t in leading_tags if t in RESOLUTION_TAGS or t == "VR"]

        results: list[ParseResult] = []
        by_code_idx: dict[str, list[int]] = {}

        for idx, cand in enumerate(candidates):
            next_clean_start = (
                candidates[idx + 1].start if idx + 1 < len(candidates) else len(cleaned)
            )
            local_suffix = cleaned[cand.end : next_clean_start]
            r_start, r_end = raw_spans[idx]
            next_raw_start = (
                raw_spans[idx + 1][0] if idx + 1 < len(raw_spans) else len(norm_raw)
            )
            raw_slice = (
                norm_raw[r_start:next_raw_start]
                if next_raw_start > r_start
                else cleaned[cand.start : next_clean_start]
            )
            raw_suffix = norm_raw[r_end:next_raw_start] if next_raw_start >= r_end else local_suffix

            tags = extract_tags(raw_slice, suffix=raw_suffix or local_suffix, prefix=cand.prefix)
            if leading_global:
                has_res = any(t in RESOLUTION_TAGS for t in tags)
                for g_tag in leading_global:
                    if g_tag in RESOLUTION_TAGS and has_res:
                        continue
                    if g_tag not in tags:
                        tags.append(g_tag)

            part = extract_part(raw_slice, suffix=local_suffix)

            existing_indices = by_code_idx.get(cand.canonical_code, [])
            merged_into_existing = False
            for r_idx in existing_indices:
                existing_res = results[r_idx]
                if existing_res.part == part:
                    existing_res.tags = merge_unique_tags(existing_res.tags, tags)
                    merged_into_existing = True
                    break
                if not existing_res.part and part:
                    existing_res.part = part
                    existing_res.tags = merge_unique_tags(existing_res.tags, tags)
                    merged_into_existing = True
                    break
                if existing_res.part and not part:
                    existing_res.tags = merge_unique_tags(existing_res.tags, tags)
                    merged_into_existing = True
                    break

            if merged_into_existing:
                continue

            by_code_idx.setdefault(cand.canonical_code, []).append(len(results))
            results.append(
                ParseResult(
                    canonical_code=cand.canonical_code,
                    prefix=cand.prefix,
                    number=cand.number,
                    raw_code=cand.raw_code,
                    raw_text=raw_text,
                    file_name=display_name,
                    parent_dir=parent_dir,
                    full_path=full_path,
                    source_name=source_name,
                    source_type=source_type,
                    line_number=line_number,
                    file_size=file_size,
                    file_ext=file_ext,
                    tags=tags,
                    part=part,
                    matched_rule=cand.rule_id,
                    cleaned_text=cleaned,
                    confidence=cand.confidence,
                    from_parent=False,
                    recognized=True,
                    note="",
                )
            )
        return results

    def parse_single(
        self,
        text: str,
        parent_dir: str = "",
        full_path: str = "",
        source_name: str = "",
        source_type: str = "paste",
        line_number: int = 0,
    ) -> ParseResult:
        """Convenience helper returning the primary ParseResult for a single input line."""
        original_text = (text or "").strip()
        target_name = original_text
        derived_parent = parent_dir
        derived_path = full_path
        if not derived_parent and ("\\" in target_name or "/" in target_name):
            if looks_like_file_path(target_name):
                derived_path = derived_path or target_name
                _, parts = split_path_parts_without_anchor(target_name)
                if parts:
                    target_name = parts[-1]
                    if len(parts) >= 2 and not is_anchor_like_dir(parts[-2]):
                        derived_parent = parts[-2]

        results = self.parse_line(
            target_name,
            parent_dir=derived_parent,
            full_path=derived_path,
            source_name=source_name,
            source_type=source_type,
            line_number=line_number,
        )
        if results:
            primary = results[0]
            primary.raw_text = original_text
            return primary
        return ParseResult(
            raw_text=text,
            file_name=target_name,
            parent_dir=derived_parent,
            full_path=derived_path,
            source_name=source_name,
            source_type=source_type,
            line_number=line_number,
            recognized=False,
            note="空输入",
        )

    def parse_item(self, item: ScannedItem) -> list[ParseResult]:
        """Parse a single ScannedItem produced by the scanner module."""
        target = item.file_name or item.raw_text
        results = self.parse_line(
            target,
            parent_dir=item.parent_dir,
            full_path=item.full_path,
            source_name=item.source_name,
            source_type=item.source_type,
            line_number=item.line_number,
            file_size=item.file_size,
            file_ext=item.file_ext,
        )
        for res in results:
            res.raw_text = item.raw_text
            if item.file_name:
                res.file_name = item.file_name
        return results

    def parse_items(
        self,
        items: Sequence[ScannedItem],
        ignore_companions: bool = True,
        companion_extensions: Optional[Collection[str]] = None,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> list[ParseResult]:
        """Batch-parse a sequence of ScannedItems with optional companion filtering."""
        output: list[ParseResult] = []
        total = len(items)
        comp_set = normalize_companion_extensions(companion_extensions)
        explicit_custom = companion_extensions is not None

        for idx, item in enumerate(items, start=1):
            if cancel_check and cancel_check():
                break
            if ignore_companions:
                ext_low = item.file_ext.lower() if item.file_ext else ""
                if explicit_custom:
                    is_comp = bool(ext_low and ext_low in comp_set)
                    if not is_comp and not ext_low and item.is_companion:
                        _, detected = split_known_extension(item.file_name or item.raw_text)
                        is_comp = bool(detected and detected in comp_set)
                else:
                    is_comp = item.is_companion or bool(ext_low and ext_low in comp_set)
                if is_comp:
                    if progress_callback and (idx % 100 == 0 or idx == total):
                        progress_callback(idx, total)
                    continue
            output.extend(self.parse_item(item))
            if progress_callback and (idx % 100 == 0 or idx == total):
                progress_callback(idx, total)
        return output

    def parse_text(
        self,
        text: str,
        source_name: str = "手动粘贴",
        ignore_companions: bool = True,
        companion_extensions: Optional[Collection[str]] = None,
    ) -> list[ParseResult]:
        """Scan and parse arbitrary multi-line text (plain list, paths, tree, dir, CSV)."""
        from .scanner import scan_text

        items = scan_text(
            text,
            source_name=source_name,
            source_type="paste",
            companion_extensions=companion_extensions,
        )
        return self.parse_items(
            items,
            ignore_companions=ignore_companions,
            companion_extensions=companion_extensions,
        )


def parse_code(text: str, registry: Optional[RuleRegistry] = None) -> ParseResult:
    """Module-level shortcut for parsing a single filename/string."""
    return CodeParser(registry).parse_single(text)
