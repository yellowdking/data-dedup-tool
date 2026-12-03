"""Lightweight ZIP safety, XML merge-cell parsing, and streaming Excel helpers.

Extracted from `doc_reader.py` to keep modules concise and ensure `openpyxl`
is strictly lazy-imported on demand.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

TRAILING_EMPTY_ROW_LIMIT: int = 1000
_OLE2_MAGIC: bytes = b"\xd0\xcf\x11\xe0"
_ZIP_CHUNK_BYTES: int = 65536
_RE_CELL_REF = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")
_RE_MERGE_REF_ATTR = re.compile(
    rb'<mergeCell\b[^>]*\bref=["\']([A-Za-z$]+\d+:[A-Za-z$]+\d+)["\']',
    re.IGNORECASE,
)


def raise_if_cancelled(cancel_check: Optional[Callable[[], bool]]) -> None:
    """Raise ``InterruptedError`` when ``cancel_check()`` returns True."""
    if cancel_check is not None and cancel_check():
        raise InterruptedError("操作已取消")


def make_unique_headers(raw_headers: Sequence[str], col_count: int) -> list[str]:
    """Normalize empty or duplicate headers into clean unique column names."""
    target_len = max(col_count, len(raw_headers))
    used: set[str] = set()
    result: list[str] = []

    for idx in range(target_len):
        raw = raw_headers[idx] if idx < len(raw_headers) else ""
        base = " ".join(str(raw or "").replace("\r\n", "\n").replace("\r", "\n").splitlines()).strip()
        if not base:
            base = f"列{idx + 1}"

        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate)
        result.append(candidate)

    return result


def trim_matrix(matrix: list[list[str]]) -> list[list[str]]:
    """Trim leading/trailing blank rows, drop all-blank trailing cols, and pad rows uniformly."""
    if not matrix:
        return []

    start = 0
    while start < len(matrix) and not any(cell.strip() for cell in matrix[start]):
        start += 1
    trimmed_rows = matrix[start:]

    while trimmed_rows and not any(cell.strip() for cell in trimmed_rows[-1]):
        trimmed_rows.pop()

    if not trimmed_rows:
        return []

    max_col = 0
    for row in trimmed_rows:
        for col_idx in range(len(row) - 1, -1, -1):
            if row[col_idx].strip():
                if col_idx + 1 > max_col:
                    max_col = col_idx + 1
                break

    if max_col == 0:
        return []

    normalized: list[list[str]] = []
    for row in trimmed_rows:
        if not any(cell.strip() for cell in row[:max_col]):
            continue
        normalized.append([row[i] if i < len(row) else "" for i in range(max_col)])

    return normalized


def matrix_to_headers_and_rows(
    matrix: list[list[str]],
    *,
    has_header: bool = True,
    header_row: int = 0,
    single_row_as_data: bool = False,
) -> tuple[list[str], list[list[str]]]:
    """Split a trimmed 2D string matrix into normalized `(headers, data_rows)`."""
    if not matrix:
        return [], []

    hdr_idx = max(0, int(header_row))
    if hdr_idx >= len(matrix):
        return [], []

    col_count = max(len(r) for r in matrix)
    if not has_header or (single_row_as_data and hdr_idx == 0 and len(matrix) == 1):
        return make_unique_headers([], col_count), matrix[hdr_idx:]

    return make_unique_headers(matrix[hdr_idx], col_count), matrix[hdr_idx + 1 :]


def check_office_zip_safety(
    path: Path,
    label: str,
    *,
    max_file_bytes: int,
    max_uncompressed_bytes: int,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> bool:
    """Validate file size, encrypted OLE2 header, and actual decompressed zip-bomb limits.

    Streams every archive entry in chunks to count actual decompressed bytes
    (catching spoofed ZIP central-directory headers). Returns ``True`` if an
    Excel archive contains worksheet XML formula tags (``<f>`` / ``<f ...>``).
    """
    raise_if_cancelled(cancel_check)
    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise ValueError(f"无法读取 {label} 文件「{path.name}」：{exc}") from exc

    if file_size > max_file_bytes:
        limit_mb = max_file_bytes // (1024 * 1024)
        raise ValueError(
            f"{label} 文件「{path.name}」体积过大（超过 {limit_mb} MB 安全上限），已中止读取。"
        )

    try:
        with path.open("rb") as fh:
            head = fh.read(8)
    except OSError as exc:
        raise ValueError(f"无法读取 {label} 文件「{path.name}」：{exc}") from exc

    if head.startswith(_OLE2_MAGIC):
        raise ValueError(
            f"{label} 文件「{path.name}」已启用密码加密保护或为旧版二进制格式，"
            "请先解除密码并另存为标准未加密格式后重试。"
        )

    has_formula_tag = False
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            header_sum = sum(max(0, int(info.file_size)) for info in infos)
            if header_sum > max_uncompressed_bytes:
                limit_mb = max_uncompressed_bytes // (1024 * 1024)
                raise ValueError(
                    f"{label} 文件「{path.name}」解压后体积超过安全上限（{limit_mb} MB），"
                    "疑似异常膨胀或压缩炸弹，已拒绝读取。"
                )

            actual_total = 0
            for info in infos:
                raise_if_cancelled(cancel_check)
                if info.is_dir():
                    continue
                is_sheet_xml = (
                    label == "Excel"
                    and info.filename.lower().startswith("xl/worksheets/")
                    and info.filename.lower().endswith(".xml")
                )
                with zf.open(info, "r") as entry_fh:
                    prev = b""
                    while True:
                        raise_if_cancelled(cancel_check)
                        chunk = entry_fh.read(_ZIP_CHUNK_BYTES)
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        if actual_total > max_uncompressed_bytes:
                            limit_mb = max_uncompressed_bytes // (1024 * 1024)
                            raise ValueError(
                                f"{label} 文件「{path.name}」解压后体积超过安全上限（{limit_mb} MB），"
                                "疑似异常膨胀或压缩炸弹，已拒绝读取。"
                            )
                        if is_sheet_xml and not has_formula_tag:
                            window = prev + chunk
                            if b"<f>" in window or b"<f " in window:
                                has_formula_tag = True
                            prev = chunk[-4:]
    except (ValueError, InterruptedError):
        raise
    except (zipfile.BadZipFile, OSError, EOFError, KeyError, RuntimeError) as exc:
        raise ValueError(f"无法读取 {label} 文件「{path.name}」：{exc}") from exc

    return has_formula_tag


def _col_letters_to_index(letters: str) -> int:
    col = 0
    for ch in letters.upper():
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return col


def parse_cell_range_ref(ref: str) -> Optional[tuple[int, int, int, int]]:
    """Parse an Excel A1 range like ``A2:A3`` into 1-based ``(min_row, min_col, max_row, max_col)``."""
    if ":" not in ref:
        return None
    left, right = ref.split(":", 1)
    m1 = _RE_CELL_REF.match(left.strip())
    m2 = _RE_CELL_REF.match(right.strip())
    if not m1 or not m2:
        return None
    c1, r1 = _col_letters_to_index(m1.group(1)), int(m1.group(2))
    c2, r2 = _col_letters_to_index(m2.group(1)), int(m2.group(2))
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def _normalize_zip_target(target: str) -> str:
    clean = target.lstrip("/").replace("\\", "/")
    if not clean.startswith("xl/"):
        clean = f"xl/{clean}"
    return clean


def extract_xlsx_merged_ranges(
    path: Path,
    target_sheets: Sequence[str],
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict[str, list[tuple[int, int, int, int]]]:
    """Parse ``<mergeCells>`` ranges from worksheet XML without loading full DOM/styles."""
    result: dict[str, list[tuple[int, int, int, int]]] = {}
    if not target_sheets:
        return result
    target_set = set(target_sheets)

    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names or "xl/_rels/workbook.xml.rels" not in names:
                return result

            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rid_to_target: dict[str, str] = {}
            for rel in rels_root:
                if rel.tag.endswith("Relationship"):
                    rid = rel.attrib.get("Id", "")
                    tgt = rel.attrib.get("Target", "")
                    if rid and tgt:
                        rid_to_target[rid] = _normalize_zip_target(tgt)

            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            sheet_to_member: dict[str, str] = {}
            for elem in wb_root.iter():
                if elem.tag.endswith("sheet"):
                    sname = elem.attrib.get("name", "")
                    if sname in target_set:
                        rid = next(
                            (v for k, v in elem.attrib.items() if k == "r:id" or k.endswith("}id")),
                            "",
                        )
                        member = rid_to_target.get(rid, "")
                        if member and member in names:
                            sheet_to_member[sname] = member

            for sname, member in sheet_to_member.items():
                raise_if_cancelled(cancel_check)
                ranges: list[tuple[int, int, int, int]] = []
                with zf.open(member, "r") as sheet_fh:
                    tail = b""
                    while True:
                        raise_if_cancelled(cancel_check)
                        chunk = sheet_fh.read(_ZIP_CHUNK_BYTES)
                        if not chunk:
                            break
                        window = tail + chunk
                        if b"<mergeCell" in window:
                            last_end = 0
                            for m in _RE_MERGE_REF_ATTR.finditer(window):
                                parsed = parse_cell_range_ref(m.group(1).decode("ascii", errors="ignore"))
                                if parsed is not None:
                                    ranges.append(parsed)
                                last_end = m.end()
                            tail = window[max(last_end, len(window) - 128) :]
                        else:
                            tail = window[-128:]
                if ranges:
                    result[sname] = ranges
    except InterruptedError:
        raise
    except (zipfile.BadZipFile, OSError, EOFError, KeyError, ET.ParseError):
        return result

    return result


def load_openpyxl_workbook(
    path: Path,
    *,
    read_only: bool = True,
    data_only: bool = True,
    xml_parse_errors: tuple[type[BaseException], ...] = (ET.ParseError,),
):
    """Lazy-import openpyxl and open an `.xlsx`/`.xlsm` workbook safely."""
    import openpyxl
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        return openpyxl.load_workbook(
            filename=str(path),
            read_only=read_only,
            data_only=data_only,
        )
    except (
        InvalidFileException,
        zipfile.BadZipFile,
        KeyError,
        OSError,
        ValueError,
        EOFError,
        *xml_parse_errors,
    ) as exc:
        raise ValueError(f"无法读取 Excel 文件「{path.name}」：{exc}") from exc


def _is_formula_cell_value(value: Any) -> bool:
    if isinstance(value, str):
        return value.startswith("=")
    return type(value).__name__ in ("ArrayFormula", "DataTableFormula")


def _row_has_content(row: Sequence[Any]) -> bool:
    for cell in row:
        if cell is None:
            continue
        if isinstance(cell, str):
            if cell.strip():
                return True
        else:
            return True
    return False


def count_uncached_formulas(
    ws_values: Any,
    ws_formulas: Any,
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
    trailing_empty_limit: int = TRAILING_EMPTY_ROW_LIMIT,
) -> int:
    """Count cells where a formula exists in ``ws_formulas`` but cached value is None."""
    count = 0
    empty_streak = 0
    for idx, (val_row, form_row) in enumerate(
        zip(ws_values.iter_rows(values_only=True), ws_formulas.iter_rows(values_only=True))
    ):
        if idx % 256 == 0:
            raise_if_cancelled(cancel_check)
        if not _row_has_content(val_row) and not _row_has_content(form_row):
            empty_streak += 1
            if empty_streak >= trailing_empty_limit:
                break
            continue
        empty_streak = 0
        for v_cell, f_cell in zip(val_row, form_row):
            if v_cell is None and _is_formula_cell_value(f_cell):
                count += 1
    return count


def extract_sheet_matrix(
    ws: Any,
    format_cell_fn: Callable[[Any], str],
    merged_ranges: Sequence[tuple[int, int, int, int]] = (),
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
    trailing_empty_limit: int = TRAILING_EMPTY_ROW_LIMIT,
) -> list[list[str]]:
    """Stream-read a `read_only=True` worksheet with trailing-empty-row guard and vertical merge fill."""
    raw_rows: list[list[str]] = []
    base_row_idx = 0
    pending_empty = 0

    for excel_r, row in enumerate(ws.iter_rows(values_only=True)):
        if excel_r % 256 == 0:
            raise_if_cancelled(cancel_check)
        if not _row_has_content(row):
            pending_empty += 1
            if pending_empty >= trailing_empty_limit:
                break
            continue
        if not raw_rows:
            base_row_idx = excel_r
        elif pending_empty > 0:
            raw_rows.extend([] for _ in range(pending_empty))
        pending_empty = 0
        raw_rows.append([format_cell_fn(cell) for cell in row])

    if not raw_rows:
        return []

    # Propagate vertical-only merged cells (same column, spanning multiple rows).
    for min_row, min_col, max_row, max_col in merged_ranges:
        if min_col == max_col and max_row > min_row:
            r0 = min_row - 1 - base_row_idx
            c0 = min_col - 1
            if 0 <= r0 < len(raw_rows) and c0 < len(raw_rows[r0]):
                top_val = raw_rows[r0][c0]
                if top_val:
                    end_r = min(max_row - base_row_idx, len(raw_rows))
                    for r_idx in range(r0 + 1, end_r):
                        if len(raw_rows[r_idx]) <= c0:
                            raw_rows[r_idx].extend("" for _ in range(c0 + 1 - len(raw_rows[r_idx])))
                        if not raw_rows[r_idx][c0]:
                            raw_rows[r_idx][c0] = top_val

    return raw_rows
