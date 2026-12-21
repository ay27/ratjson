"""Unit tests for the pure-stdlib ctypes ratjson bindings."""

from __future__ import annotations

import ctypes
import json
import os
import unittest

import ratjson


class TestRatJson(unittest.TestCase):
    def test_version_and_abi_layout(self) -> None:
        self.assertEqual(ratjson.version(), ratjson.VERSION)
        self.assertEqual(ratjson.version(), 0x000100)
        if ctypes.sizeof(ctypes.c_size_t) == 8:
            self.assertEqual(ctypes.sizeof(ratjson.RatJsonNode), 32)

    def test_validate_valid_and_invalid(self) -> None:
        self.assertTrue(ratjson.validate(b"null"))
        self.assertTrue(ratjson.validate("{\"a\": [1, 2, true, false, null]}"))
        self.assertTrue(ratjson.validate(bytearray(b"  42 \n\t\r")))
        self.assertFalse(ratjson.validate(b""))
        self.assertFalse(ratjson.validate(b"[1, 2,]"))
        self.assertFalse(ratjson.validate(b"01"))
        self.assertFalse(ratjson.validate(b"true false"))
        self.assertFalse(ratjson.validate(b"\xef\xbb\xbf{}"))

        with self.assertRaises(ratjson.RatJsonError) as ctx:
            ratjson.validate_or_raise(b"{\"ok\": 1, \"bad\": 01}")
        self.assertEqual(ctx.exception.code, ratjson.ERR_INVALID_NUMBER)
        self.assertGreater(ctx.exception.offset, 0)
        self.assertIn("byte offset", str(ctx.exception))

    def test_validate_error_codes(self) -> None:
        with self.assertRaises(ratjson.RatJsonError) as eof_ctx:
            ratjson.validate_or_raise(b"")
        self.assertEqual(eof_ctx.exception.code, ratjson.ERR_UNEXPECTED_EOF)

        with self.assertRaises(ratjson.RatJsonError) as trail_ctx:
            ratjson.validate_or_raise(b"123 456")
        self.assertEqual(trail_ctx.exception.code, ratjson.ERR_TRAILING_DATA)
        self.assertEqual(trail_ctx.exception.offset, 4)

        with self.assertRaises(ratjson.RatJsonError) as lit_ctx:
            ratjson.validate_or_raise(b"truX")
        self.assertEqual(lit_ctx.exception.code, ratjson.ERR_INVALID_LITERAL)

        with self.assertRaises(ratjson.RatJsonError) as esc_ctx:
            ratjson.validate_or_raise(b'"\\x20"')
        self.assertEqual(esc_ctx.exception.code, ratjson.ERR_INVALID_ESCAPE)

        with self.assertRaises(ratjson.RatJsonError) as ctrl_ctx:
            ratjson.validate_or_raise(b'"a\x01b"')
        self.assertEqual(ctrl_ctx.exception.code, ratjson.ERR_CONTROL_CHAR)

        with self.assertRaises(ratjson.RatJsonError) as utf8_ctx:
            ratjson.validate_or_raise(b'"\xff"')
        self.assertEqual(utf8_ctx.exception.code, ratjson.ERR_INVALID_UTF8)

    def test_primitives_and_nested(self) -> None:
        cases = [
            b"null",
            b"true",
            b"false",
            b"0",
            b"-0",
            b"12345678901234567890",
            b"-42",
            b"3.14159",
            b"1e10",
            b"-2.5E-3",
            b'""',
            b'"hello world"',
            b"[]",
            b"{}",
            b'{"a": [1, {"b": [true, false, null, "x"]}], "empty": {}}',
        ]
        for raw in cases:
            self.assertEqual(ratjson.loads(raw), json.loads(raw), msg=repr(raw))
            self.assertEqual(ratjson.loads(raw.decode("utf-8")), json.loads(raw))

    def test_negative_zero_float_and_int(self) -> None:
        self.assertIs(type(ratjson.loads(b"42")), int)
        self.assertIs(type(ratjson.loads(b"42.0")), float)
        self.assertIs(type(ratjson.loads(b"1e2")), float)
        self.assertEqual(ratjson.loads(b"-0"), 0)
        self.assertIs(type(ratjson.loads(b"-0")), int)

    def test_escapes_and_surrogates(self) -> None:
        raw = rb'{"quote":"\"\\\/\b\f\n\r\t","bmp":"\u0041\u4e2d","emoji":"\uD83D\uDE00"}'
        parsed = ratjson.loads(raw)
        self.assertEqual(parsed, json.loads(raw))
        self.assertEqual(parsed["emoji"], "\U0001f600")
        self.assertEqual(parsed["bmp"], "A\u4e2d")

        self.assertEqual(ratjson.unescape(rb"plain"), b"plain")
        self.assertEqual(ratjson.unescape(b""), b"")
        self.assertEqual(ratjson.unescape(rb"\uD83D\uDE00"), "\U0001f600".encode("utf-8"))
        self.assertEqual(ratjson.unescape(rb"a\nb\tc"), b"a\nb\tc")

        with self.assertRaises(ratjson.RatJsonError) as ctx:
            ratjson.unescape(rb"\uD800")
        self.assertEqual(ctx.exception.code, ratjson.ERR_INVALID_SURROGATE)

    def test_json_pointer_get_and_get_raw(self) -> None:
        payload = rb'{"a/b": [10, {"c~d": "val\nue"}], "m~n": true, "": "empty_key", "nested": {"x": 99}}'
        with ratjson.parse(payload) as doc:
            self.assertEqual(doc.get(""), json.loads(payload))
            self.assertEqual(doc.get(b""), json.loads(payload))
            self.assertEqual(doc.get("/a~1b/0"), 10)
            self.assertEqual(doc.get("/a~1b/1/c~0d"), "val\nue")
            self.assertEqual(doc.get("/m~0n"), True)
            self.assertEqual(doc.get("/"), "empty_key")
            self.assertEqual(doc.get("/nested"), {"x": 99})

            self.assertEqual(doc.get_raw("/a~1b/0"), b"10")
            self.assertEqual(doc.get_raw("/a~1b/1/c~0d"), rb'"val\nue"')
            self.assertEqual(doc.get_raw("/m~0n"), b"true")
            self.assertEqual(doc.get_raw("/nested"), b'{"x":99}')

            with self.assertRaises(ratjson.RatJsonError) as miss:
                doc.get("/missing")
            self.assertEqual(miss.exception.code, ratjson.ERR_NOT_FOUND)

            with self.assertRaises(ratjson.RatJsonError) as bad_ptr:
                doc.get("no_leading_slash")
            self.assertEqual(bad_ptr.exception.code, ratjson.ERR_INVALID_POINTER)

            with self.assertRaises(ratjson.RatJsonError) as bad_esc:
                doc.get("/bad~2esc")
            self.assertEqual(bad_esc.exception.code, ratjson.ERR_INVALID_POINTER)

            with self.assertRaises(ratjson.RatJsonError) as oob_idx:
                doc.get("/a~1b/5")
            self.assertEqual(oob_idx.exception.code, ratjson.ERR_NOT_FOUND)

    def test_fmt_compact_and_pretty(self) -> None:
        raw = b'{  "a" : [ 1 ,  2 ], "b":  "hi" }'
        self.assertEqual(ratjson.fmt(raw, indent=0), b'{"a":[1,2],"b":"hi"}')
        pretty = ratjson.fmt(raw, indent=2)
        self.assertIn(b"\n  \"a\": [", pretty)
        self.assertEqual(json.loads(pretty), json.loads(raw))

        with ratjson.parse(raw) as doc:
            self.assertEqual(doc.fmt(0, indent=0), b'{"a":[1,2],"b":"hi"}')
            pretty4 = doc.fmt(0, indent=4)
            self.assertIn(b'\n    "a": [', pretty4)
            self.assertIn(b"\n        1", pretty4)
            self.assertEqual(json.loads(pretty4), json.loads(raw))

    def test_deep_nesting_500_arrays(self) -> None:
        depth = 500
        raw = (b"[" * depth) + b"42" + (b"]" * depth)
        self.assertTrue(ratjson.validate(raw))
        with ratjson.parse(raw) as doc:
            self.assertEqual(doc.max_depth, depth)
            self.assertEqual(doc.node_count, depth * 2 + 1)
            val = doc.to_python()
        cur = val
        for _ in range(depth):
            self.assertIsInstance(cur, list)
            self.assertEqual(len(cur), 1)
            cur = cur[0]
        self.assertEqual(cur, 42)

    def test_document_lifecycle_and_double_close(self) -> None:
        doc = ratjson.parse(bytearray(b'{"k": [1, 2, 3]}'))
        self.assertFalse(doc.closed)
        self.assertGreater(doc.node_count, 0)
        self.assertEqual(doc.max_depth, 2)
        self.assertEqual(doc.get("/k/2"), 3)
        doc.close()
        self.assertTrue(doc.closed)
        doc.close()  # idempotent
        with self.assertRaises(ValueError):
            doc.get("/k")
        with self.assertRaises(ValueError):
            doc.to_python()
        with self.assertRaises(ValueError):
            doc.fmt()

    def test_str_input_and_bytearray_mutation_isolation(self) -> None:
        buf = bytearray(b'{"msg": "immutable"}')
        doc = ratjson.parse(buf)
        buf[:] = b"X" * len(buf)
        try:
            self.assertEqual(doc.get("/msg"), "immutable")
        finally:
            doc.close()

        self.assertEqual(ratjson.loads('{"cn": "你好"}'), {"cn": "你好"})

    def test_explicit_lib_path_and_missing(self) -> None:
        lib_path = os.environ.get("RATJSON_LIB")
        if lib_path:
            self.assertEqual(ratjson.version(lib_path=lib_path), ratjson.VERSION)
        with self.assertRaises(FileNotFoundError):
            ratjson.version(lib_path="/nonexistent/libratjson.so")

    def test_iter_children(self) -> None:
        with ratjson.parse(b'[[1, 2], 3, {"a": 4}]') as doc:
            children = list(doc.iter_children(0))
            self.assertEqual(len(children), 3)
            self.assertEqual([doc.to_python(i) for i in children], [[1, 2], 3, {"a": 4}])


if __name__ == "__main__":
    unittest.main()
