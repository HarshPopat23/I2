"""Strict, bounded JSON input boundary. Parsing never confirms intent."""
import json
import math
from pathlib import Path

MAX_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 64
MAX_NODES = 100_000
MAX_INTEGER = 10**128 - 1


class ParseError(ValueError):
    """A stable error code; never includes the supplied document or its values."""

    def __init__(self, code, message, *, line=None, column=None):
        self.code = code
        self.line = line
        self.column = column
        super().__init__(f"{code}: {message}" + (
            f" (line {line}, column {column})" if line is not None else ""
        ))


def _utf8_size(value):
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise ParseError("invalid_unicode", "Invalid Unicode scalar value") from None


def check_json_value(value):
    """Check already-decoded data without coercion (including SDK inputs).

    The text parser has a separate exact byte limit. This walk bounds the
    in-memory value's text content, nesting and node count, and rejects cycles.
    """
    active = set()
    nodes = 0
    text_bytes = 0

    def visit(item, depth):
        nonlocal nodes, text_bytes
        nodes += 1
        if nodes > MAX_NODES:
            raise ParseError("node_limit", "Too many JSON values or keys")
        kind = type(item)
        if kind is str:
            if len(item) > MAX_BYTES - text_bytes:
                raise ParseError("size_limit", "JSON text content exceeds the limit")
            text_bytes += _utf8_size(item)
            if text_bytes > MAX_BYTES:
                raise ParseError("size_limit", "JSON text content exceeds the limit")
        elif kind is int:
            if abs(item) > MAX_INTEGER:
                raise ParseError("number_limit", "Integer exceeds the supported range")
        elif kind is float:
            if not math.isfinite(item):
                raise ParseError("nonfinite_number", "JSON numbers must be finite")
        elif kind is bool or item is None:
            pass
        elif kind in (dict, list):
            if depth >= MAX_DEPTH:
                raise ParseError("depth_limit", "JSON nesting exceeds the limit")
            identity = id(item)
            if identity in active:
                raise ParseError("cycle", "Cyclic data is not JSON")
            active.add(identity)
            try:
                if kind is dict:
                    for key, child in item.items():
                        if type(key) is not str:
                            raise ParseError("invalid_key", "JSON object keys must be strings")
                        visit(key, depth + 1)
                        visit(child, depth + 1)
                else:
                    for child in item:
                        visit(child, depth + 1)
            finally:
                active.remove(identity)
        else:
            raise ParseError("invalid_value", "Only JSON data types are supported")

    visit(value, 0)


def _check_text_depth(text):
    """Bound nesting before calling the recursive standard-library decoder."""
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise ParseError("depth_limit", "JSON nesting exceeds the limit")
        elif char in "]}":
            depth -= 1
    # The decoder, not this lightweight bound check, decides syntax validity.


def parse_json(data):
    """Parse exactly one UTF-8 JSON value with no defaults or repair."""
    if type(data) is bytes:
        if len(data) > MAX_BYTES:
            raise ParseError("size_limit", "JSON input exceeds the byte limit")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ParseError("invalid_unicode", "Input must be UTF-8") from None
    elif type(data) is str:
        if len(data) > MAX_BYTES or _utf8_size(data) > MAX_BYTES:
            raise ParseError("size_limit", "JSON input exceeds the byte limit")
        text = data
    else:
        raise ParseError("invalid_input", "Expected JSON text or UTF-8 bytes")

    _check_text_depth(text)

    def object_hook(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ParseError("duplicate_key", "Duplicate JSON object key")
            result[key] = value
        return result

    def integer(token):
        if len(token.lstrip("-")) > 128:
            raise ParseError("number_limit", "Integer exceeds the supported range")
        return int(token)

    def real(token):
        if len(token) > 256:
            raise ParseError("number_limit", "Number token exceeds the supported length")
        value = float(token)
        if not math.isfinite(value):
            raise ParseError("nonfinite_number", "Number exceeds the finite float range")
        if value == 0 and any(c in "123456789" for c in token.lower().split("e")[0]):
            raise ParseError("number_limit", "Nonzero number underflows the float range")
        return value

    def constant(_):
        raise ParseError("nonfinite_number", "JSON numbers must be finite")

    try:
        value = json.loads(text, object_pairs_hook=object_hook, parse_int=integer,
                           parse_float=real, parse_constant=constant)
    except json.JSONDecodeError as exc:
        raise ParseError("invalid_json", "Malformed or trailing JSON",
                         line=exc.lineno, column=exc.colno) from None
    except RecursionError:
        raise ParseError("depth_limit", "JSON nesting exceeds the limit") from None
    check_json_value(value)
    return value


def read_json(path):
    """Read a bounded file as binary so encoding and byte limits stay exact."""
    with Path(path).open("rb") as stream:
        return parse_json(stream.read(MAX_BYTES + 1))
