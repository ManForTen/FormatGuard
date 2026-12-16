from pathlib import Path

import pytest

from services.schema_validator.rules import Rules
from services.schema_validator.validation import validate

DEMO = Path(__file__).resolve().parents[2] / "demo"


@pytest.mark.parametrize("filename,actual", [("tc01_valid.json", "JSON"), ("tc02_xml_as_json.json", "XML"), ("valid.csv", "CSV"), ("valid.txt", "TXT")])
def test_valid_profiles(filename, actual):
    assert validate((DEMO / filename).read_bytes(), actual, Rules()) == (True, "SCHEMA_VALID")


@pytest.mark.parametrize("data,actual", [
    (b'{"unexpected":true}', "JSON"), (b'[{"id":1,"name":"A","value":1}]', "JSON"),
    (b'{"id":true,"name":"A","value":1}', "JSON"),
    (b'{"id":1,"name":" ","value":1}', "JSON"),
    (b'{"id":1,"name":"A","value":-1}', "JSON"),
    (b'<record><id>1</id></record>', "XML"),
    (b'<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>', "XML"),
    (b'id,name\n1,A', "CSV"), (b'id,name,value\n1,A,NaN', "CSV"),
    (b'id,name,value\n1,A,1\n1,B,2', "CSV"),
    (b'id,name,value\n1,,2', "CSV"), (b'id,name,value\n-1,A,2', "CSV"),
    (b'FORMATGUARD-TXT/1\nHello\n\nWorld', "TXT"),
    (b'FORMATGUARD-TXT/1\n' + b'x' * 1001, "TXT"),
    (b'ordinary text', "TXT"), (b'{}', "XML"),
])
def test_invalid_structure(data, actual):
    assert validate(data, actual, Rules())[0] is False


@pytest.mark.parametrize("filename,actual", [("tc01_valid.json", "JSON"), ("tc02_xml_as_json.json", "XML"), ("valid.csv", "CSV")])
def test_admin_numeric_limit(filename, actual):
    assert not validate((DEMO / filename).read_bytes(), actual, Rules(max_value=10))[0]


def test_admin_txt_limit():
    assert not validate(b'FORMATGUARD-TXT/1\nOne\nTwo', "TXT", Rules(txt_max_lines=1))[0]
