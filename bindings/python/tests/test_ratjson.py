"""Unit tests for the pure-stdlib ctypes ratjson bindings."""

from __future__ import annotations

import ctypes
import json
import os
import unittest
from unittest import mock

import ratjson


class TestRatJson(unittest.TestCase):
    def test_version_and_abi_layout(self) -> None:
        self.assertEqual(ratjson.version(), ratjson.VERSION)
        self.assertEqual(ratjson.version(), 0x000400)
        self.assertEqual(ratjson.ERR_DUPLICATE_KEY, 15)
        self.assertEqual(ratjson.ERR_INVALID_JSONPATH, 16)
        self.assertEqual(ratjson.OPT_REJECT_DUPLICATE_KEYS, 1)
        self.assertEqual(ratjson.DIFF_ADDED, 1)
        self.assertEqual(ratjson.DIFF_REMOVED, 2)
        self.assertEqual(ratjson.DIFF_CHANGED, 3)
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

    def test_reject_duplicate_keys(self) -> None:
        dup_direct = b'{"a": 1, "a": 2}'
        dup_escaped = rb'{"a": 1, "\u0061": 2}'
        nested_same = b'{"a": {"a": 1}, "b": {"a": 2}}'

        self.assertTrue(ratjson.validate(dup_direct))
        self.assertTrue(ratjson.validate(dup_escaped))
        self.assertFalse(ratjson.validate(dup_direct, reject_duplicate_keys=True))
        self.assertFalse(ratjson.validate(dup_escaped, reject_duplicate_keys=True))
        self.assertTrue(ratjson.validate(nested_same, reject_duplicate_keys=True))
        self.assertEqual(
            ratjson.loads(nested_same, reject_duplicate_keys=True),
            {"a": {"a": 1}, "b": {"a": 2}},
        )

        for payload in (dup_direct, dup_escaped):
            with self.assertRaises(ratjson.RatJsonError) as val_ctx:
                ratjson.validate_or_raise(payload, reject_duplicate_keys=True)
            self.assertEqual(val_ctx.exception.code, ratjson.ERR_DUPLICATE_KEY)
            self.assertGreater(val_ctx.exception.offset, 0)

            with self.assertRaises(ratjson.RatJsonError) as parse_ctx:
                ratjson.parse(payload, reject_duplicate_keys=True)
            self.assertEqual(parse_ctx.exception.code, ratjson.ERR_DUPLICATE_KEY)
            self.assertGreater(parse_ctx.exception.offset, 0)

            with self.assertRaises(ratjson.RatJsonError) as loads_ctx:
                ratjson.loads(payload, reject_duplicate_keys=True)
            self.assertEqual(loads_ctx.exception.code, ratjson.ERR_DUPLICATE_KEY)

            with self.assertRaises(ratjson.RatJsonError) as fmt_ctx:
                ratjson.fmt(payload, indent=0, reject_duplicate_keys=True)
            self.assertEqual(fmt_ctx.exception.code, ratjson.ERR_DUPLICATE_KEY)

    def test_max_depth_and_max_nodes_options(self) -> None:
        deep = b"[[[1]]]"
        self.assertFalse(ratjson.validate(deep, max_depth=2))
        self.assertTrue(ratjson.validate(deep, max_depth=3))
        self.assertTrue(ratjson.validate(deep, max_depth=0))
        with self.assertRaises(ratjson.RatJsonError) as depth_ctx:
            ratjson.validate_or_raise(deep, max_depth=2)
        self.assertEqual(depth_ctx.exception.code, ratjson.ERR_DEPTH_LIMIT)
        with self.assertRaises(ratjson.RatJsonError) as parse_depth_ctx:
            ratjson.parse(deep, max_depth=2)
        self.assertEqual(parse_depth_ctx.exception.code, ratjson.ERR_DEPTH_LIMIT)
        self.assertEqual(ratjson.loads(deep, max_depth=3), [[[1]]])
        self.assertEqual(ratjson.fmt(deep, max_depth=3), deep)

        arr = b"[1, 2, 3]"
        self.assertFalse(ratjson.validate(arr, max_nodes=3))
        self.assertTrue(ratjson.validate(arr, max_nodes=10))
        with self.assertRaises(ratjson.RatJsonError) as nodes_ctx:
            ratjson.parse(arr, max_nodes=3)
        self.assertEqual(nodes_ctx.exception.code, ratjson.ERR_NODE_LIMIT)

        with self.assertRaises(ValueError):
            ratjson.validate(b"1", max_depth=-1)
        with self.assertRaises(ValueError):
            ratjson.parse(b"1", max_nodes=-1)

    def test_get_many(self) -> None:
        payload = '{"a/b": [10, {"c~d": "hi\\n!"}], "k": true, "cn": "你好"}'.encode("utf-8")
        with ratjson.parse(payload) as doc:
            self.assertEqual(doc.get_many([]), [])
            self.assertEqual(
                doc.get_many(["", b"/a~1b/0", "/a~1b/1/c~0d", "/k", "/cn"]),
                [json.loads(payload), 10, "hi\n!", True, "你好"],
            )
            with self.assertRaises(ratjson.RatJsonError) as miss_ctx:
                doc.get_many(["/k", "/missing"])
            self.assertEqual(miss_ctx.exception.code, ratjson.ERR_NOT_FOUND)

            self.assertEqual(
                doc.get_many(["/k", "/missing", "/a~1b/9"], allow_missing=True),
                [True, None, None],
            )
            with self.assertRaises(ratjson.RatJsonError) as bad_ctx:
                doc.get_many(["relative"], allow_missing=True)
            self.assertEqual(bad_ctx.exception.code, ratjson.ERR_INVALID_POINTER)

        with self.assertRaises(ValueError):
            doc.get_many(["/k"])

    def test_diff(self) -> None:
        self.assertEqual(
            ratjson.diff('{"b": 1, "a": "\\u0061", "z": -0}', b'{ "a" : "a", "b": 1.0, "z": 0 }'),
            [],
        )
        changes = ratjson.diff(
            bytearray(b'{"keep": 1, "rm": 2, "chg": "old", "arr": [1, 2], "a/b~c": 3}'),
            b'{"keep": 1, "add": 4, "chg": "new", "arr": [1, 9, 3], "a/b~c": 5}',
        )
        by_path = {(entry["op"], entry["path"]) for entry in changes}
        self.assertIn(("add", "/add"), by_path)
        self.assertIn(("remove", "/rm"), by_path)
        self.assertIn(("replace", "/chg"), by_path)
        self.assertIn(("replace", "/arr/1"), by_path)
        self.assertIn(("add", "/arr/2"), by_path)
        self.assertIn(("replace", "/a~1b~0c"), by_path)

        with self.assertRaises(ratjson.RatJsonError):
            ratjson.diff(b"{bad", b"{}")
        with self.assertRaises(ratjson.RatJsonError):
            ratjson.diff(b"{}", b"[")

    def test_parse_i64_and_parse_f64(self) -> None:
        self.assertEqual(ratjson.parse_i64("0"), 0)
        self.assertEqual(ratjson.parse_i64(b"-0"), 0)
        self.assertEqual(ratjson.parse_i64(bytearray(b"-123")), -123)
        self.assertEqual(ratjson.parse_i64("9223372036854775807"), 9223372036854775807)
        self.assertEqual(ratjson.parse_i64("-9223372036854775808"), -9223372036854775808)

        for bad_int in (b"9223372036854775808", b"-9223372036854775809", b"1.5", b"abc", b""):
            with self.assertRaises(ratjson.RatJsonError, msg=repr(bad_int)):
                ratjson.parse_i64(bad_int)

        self.assertEqual(ratjson.parse_f64("0"), 0.0)
        self.assertAlmostEqual(ratjson.parse_f64(b"3.14159"), 3.14159)
        self.assertAlmostEqual(ratjson.parse_f64(bytearray(b"-2.5e-3")), -0.0025)
        self.assertEqual(ratjson.parse_f64("42"), 42.0)

        for bad_flt in (b"abc", b"", b"1e400"):
            with self.assertRaises(ratjson.RatJsonError, msg=repr(bad_flt)):
                ratjson.parse_f64(bad_flt)

    def test_jsonpath(self) -> None:
        payload = (
            '{'
            '"store": {'
            '"name": "books", '
            '"book": ['
            '{"title": "A", "price": 10}, '
            '{"title": "B", "price": 20}, '
            '{"title": "C", "price": 30}, '
            '{"title": "D", "price": 40}'
            ']'
            '}, '
            '"a.b": {"c\'d": 1, "e\\"f": 2, "nl\\n1": 3, "emoji": "\\uD83D\\uDE00"}, '
            '"deep": {"name": "outer", "nested": {"name": "inner"}}, '
            '"pair": {"a": {"a": {"b": 7}, "b": 8}}'
            '}'
        ).encode("utf-8")
        full = json.loads(payload)

        with ratjson.parse(payload) as doc:
            self.assertEqual(doc.jsonpath("$"), [full])
            self.assertEqual(doc.jsonpath_indices("$"), [0])
            self.assertEqual(doc.jsonpath(b"$.store.name"), ["books"])
            self.assertEqual(doc.jsonpath(bytearray(b"$.store.book[*].title")), ["A", "B", "C", "D"])
            self.assertEqual(doc.jsonpath("$.store.book.*"), full["store"]["book"])
            self.assertEqual(doc.jsonpath("$.store.name.*"), [])
            self.assertEqual(doc.jsonpath("$.store.book[0].price"), [10])
            self.assertEqual(doc.jsonpath("$.store.book[-1].title"), ["D"])
            self.assertEqual(doc.jsonpath("$.store.book[99]"), [])
            self.assertEqual(doc.jsonpath("$.store.book[-99]"), [])
            self.assertEqual(doc.jsonpath("$.store.book[1:3].title"), ["B", "C"])
            self.assertEqual(doc.jsonpath("$.store.book[:2].price"), [10, 20])
            self.assertEqual(doc.jsonpath("$.store.book[2:].price"), [30, 40])
            self.assertEqual(doc.jsonpath("$.store.book[-2:].title"), ["C", "D"])
            self.assertEqual(doc.jsonpath("$.store.book[:].price"), [10, 20, 30, 40])
            self.assertEqual(doc.jsonpath("$.store.book[3:1]"), [])
            self.assertEqual(doc.jsonpath("$['a.b'][\"c'd\"]"), [1])
            self.assertEqual(doc.jsonpath("$['a.b']['c\\'d']"), [1])
            self.assertEqual(doc.jsonpath("$['a.b'][\"e\\\"f\"]"), [2])
            self.assertEqual(doc.jsonpath("$['a.b']['nl\\n1']"), [3])
            self.assertEqual(doc.jsonpath("$['\\u0061.b'].emoji"), ["\U0001f600"])
            self.assertEqual(doc.jsonpath("$..name"), ["books", "outer", "inner"])
            self.assertEqual(doc.jsonpath("$.deep..['name']"), ["outer", "inner"])
            self.assertEqual(doc.jsonpath("$.store.book[0]..*"), ["A", 10])
            self.assertEqual(doc.jsonpath("$.store.book[0]..[*]"), ["A", 10])
            self.assertEqual(doc.jsonpath("$.pair..a..b"), [7, 8])
            self.assertEqual(doc.jsonpath("$.missing"), [])

            indices = doc.jsonpath_indices("$.store.book[*].price")
            self.assertEqual(len(indices), 4)
            self.assertEqual([doc.to_python(i) for i in indices], [10, 20, 30, 40])

            for bad in ("", "a", "$.", "$[", "$[?(@.x)]", "$[1:2:3]", "$['unclosed", "$[+1]", "$.bad key"):
                with self.assertRaises(ratjson.RatJsonError, msg=repr(bad)) as ctx:
                    doc.jsonpath(bad)
                self.assertEqual(ctx.exception.code, ratjson.ERR_INVALID_JSONPATH)

        with self.assertRaises(ValueError):
            doc.jsonpath("$")
        with self.assertRaises(ValueError):
            doc.jsonpath_indices("$")

        # Exercise >64-entry dynamic buffer growth path.
        big_arr = json.dumps(list(range(100))).encode("utf-8")
        self.assertEqual(ratjson.jsonpath(big_arr, "$[*]"), list(range(100)))
        self.assertEqual(ratjson.jsonpath(b'{"a":1,"b":2}', "$.*"), [1, 2])
        self.assertEqual(ratjson.jsonpath('{"cn":"你好"}', "$.cn"), ["你好"])

        with self.assertRaises(ratjson.RatJsonError) as dup_ctx:
            ratjson.jsonpath(b'{"a":1,"a":2}', "$.a", reject_duplicate_keys=True)
        self.assertEqual(dup_ctx.exception.code, ratjson.ERR_DUPLICATE_KEY)
        with self.assertRaises(ratjson.RatJsonError) as depth_ctx:
            ratjson.jsonpath(b"[[[1]]]", "$", max_depth=2)
        self.assertEqual(depth_ctx.exception.code, ratjson.ERR_DEPTH_LIMIT)
        with self.assertRaises(ratjson.RatJsonError) as nodes_ctx:
            ratjson.jsonpath(b"[1,2,3]", "$", max_nodes=3)
        self.assertEqual(nodes_ctx.exception.code, ratjson.ERR_NODE_LIMIT)

    def test_loads_input_types_and_errors(self) -> None:
        self.assertEqual(ratjson.loads(b'{"k": [1, -0, 2.5, "ok"]}'), {"k": [1, 0, 2.5, "ok"]})
        self.assertEqual(ratjson.loads(bytearray(b'{"b": "\\uD83D\\uDE00"}')), {"b": "\U0001f600"})
        self.assertEqual(ratjson.loads('{"cn": "你好"}'), {"cn": "你好"})
        with self.assertRaises(TypeError):
            ratjson.loads(123)  # type: ignore[arg-type]
        with self.assertRaises(ratjson.RatJsonError) as eof_ctx:
            ratjson.loads(b"")
        self.assertEqual(eof_ctx.exception.code, ratjson.ERR_UNEXPECTED_EOF)
        with self.assertRaises(ratjson.RatJsonError) as bad_ctx:
            ratjson.loads(b"{bad")
        self.assertEqual(bad_ctx.exception.code, ratjson.ERR_UNEXPECTED_BYTE)
        self.assertEqual(bad_ctx.exception.offset, 1)

    def test_loads_deep_nesting_500_arrays(self) -> None:
        depth = 500
        raw = (b"[" * depth) + b"7" + (b"]" * depth)
        val = ratjson.loads(raw)
        cur = val
        for _ in range(depth):
            self.assertIsInstance(cur, list)
            self.assertEqual(len(cur), 1)
            cur = cur[0]
        self.assertEqual(cur, 7)

    def test_c_ext_toggle_and_load_library_guard(self) -> None:
        self.assertIsInstance(ratjson.has_c_ext(), bool)
        for disabled_val in ("1", "true", "yes", "TRUE"):
            with mock.patch.dict(os.environ, {"RATJSON_NO_C_EXT": disabled_val}):
                self.assertFalse(ratjson.has_c_ext())
                self.assertEqual(ratjson.loads(b'{"mode": "ctypes"}'), {"mode": "ctypes"})
                with self.assertRaises(ratjson.RatJsonError) as ctx:
                    ratjson.loads(b"{bad")
                self.assertEqual(ctx.exception.code, ratjson.ERR_UNEXPECTED_BYTE)

        if not ratjson.has_c_ext():
            return

        # Warm the extension through the normal loads() path.
        self.assertEqual(ratjson.loads(b"[1, 2, 3]"), [1, 2, 3])
        cext = ratjson._get_c_ext()
        loaded_path = ratjson._locate_library(None)
        # Re-loading the same path is a safe no-op.
        cext.load_library(loaded_path)
        # Re-loading a different path must fail safely (libratjson.so is NODELETE).
        with self.assertRaises(RuntimeError):
            cext.load_library("/nonexistent/other_libratjson.so")
        # Explicit lib_path falls back cleanly to ctypes.
        if os.path.isfile(loaded_path):
            self.assertEqual(ratjson.loads(b'{"fb": 1}', lib_path=loaded_path), {"fb": 1})


if __name__ == "__main__":
    unittest.main()
