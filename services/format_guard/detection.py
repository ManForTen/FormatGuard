"""Deterministic, deliberately narrow recognition profiles; no filename/MIME input."""

import csv
import io
import json
import math
import re
from dataclasses import dataclass

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

FORMATS = frozenset({"JSON", "XML", "CSV", "TXT"})
TXT_MARKER = "FORMATGUARD-TXT/1"
MAX_DEPTH = 64


@dataclass(frozen=True)
class Detection:
    actual_format: str | None
    reason: str


def _reject_constant(value: str):
    raise ValueError(f"Non-finite JSON number: {value}")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _json(text: str) -> bool:
    try:
        obj = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_pairs)
        if not isinstance(obj, (dict, list)):
            return False
        stack = [(obj, 1)]
        while stack:
            node, depth = stack.pop()
            if depth > MAX_DEPTH:
                return False
            if isinstance(node, dict):
                stack.extend((v, depth + 1) for v in node.values() if isinstance(v, (dict, list)))
            elif isinstance(node, list):
                stack.extend((v, depth + 1) for v in node if isinstance(v, (dict, list)))
            if isinstance(node, (dict, list)):
                values = node.values() if isinstance(node, dict) else node
                if any(isinstance(v, float) and not math.isfinite(v) for v in values):
                    return False
        return True
    except (ValueError, RecursionError):
        return False


def _xml(text: str) -> bool:
    declaration = re.match(r"\s*<\?xml\s+[^?]*encoding\s*=\s*['\"]([^'\"]+)", text, re.I)
    if declaration and declaration.group(1).lower() not in {"utf-8", "utf8"}:
        return False
    try:
        root = ElementTree.fromstring(text, forbid_dtd=True, forbid_entities=True, forbid_external=True)
        stack = [(root, 1)]
        while stack:
            node, depth = stack.pop()
            if depth > MAX_DEPTH:
                return False
            stack.extend((child, depth + 1) for child in node)
        return True
    except (ElementTree.ParseError, DefusedXmlException, ValueError, RecursionError):
        return False


def _csv(text: str, delimiter: str) -> bool:
    try:
        state = "start"
        for char in text:
            if state == "quoted":
                if char == '"':
                    state = "closed"
            elif state == "closed":
                if char == '"':
                    state = "quoted"
                elif char in (delimiter, "\r", "\n"):
                    state = "start"
                else:
                    return False
            elif char == '"':
                if state != "start":
                    return False
                state = "quoted"
            elif char in (delimiter, "\r", "\n"):
                state = "start"
            else:
                state = "bare"
        if state == "quoted":
            return False
        rows = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        header = next(rows)
        if not 2 <= len(header) <= 128:
            return False
        normalized = [field.strip() for field in header]
        if any(not field for field in normalized) or len(set(normalized)) != len(header):
            return False
        count = 0
        for row in rows:
            count += 1
            if len(row) != len(header) or any(len(field) > 65536 for field in row):
                return False
        return count >= 1 and all(len(field) <= 65536 for field in header)
    except (csv.Error, StopIteration):
        return False


def detect(data: bytes, max_bytes: int = 1024 * 1024) -> Detection:
    if len(data) > max_bytes:
        return Detection(None, "SIZE_LIMIT")
    if not data:
        return Detection(None, "EMPTY")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return Detection(None, "INVALID_ENCODING")
    if any((ord(char) < 32 and char not in "\r\n\t") or 127 <= ord(char) <= 159 for char in text):
        return Detection(None, "BINARY_OR_CONTROL")
    stripped = text.strip()
    if not stripped:
        return Detection(None, "EMPTY")
    # Reserved prefixes prevent a broken structured document from falling back to CSV/TXT.
    if stripped.startswith(("{", "[")):
        return Detection("JSON", "RECOGNIZED") if _json(text) else Detection(None, "MALFORMED_JSON")
    if stripped.startswith("<"):
        return Detection("XML", "RECOGNIZED") if _xml(text) else Detection(None, "MALFORMED_XML")
    lines = text.splitlines()
    if lines and lines[0] == TXT_MARKER:
        if len(lines) >= 2 and any(line.strip() for line in lines[1:]) and all(len(line) <= 4096 for line in lines):
            return Detection("TXT", "RECOGNIZED")
        return Detection(None, "MALFORMED_TXT")
    dialects = [delimiter for delimiter in (",", ";", "\t") if _csv(text, delimiter)]
    if len(dialects) > 1:
        return Detection(None, "AMBIGUOUS")
    if dialects:
        return Detection("CSV", "RECOGNIZED")
    return Detection(None, "UNKNOWN")
