import pytest

from services.format_guard.detection import detect


@pytest.mark.parametrize("data,expected", [
    (b'{"id":1}', "JSON"), (b'[{"id":1}]', "JSON"), (b'{}', "JSON"),
    (b'\xef\xbb\xbf{"id":1}', "JSON"),
    ('{"name":"Иван"}'.encode(), "JSON"),
    (b'<record><id>1</id></record>', "XML"),
    (b'<?xml version="1.0" encoding="UTF-8"?><record/>', "XML"),
    (b'id,name\n1,Alice\n', "CSV"), (b'id;name\r\n1;Alice\r\n', "CSV"),
    (b'id\tname\n1\tAlice', "CSV"), (b'id,name\n1,"Alice, Bob"', "CSV"),
    (b'id,name\n1,"Alice\nBob"', "CSV"),
    (b'id,name\n1,"Alice ""A"""', "CSV"),
    (b'FORMATGUARD-TXT/1\nHello', "TXT"),
])
def test_recognized(data, expected):
    assert detect(data).actual_format == expected


@pytest.mark.parametrize("data,reason", [
    (b'', "EMPTY"), (b' \n\t', "EMPTY"), (b'\xef\xbb\xbf', "EMPTY"),
    (b'not automatically text', "UNKNOWN"), (b'42', "UNKNOWN"),
    (b'null', "UNKNOWN"), (b'"hello"', "UNKNOWN"), (b'\xff\xfe', "INVALID_ENCODING"),
    (b'a\x00b', "BINARY_OR_CONTROL"), (b'a\x7fb', "BINARY_OR_CONTROL"),
    (b'{"id":', "MALFORMED_JSON"), (b'{"id":1} garbage', "MALFORMED_JSON"),
    (b'{"id":1,"id":2}', "MALFORMED_JSON"), (b'{"v":NaN}', "MALFORMED_JSON"),
    (b'{"v":Infinity}', "MALFORMED_JSON"), (b'{"v":1e9999}', "MALFORMED_JSON"),
    (b'[' * 65 + b']' * 65, "MALFORMED_JSON"),
    (b'<x>' * 65 + b'</x>' * 65, "MALFORMED_XML"),
    (b'<record>', "MALFORMED_XML"),
    (b'<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>', "MALFORMED_XML"),
    (b'<!DOCTYPE r><r/>', "MALFORMED_XML"),
    (b'<?xml version="1.0" encoding="ISO-8859-1"?><r/>', "MALFORMED_XML"),
    (b'id,name\n1', "UNKNOWN"), (b'id,id\n1,2', "UNKNOWN"),
    (b'id,name', "UNKNOWN"), (b'id,name\n1,"broken', "UNKNOWN"),
    (b'id,name\n1,bro"ken', "UNKNOWN"),
    (b'a,b;c\n1,2;3', "AMBIGUOUS"),
    (b'FORMATGUARD-TXT/1\n', "MALFORMED_TXT"),
    (b'FORMATGUARD-TXT/1\n' + b'a' * 4097, "MALFORMED_TXT"),
])
def test_blocked(data, reason):
    result = detect(data)
    assert result.actual_format is None
    assert result.reason == reason


def test_size_boundary():
    assert detect(b'{}', max_bytes=2).actual_format == "JSON"
    assert detect(b'{}', max_bytes=1).reason == "SIZE_LIMIT"


def test_depth_boundary():
    assert detect(b'[' * 64 + b']' * 64).actual_format == "JSON"


def test_many_arbitrary_bytes_never_become_txt():
    import random
    rng = random.Random(50)
    for _ in range(500):
        assert detect(rng.randbytes(rng.randrange(1, 200))).actual_format != "TXT"
