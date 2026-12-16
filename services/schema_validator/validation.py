import csv
import io
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from jsonschema import Draft202012Validator
from lxml import etree

from services.format_guard.detection import detect, _csv, TXT_MARKER
from .rules import Rules

SCHEMAS = Path(__file__).parent / "schemas"
JSON_VALIDATOR = Draft202012Validator(json.loads((SCHEMAS / "record.schema.json").read_text()))
XSD = etree.XMLSchema(etree.parse(str(SCHEMAS / "record.xsd")))


def validate(data: bytes, actual: str, rules: Rules) -> tuple[bool, str]:
    # Defense in depth: do not parse a signed but inconsistent content profile.
    if detect(data).actual_format != actual:
        return False, "PROFILE_INVALID"
    text = data.decode("utf-8-sig")
    try:
        if actual == "JSON":
            record = json.loads(text)
            if not JSON_VALIDATOR.is_valid(record):
                return False, "JSON_SCHEMA_INVALID"
            valid = record["value"] <= rules.max_value
        elif actual == "XML":
            parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
            root = etree.fromstring(data, parser)
            valid = XSD.validate(root) and bool(root.findtext("name", "").strip())
            valid = valid and Decimal(root.findtext("value")) <= rules.max_value
        elif actual == "CSV":
            delimiter = next(d for d in (",", ";", "\t") if _csv(text, d))
            reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
            if reader.fieldnames != ["id", "name", "value"]:
                return False, "CSV_COLUMNS_INVALID"
            seen = set()
            valid = True
            for row in reader:
                if not row["id"].isascii() or not row["id"].isdigit():
                    return False, "CSV_ID_INVALID"
                ident, value = int(row["id"]), Decimal(row["value"])
                if (not 1 <= ident <= 2147483647 or ident in seen or not row["name"].strip()
                        or len(row["name"]) > 200 or not value.is_finite() or not 0 <= value <= rules.max_value):
                    return False, "CSV_ROW_INVALID"
                seen.add(ident)
        elif actual == "TXT":
            lines = text.splitlines()
            valid = (lines[0] == TXT_MARKER and 1 <= len(lines[1:]) <= rules.txt_max_lines
                     and all(line.strip() and len(line) <= 1000 for line in lines[1:]))
        else:
            valid = False
        return (True, "SCHEMA_VALID") if valid else (False, "STRUCTURE_INVALID")
    except (ValueError, InvalidOperation, etree.LxmlError, csv.Error, StopIteration):
        return False, "STRUCTURE_INVALID"
