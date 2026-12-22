"""Zero-dependency Python bindings for libratjson.so (ctypes with optional _ratjson_c acceleration)."""

from __future__ import annotations

import ctypes
import json
import os
import re
import struct
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "VERSION",
    "TAG_NULL",
    "TAG_FALSE",
    "TAG_TRUE",
    "TAG_NUMBER",
    "TAG_STRING",
    "TAG_KEY",
    "TAG_ARRAY_START",
    "TAG_ARRAY_END",
    "TAG_OBJECT_START",
    "TAG_OBJECT_END",
    "FLAG_HAS_ESCAPE",
    "FLAG_IS_FLOAT",
    "ERR_OK",
    "ERR_UNEXPECTED_EOF",
    "ERR_UNEXPECTED_BYTE",
    "ERR_TRAILING_DATA",
    "ERR_INVALID_UTF8",
    "ERR_INVALID_ESCAPE",
    "ERR_INVALID_SURROGATE",
    "ERR_CONTROL_CHAR",
    "ERR_INVALID_NUMBER",
    "ERR_INVALID_LITERAL",
    "ERR_DEPTH_LIMIT",
    "ERR_NODE_LIMIT",
    "ERR_INVALID_POINTER",
    "ERR_NULL_POINTER",
    "ERR_NOT_FOUND",
    "ERR_DUPLICATE_KEY",
    "ERR_INVALID_JSONPATH",
    "OPT_REJECT_DUPLICATE_KEYS",
    "DIFF_ADDED",
    "DIFF_REMOVED",
    "DIFF_CHANGED",
    "RatJsonError",
    "RatJsonNode",
    "Document",
    "version",
    "validate",
    "validate_or_raise",
    "parse",
    "unescape",
    "loads",
    "fmt",
    "diff",
    "jsonpath",
    "parse_i64",
    "parse_f64",
    "has_c_ext",
]

VERSION = 0x000400

TAG_NULL = 0
TAG_FALSE = 1
TAG_TRUE = 2
TAG_NUMBER = 3
TAG_STRING = 4
TAG_KEY = 5
TAG_ARRAY_START = 6
TAG_ARRAY_END = 7
TAG_OBJECT_START = 8
TAG_OBJECT_END = 9

FLAG_HAS_ESCAPE = 1
FLAG_IS_FLOAT = 1

ERR_OK = 0
ERR_UNEXPECTED_EOF = 1
ERR_UNEXPECTED_BYTE = 2
ERR_TRAILING_DATA = 3
ERR_INVALID_UTF8 = 4
ERR_INVALID_ESCAPE = 5
ERR_INVALID_SURROGATE = 6
ERR_CONTROL_CHAR = 7
ERR_INVALID_NUMBER = 8
ERR_INVALID_LITERAL = 9
ERR_DEPTH_LIMIT = 10
ERR_NODE_LIMIT = 11
ERR_INVALID_POINTER = 12
ERR_NULL_POINTER = 13
ERR_NOT_FOUND = 14
ERR_DUPLICATE_KEY = 15
ERR_INVALID_JSONPATH = 16

OPT_REJECT_DUPLICATE_KEYS = 1

DIFF_ADDED = 1
DIFF_REMOVED = 2
DIFF_CHANGED = 3

_ERROR_MESSAGES = {
    ERR_OK: "ok",
    ERR_UNEXPECTED_EOF: "unexpected end of input",
    ERR_UNEXPECTED_BYTE: "unexpected byte",
    ERR_TRAILING_DATA: "trailing data after JSON value",
    ERR_INVALID_UTF8: "invalid UTF-8 sequence",
    ERR_INVALID_ESCAPE: "invalid escape sequence",
    ERR_INVALID_SURROGATE: "invalid UTF-16 surrogate",
    ERR_CONTROL_CHAR: "unescaped control character in string",
    ERR_INVALID_NUMBER: "invalid number",
    ERR_INVALID_LITERAL: "invalid literal",
    ERR_DEPTH_LIMIT: "nesting depth limit exceeded",
    ERR_NODE_LIMIT: "node count limit exceeded",
    ERR_INVALID_POINTER: "invalid JSON pointer",
    ERR_NULL_POINTER: "null pointer with non-zero length",
    ERR_NOT_FOUND: "JSON pointer target not found",
    ERR_DUPLICATE_KEY: "duplicate key in object",
    ERR_INVALID_JSONPATH: "invalid JSONPath expression",
}

_FRAME_ARRAY = 0
_FRAME_OBJECT = 1

_NODE_STRUCT = struct.Struct("<BBHIQQQ")
_NODE_SIZE = 32


class RatJsonError(ValueError):
    """Error raised when libratjson reports a parse, validation, or query failure."""

    def __init__(self, code: int, offset: int = 0, message: str | None = None) -> None:
        self.code = int(code)
        self.offset = int(offset)
        detail = message if message is not None else _ERROR_MESSAGES.get(self.code, "unknown error")
        self.message = detail
        super().__init__(f"ratjson error {self.code} ({detail}) at byte offset {self.offset}")


class RatJsonNode(ctypes.Structure):
    """C-ABI mirror of Rust/Rattle TapeNode (32 bytes on x86_64-linux)."""

    _fields_ = [
        ("tag", ctypes.c_uint8),
        ("flags", ctypes.c_uint8),
        ("pad", ctypes.c_uint16),
        ("count", ctypes.c_uint32),
        ("start", ctypes.c_size_t),
        ("end", ctypes.c_size_t),
        ("extra", ctypes.c_size_t),
    ]


_IS_FAST_NODE_ABI = (
    sys.byteorder == "little"
    and ctypes.sizeof(ctypes.c_size_t) == 8
    and ctypes.sizeof(RatJsonNode) == _NODE_SIZE
)

_LIB_CACHE: dict[str, ctypes.CDLL] = {}
_C_EXT_UNSET = object()
_C_EXT_MOD: Any = _C_EXT_UNSET
_C_EXT_LOADED_PATH: str | None = None
_DEFAULT_LIB_PATH: str | None = None
_C_EXT_ERR_RE = re.compile(r"^ratjson error (\d+) at byte offset (\d+)$")


def _c_ext_disabled() -> bool:
    return os.environ.get("RATJSON_NO_C_EXT", "").strip().lower() in ("1", "true", "yes")


def _get_c_ext() -> Any:
    global _C_EXT_MOD
    if _c_ext_disabled():
        return None
    if _C_EXT_MOD is _C_EXT_UNSET:
        mod: Any = None
        try:
            from . import _ratjson_c as mod  # type: ignore[attr-defined]
        except ImportError:
            try:
                import _ratjson_c as mod  # type: ignore[import-not-found]
            except ImportError:
                mod = None
        if mod is not None and (not hasattr(mod, "load_library") or not hasattr(mod, "loads")):
            mod = None
        _C_EXT_MOD = mod
    return _C_EXT_MOD


def has_c_ext() -> bool:
    """Return True when the optional _ratjson_c extension is available and enabled."""
    return _get_c_ext() is not None


def _ensure_c_ext_loaded(cext: Any, resolved: str) -> bool:
    global _C_EXT_LOADED_PATH
    if _C_EXT_LOADED_PATH is not None:
        return _C_EXT_LOADED_PATH == resolved
    cext.load_library(resolved)
    _C_EXT_LOADED_PATH = resolved
    return True


def _locate_library(lib_path: str | os.PathLike[str] | None = None) -> str:
    global _DEFAULT_LIB_PATH
    if lib_path is not None:
        candidate = Path(lib_path)
        if not candidate.is_file():
            raise FileNotFoundError(f"libratjson shared library not found at {candidate}")
        return str(candidate.resolve())

    env_path = os.environ.get("RATJSON_LIB")
    if env_path:
        candidate = Path(env_path)
        if candidate.is_file():
            return str(candidate.resolve())

    pkg_dir = Path(__file__).resolve().parent
    pkg_candidate = pkg_dir / "libratjson.so"
    if pkg_candidate.is_file():
        resolved = str(pkg_candidate.resolve())
        if not env_path:
            _DEFAULT_LIB_PATH = resolved
        return resolved

    if len(pkg_dir.parents) >= 3:
        repo_candidate = pkg_dir.parents[2] / "bazel-bin" / "crates" / "json_ffi" / "libratjson.so"
        if repo_candidate.is_file():
            resolved = str(repo_candidate.resolve())
            if not env_path:
                _DEFAULT_LIB_PATH = resolved
            return resolved

    if not env_path:
        _DEFAULT_LIB_PATH = "libratjson.so"
    return "libratjson.so"


def _configure_lib(lib: ctypes.CDLL) -> ctypes.CDLL:
    c_void_p = ctypes.c_void_p
    c_size_t = ctypes.c_size_t
    c_uint32 = ctypes.c_uint32

    lib.ratjson_version.argtypes = []
    lib.ratjson_version.restype = c_uint32

    lib.ratjson_validate.argtypes = [c_void_p, c_size_t, ctypes.POINTER(c_size_t)]
    lib.ratjson_validate.restype = c_uint32

    lib.ratjson_parse.argtypes = [
        c_void_p,
        c_size_t,
        ctypes.POINTER(c_uint32),
        ctypes.POINTER(c_size_t),
    ]
    lib.ratjson_parse.restype = c_void_p

    lib.ratjson_doc_free.argtypes = [c_void_p]
    lib.ratjson_doc_free.restype = None

    lib.ratjson_doc_node_count.argtypes = [c_void_p]
    lib.ratjson_doc_node_count.restype = c_size_t

    lib.ratjson_doc_max_depth.argtypes = [c_void_p]
    lib.ratjson_doc_max_depth.restype = c_size_t

    lib.ratjson_doc_nodes_ptr.argtypes = [c_void_p]
    lib.ratjson_doc_nodes_ptr.restype = ctypes.POINTER(RatJsonNode)

    lib.ratjson_query_pointer.argtypes = [
        c_void_p,
        c_void_p,
        c_size_t,
        c_void_p,
        c_size_t,
        ctypes.POINTER(c_size_t),
    ]
    lib.ratjson_query_pointer.restype = c_uint32

    lib.ratjson_unescape.argtypes = [c_void_p, c_size_t, ctypes.POINTER(c_void_p)]
    lib.ratjson_unescape.restype = c_uint32

    lib.ratjson_format.argtypes = [
        c_void_p,
        c_void_p,
        c_size_t,
        c_size_t,
        c_uint32,
        ctypes.POINTER(c_void_p),
    ]
    lib.ratjson_format.restype = c_uint32

    lib.ratjson_buf_ptr.argtypes = [c_void_p]
    lib.ratjson_buf_ptr.restype = c_void_p

    lib.ratjson_buf_len.argtypes = [c_void_p]
    lib.ratjson_buf_len.restype = c_size_t

    lib.ratjson_buf_free.argtypes = [c_void_p]
    lib.ratjson_buf_free.restype = None

    lib.ratjson_validate_with_options.argtypes = [
        c_void_p,
        c_size_t,
        c_size_t,
        c_size_t,
        c_uint32,
        ctypes.POINTER(c_size_t),
    ]
    lib.ratjson_validate_with_options.restype = c_uint32

    lib.ratjson_parse_with_options.argtypes = [
        c_void_p,
        c_size_t,
        c_size_t,
        c_size_t,
        c_uint32,
        ctypes.POINTER(c_uint32),
        ctypes.POINTER(c_size_t),
    ]
    lib.ratjson_parse_with_options.restype = c_void_p

    lib.ratjson_query_many.argtypes = [
        c_void_p,
        c_void_p,
        c_size_t,
        ctypes.POINTER(c_void_p),
        ctypes.POINTER(c_size_t),
        c_size_t,
        ctypes.POINTER(c_size_t),
        ctypes.POINTER(c_uint32),
    ]
    lib.ratjson_query_many.restype = c_uint32

    lib.ratjson_diff.argtypes = [
        c_void_p,
        c_size_t,
        c_void_p,
        c_size_t,
        ctypes.POINTER(c_uint32),
        ctypes.POINTER(c_void_p),
    ]
    lib.ratjson_diff.restype = c_uint32

    lib.ratjson_parse_i64.argtypes = [
        c_void_p,
        c_size_t,
        ctypes.POINTER(ctypes.c_int64),
    ]
    lib.ratjson_parse_i64.restype = c_uint32

    lib.ratjson_parse_f64.argtypes = [
        c_void_p,
        c_size_t,
        ctypes.POINTER(ctypes.c_double),
    ]
    lib.ratjson_parse_f64.restype = c_uint32

    lib.ratjson_query_jsonpath.argtypes = [
        c_void_p,
        c_void_p,
        c_size_t,
        c_void_p,
        c_size_t,
        ctypes.POINTER(c_size_t),
        c_size_t,
        ctypes.POINTER(c_size_t),
    ]
    lib.ratjson_query_jsonpath.restype = c_uint32

    return lib


def _get_lib(lib_path: str | os.PathLike[str] | None = None) -> ctypes.CDLL:
    resolved = _locate_library(lib_path)
    cached = _LIB_CACHE.get(resolved)
    if cached is not None:
        return cached
    loaded = _configure_lib(ctypes.CDLL(resolved))
    _LIB_CACHE[resolved] = loaded
    return loaded


def _to_bytes(data: bytes | bytearray | str) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, bytearray):
        return bytes(data)
    if isinstance(data, str):
        return data.encode("utf-8")
    raise TypeError(f"Expected bytes, bytearray, or str, got {type(data).__name__}")


def _build_options(max_depth: int, max_nodes: int, reject_duplicate_keys: bool) -> tuple[int, int, int]:
    if max_depth < 0:
        raise ValueError("max_depth must be non-negative")
    if max_nodes < 0:
        raise ValueError("max_nodes must be non-negative")
    flags = OPT_REJECT_DUPLICATE_KEYS if reject_duplicate_keys else 0
    return max_depth, max_nodes, flags


def _buf_arg(data: bytes) -> tuple[bytes | None, int]:
    length = len(data)
    if length == 0:
        return None, 0
    return data, length


def _consume_buf(lib: ctypes.CDLL, buf_ptr: ctypes.c_void_p) -> bytes:
    handle = buf_ptr.value
    if not handle:
        raise RatJsonError(ERR_NULL_POINTER, 0, "null output buffer returned by libratjson")
    try:
        out_len = int(lib.ratjson_buf_len(handle))
        if out_len == 0:
            return b""
        out_ptr = lib.ratjson_buf_ptr(handle)
        if not out_ptr:
            raise RatJsonError(ERR_NULL_POINTER, 0, "null buffer data pointer returned by libratjson")
        return ctypes.string_at(out_ptr, out_len)
    finally:
        lib.ratjson_buf_free(handle)


def _unescape_raw(lib: ctypes.CDLL, raw: bytes) -> bytes:
    ptr, length = _buf_arg(raw)
    out_buf = ctypes.c_void_p()
    err = int(lib.ratjson_unescape(ptr, length, ctypes.byref(out_buf)))
    if err != ERR_OK:
        raise RatJsonError(err, 0)
    return _consume_buf(lib, out_buf)


class Document:
    """Parsed JSON tape backed by libratjson.so and its immutable input bytes."""

    __slots__ = (
        "_lib",
        "_doc",
        "_data",
        "_node_count",
        "_max_depth",
        "_nodes_ptr",
        "_tape_buf",
        "_closed",
    )

    def __init__(self, lib: ctypes.CDLL, doc_handle: int, data: bytes) -> None:
        self._lib = lib
        self._doc: int | None = doc_handle
        # Retain an immutable reference so zero-copy tape spans stay valid.
        self._data = data
        self._node_count = int(lib.ratjson_doc_node_count(doc_handle))
        self._max_depth = int(lib.ratjson_doc_max_depth(doc_handle))
        self._closed = False
        if self._node_count > 0:
            nodes_ptr = lib.ratjson_doc_nodes_ptr(doc_handle)
            self._nodes_ptr: Any = nodes_ptr
            if _IS_FAST_NODE_ABI and nodes_ptr:
                addr = ctypes.cast(nodes_ptr, ctypes.c_void_p).value
                self._tape_buf: Any = (
                    (ctypes.c_char * (self._node_count * _NODE_SIZE)).from_address(addr)
                    if addr
                    else None
                )
            else:
                self._tape_buf = None
        else:
            self._nodes_ptr = None
            self._tape_buf = None

    @property
    def node_count(self) -> int:
        return self._node_count

    @property
    def max_depth(self) -> int:
        return self._max_depth

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Release the native tape handle. Safe to call multiple times."""
        doc = getattr(self, "_doc", None)
        if doc is not None:
            self._doc = None
            self._nodes_ptr = None
            self._tape_buf = None
            self._closed = True
            self._lib.ratjson_doc_free(doc)

    def __enter__(self) -> Document:
        self._require_open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _require_open(self) -> int:
        doc = self._doc
        if doc is None or self._closed:
            raise ValueError("Document is closed")
        return doc

    def _read_node(self, idx: int) -> tuple[int, int, int, int, int]:
        if self._tape_buf is not None:
            tag, flags, _pad, _count, start, end, extra = _NODE_STRUCT.unpack_from(
                self._tape_buf, idx * _NODE_SIZE
            )
            return tag, flags, start, end, extra
        node = self._nodes_ptr[idx]
        return int(node.tag), int(node.flags), int(node.start), int(node.end), int(node.extra)

    def _query_pointer(self, pointer: str | bytes | bytearray) -> int:
        doc = self._require_open()
        ptr_bytes = _to_bytes(pointer)
        data_arg, data_len = _buf_arg(self._data)
        p_arg, p_len = _buf_arg(ptr_bytes)
        out_idx = ctypes.c_size_t(0)
        err = int(
            self._lib.ratjson_query_pointer(
                doc, data_arg, data_len, p_arg, p_len, ctypes.byref(out_idx)
            )
        )
        if err != ERR_OK:
            raise RatJsonError(err, 0)
        return int(out_idx.value)

    def get(self, pointer: str | bytes | bytearray) -> Any:
        """Query an RFC 6901 JSON Pointer and materialize only the matched subtree."""
        idx = self._query_pointer(pointer)
        return self.to_python(idx)

    def get_many(
        self,
        pointers: Sequence[str | bytes | bytearray],
        allow_missing: bool = False,
    ) -> list[Any]:
        """Query multiple RFC 6901 JSON Pointers in a single FFI call."""
        doc = self._require_open()
        ptr_list = list(pointers)
        count = len(ptr_list)
        if count == 0:
            return []

        data_arg, data_len = _buf_arg(self._data)
        ptrs_arr = (ctypes.c_void_p * count)()
        lens_arr = (ctypes.c_size_t * count)()
        out_indices = (ctypes.c_size_t * count)()
        out_codes = (ctypes.c_uint32 * count)()
        # Keep temporary C buffers alive for the duration of the FFI call.
        keepalive: list[Any] = []
        for i, ptr in enumerate(ptr_list):
            raw_ptr = _to_bytes(ptr)
            p_len = len(raw_ptr)
            lens_arr[i] = p_len
            if p_len == 0:
                ptrs_arr[i] = None
            else:
                buf = ctypes.create_string_buffer(raw_ptr, p_len)
                keepalive.append(buf)
                ptrs_arr[i] = ctypes.addressof(buf)

        err = int(
            self._lib.ratjson_query_many(
                doc,
                data_arg,
                data_len,
                ptrs_arr,
                lens_arr,
                count,
                out_indices,
                out_codes,
            )
        )
        if err != ERR_OK:
            raise RatJsonError(err, 0)

        results: list[Any] = []
        for i in range(count):
            code = int(out_codes[i])
            if code == ERR_OK:
                idx = int(out_indices[i])
                if idx >= self._node_count:
                    raise IndexError(
                        f"node index {idx} out of range (node_count={self._node_count})"
                    )
                results.append(self.to_python(idx))
            elif allow_missing and code == ERR_NOT_FOUND:
                results.append(None)
            else:
                raise RatJsonError(code, 0)
        return results

    def get_raw(self, pointer: str | bytes | bytearray) -> bytes:
        """Query an RFC 6901 JSON Pointer and return raw JSON bytes for the node."""
        idx = self._query_pointer(pointer)
        if idx >= self._node_count:
            raise IndexError(f"node index {idx} out of range (node_count={self._node_count})")
        tag, _flags, start, end, _extra = self._read_node(idx)
        if tag in (TAG_STRING, TAG_KEY):
            return b'"' + self._data[start:end] + b'"'
        if tag in (TAG_NULL, TAG_FALSE, TAG_TRUE, TAG_NUMBER):
            return self._data[start:end]
        return self.fmt(idx, indent=0)

    def jsonpath_indices(self, expr: str | bytes | bytearray) -> list[int]:
        """Query a JSONPath expression and return matching tape node indices."""
        doc = self._require_open()
        expr_bytes = _to_bytes(expr)
        data_arg, data_len = _buf_arg(self._data)
        e_arg, e_len = _buf_arg(expr_bytes)
        cap = 64
        out_buf = (ctypes.c_size_t * cap)()
        out_count = ctypes.c_size_t(0)
        err = int(
            self._lib.ratjson_query_jsonpath(
                doc, data_arg, data_len, e_arg, e_len, out_buf, cap, ctypes.byref(out_count)
            )
        )
        if err != ERR_OK:
            raise RatJsonError(err, 0)
        count = int(out_count.value)
        if count == 0:
            return []
        if count > cap:
            cap = count
            out_buf = (ctypes.c_size_t * cap)()
            out_count = ctypes.c_size_t(0)
            err = int(
                self._lib.ratjson_query_jsonpath(
                    doc, data_arg, data_len, e_arg, e_len, out_buf, cap, ctypes.byref(out_count)
                )
            )
            if err != ERR_OK:
                raise RatJsonError(err, 0)
            count = int(out_count.value)
            if count > cap:
                raise RatJsonError(ERR_NODE_LIMIT, 0, "JSONPath result count exceeded buffer")
        node_count = self._node_count
        indices: list[int] = []
        for i in range(count):
            idx = int(out_buf[i])
            if idx >= node_count:
                raise IndexError(f"node index {idx} out of range (node_count={node_count})")
            indices.append(idx)
        return indices

    def jsonpath(self, expr: str | bytes | bytearray) -> list[Any]:
        """Query a JSONPath expression and materialize all matched subtrees."""
        return [self.to_python(idx) for idx in self.jsonpath_indices(expr)]

    def fmt(self, node_idx: int = 0, indent: int = 0) -> bytes:
        """Format the subtree rooted at node_idx (indent=0 produces compact JSON)."""
        doc = self._require_open()
        if node_idx < 0 or node_idx >= self._node_count:
            raise IndexError(f"node index {node_idx} out of range (node_count={self._node_count})")
        if indent < 0:
            raise ValueError("indent must be non-negative")
        data_arg, data_len = _buf_arg(self._data)
        out_buf = ctypes.c_void_p()
        err = int(
            self._lib.ratjson_format(
                doc, data_arg, data_len, node_idx, indent, ctypes.byref(out_buf)
            )
        )
        if err != ERR_OK:
            raise RatJsonError(err, 0)
        return _consume_buf(self._lib, out_buf)

    def to_python(self, node_idx: int = 0) -> Any:
        """Iteratively materialize the subtree rooted at node_idx into Python values."""
        self._require_open()
        node_count = self._node_count
        if node_idx < 0 or node_idx >= node_count:
            raise IndexError(f"node index {node_idx} out of range (node_count={node_count})")

        data = self._data
        lib = self._lib
        tape_buf = self._tape_buf
        nodes_ptr = self._nodes_ptr
        unpack_from = _NODE_STRUCT.unpack_from

        def decode_string(start: int, end: int, flags: int) -> str:
            raw = data[start:end]
            if flags & FLAG_HAS_ESCAPE:
                try:
                    raw = _unescape_raw(lib, raw)
                except RatJsonError as exc:
                    raise RatJsonError(exc.code, start, exc.message) from None
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise RatJsonError(ERR_INVALID_UTF8, start, str(exc)) from None

        # Explicit stack avoids Python recursion limits on deeply nested payloads.
        # Each frame is [kind, container, pending_key].
        stack: list[list[Any]] = []
        idx = node_idx

        while True:
            if tape_buf is not None:
                tag, flags, _pad, _count, start, end, _extra = unpack_from(
                    tape_buf, idx * _NODE_SIZE
                )
            else:
                node = nodes_ptr[idx]
                tag = node.tag
                flags = node.flags
                start = node.start
                end = node.end

            if tag == TAG_OBJECT_START:
                stack.append([_FRAME_OBJECT, {}, None])
                idx += 1
                continue

            if tag == TAG_ARRAY_START:
                stack.append([_FRAME_ARRAY, [], None])
                idx += 1
                continue

            if tag == TAG_KEY:
                if not stack or stack[-1][0] != _FRAME_OBJECT:
                    if not stack:
                        return decode_string(start, end, flags)
                    raise RatJsonError(ERR_UNEXPECTED_BYTE, start, "unexpected object key token")
                stack[-1][2] = decode_string(start, end, flags)
                idx += 1
                continue

            if tag == TAG_OBJECT_END or tag == TAG_ARRAY_END:
                if not stack:
                    raise RatJsonError(ERR_UNEXPECTED_BYTE, start, "unexpected container end token")
                frame = stack.pop()
                expected_kind = _FRAME_OBJECT if tag == TAG_OBJECT_END else _FRAME_ARRAY
                if frame[0] != expected_kind:
                    raise RatJsonError(ERR_UNEXPECTED_BYTE, start, "mismatched container end token")
                value = frame[1]
            elif tag == TAG_STRING:
                value = decode_string(start, end, flags)
            elif tag == TAG_NUMBER:
                raw_num = data[start:end]
                if flags & FLAG_IS_FLOAT:
                    value = float(raw_num)
                else:
                    value = int(raw_num)
            elif tag == TAG_TRUE:
                value = True
            elif tag == TAG_FALSE:
                value = False
            elif tag == TAG_NULL:
                value = None
            else:
                raise RatJsonError(ERR_UNEXPECTED_BYTE, start, f"unknown tape tag {tag}")

            if not stack:
                return value

            parent = stack[-1]
            if parent[0] == _FRAME_ARRAY:
                parent[1].append(value)
            else:
                key = parent[2]
                if key is None:
                    raise RatJsonError(ERR_UNEXPECTED_BYTE, start, "missing object key before value")
                parent[1][key] = value
                parent[2] = None
            idx += 1

    def iter_children(self, node_idx: int = 0) -> Iterator[int]:
        """Yield direct child tape indices for an array or object node."""
        self._require_open()
        if node_idx < 0 or node_idx >= self._node_count:
            raise IndexError(f"node index {node_idx} out of range (node_count={self._node_count})")
        tag, _flags, _start, _end, extra = self._read_node(node_idx)
        if tag not in (TAG_ARRAY_START, TAG_OBJECT_START):
            return
        cur = node_idx + 1
        end_idx = min(extra, self._node_count)
        while cur < end_idx:
            yield cur
            c_tag, _cf, _cs, _ce, c_extra = self._read_node(cur)
            if c_tag in (TAG_ARRAY_START, TAG_OBJECT_START) and c_extra >= cur:
                cur = c_extra + 1
            else:
                cur += 1


def version(lib_path: str | os.PathLike[str] | None = None) -> int:
    """Return the packed ABI version (0x00MMmm / 0x000400)."""
    return int(_get_lib(lib_path).ratjson_version())


def validate(
    data: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
    *,
    max_depth: int = 0,
    max_nodes: int = 0,
    reject_duplicate_keys: bool = False,
) -> bool:
    """Validate UTF-8 RFC 8259 JSON without constructing a tape."""
    depth, nodes, flags = _build_options(max_depth, max_nodes, reject_duplicate_keys)
    lib = _get_lib(lib_path)
    raw = _to_bytes(data)
    ptr, length = _buf_arg(raw)
    err_offset = ctypes.c_size_t(0)
    if depth == 0 and nodes == 0 and flags == 0:
        code = int(lib.ratjson_validate(ptr, length, ctypes.byref(err_offset)))
    else:
        code = int(
            lib.ratjson_validate_with_options(
                ptr, length, depth, nodes, flags, ctypes.byref(err_offset)
            )
        )
    return code == ERR_OK


def validate_or_raise(
    data: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
    *,
    max_depth: int = 0,
    max_nodes: int = 0,
    reject_duplicate_keys: bool = False,
) -> None:
    """Validate UTF-8 RFC 8259 JSON, raising RatJsonError on invalid input."""
    depth, nodes, flags = _build_options(max_depth, max_nodes, reject_duplicate_keys)
    lib = _get_lib(lib_path)
    raw = _to_bytes(data)
    ptr, length = _buf_arg(raw)
    err_offset = ctypes.c_size_t(0)
    if depth == 0 and nodes == 0 and flags == 0:
        code = int(lib.ratjson_validate(ptr, length, ctypes.byref(err_offset)))
    else:
        code = int(
            lib.ratjson_validate_with_options(
                ptr, length, depth, nodes, flags, ctypes.byref(err_offset)
            )
        )
    if code != ERR_OK:
        raise RatJsonError(code, int(err_offset.value))


def parse(
    data: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
    *,
    max_depth: int = 0,
    max_nodes: int = 0,
    reject_duplicate_keys: bool = False,
) -> Document:
    """Parse UTF-8 RFC 8259 JSON into a Document retaining the input bytes."""
    depth, nodes, flags = _build_options(max_depth, max_nodes, reject_duplicate_keys)
    lib = _get_lib(lib_path)
    raw = _to_bytes(data)
    ptr, length = _buf_arg(raw)
    err_code = ctypes.c_uint32(0)
    err_offset = ctypes.c_size_t(0)
    if depth == 0 and nodes == 0 and flags == 0:
        doc = lib.ratjson_parse(ptr, length, ctypes.byref(err_code), ctypes.byref(err_offset))
    else:
        doc = lib.ratjson_parse_with_options(
            ptr,
            length,
            depth,
            nodes,
            flags,
            ctypes.byref(err_code),
            ctypes.byref(err_offset),
        )
    if not doc:
        code = int(err_code.value)
        if code == ERR_OK:
            code = ERR_UNEXPECTED_EOF
        raise RatJsonError(code, int(err_offset.value))
    return Document(lib, int(doc), raw)


def unescape(
    raw: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
) -> bytes:
    """Unescape JSON string interior bytes (excluding surrounding quotes)."""
    lib = _get_lib(lib_path)
    return _unescape_raw(lib, _to_bytes(raw))


def loads(
    data: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
    *,
    max_depth: int = 0,
    max_nodes: int = 0,
    reject_duplicate_keys: bool = False,
) -> Any:
    """Parse UTF-8 JSON and materialize the entire document into Python objects."""
    if (
        lib_path is None
        and max_depth == 0
        and max_nodes == 0
        and not reject_duplicate_keys
    ):
        cext = _get_c_ext()
        if cext is not None:
            raw = _to_bytes(data)
            if (
                not os.environ.get("RATJSON_LIB")
                and _C_EXT_LOADED_PATH is not None
                and _C_EXT_LOADED_PATH == _DEFAULT_LIB_PATH
            ):
                resolved = _C_EXT_LOADED_PATH
            else:
                resolved = _locate_library(None)
            if _ensure_c_ext_loaded(cext, resolved):
                try:
                    return cext.loads(raw)
                except ValueError as exc:
                    match = _C_EXT_ERR_RE.match(str(exc))
                    if match is not None:
                        raise RatJsonError(int(match.group(1)), int(match.group(2))) from None
                    raise
    with parse(
        data,
        lib_path=lib_path,
        max_depth=max_depth,
        max_nodes=max_nodes,
        reject_duplicate_keys=reject_duplicate_keys,
    ) as doc:
        return doc.to_python(0)


def fmt(
    data: bytes | bytearray | str,
    indent: int = 0,
    lib_path: str | os.PathLike[str] | None = None,
    *,
    max_depth: int = 0,
    max_nodes: int = 0,
    reject_duplicate_keys: bool = False,
) -> bytes:
    """Parse and reformat JSON as compact (indent=0) or pretty-printed bytes."""
    with parse(
        data,
        lib_path=lib_path,
        max_depth=max_depth,
        max_nodes=max_nodes,
        reject_duplicate_keys=reject_duplicate_keys,
    ) as doc:
        return doc.fmt(0, indent=indent)


def diff(
    a: bytes | bytearray | str,
    b: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
) -> list[dict[str, str]]:
    """Compute structural JSON diff between a and b as [{"op": ..., "path": ...}]."""
    lib = _get_lib(lib_path)
    raw_a = _to_bytes(a)
    raw_b = _to_bytes(b)
    ptr_a, len_a = _buf_arg(raw_a)
    ptr_b, len_b = _buf_arg(raw_b)
    is_equal = ctypes.c_uint32(0)
    out_buf = ctypes.c_void_p()
    err = int(
        lib.ratjson_diff(
            ptr_a, len_a, ptr_b, len_b, ctypes.byref(is_equal), ctypes.byref(out_buf)
        )
    )
    if err != ERR_OK:
        if out_buf.value:
            lib.ratjson_buf_free(out_buf.value)
        raise RatJsonError(err, 0)
    payload = _consume_buf(lib, out_buf)
    if is_equal.value:
        return []
    return json.loads(payload.decode("utf-8"))


def jsonpath(
    data: bytes | bytearray | str,
    expr: str | bytes | bytearray,
    lib_path: str | os.PathLike[str] | None = None,
    *,
    max_depth: int = 0,
    max_nodes: int = 0,
    reject_duplicate_keys: bool = False,
) -> list[Any]:
    """Parse JSON and evaluate a JSONPath expression, returning matched values."""
    with parse(
        data,
        lib_path=lib_path,
        max_depth=max_depth,
        max_nodes=max_nodes,
        reject_duplicate_keys=reject_duplicate_keys,
    ) as doc:
        return doc.jsonpath(expr)


def parse_i64(
    raw: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
) -> int:
    """Parse a JSON integer token into a signed 64-bit integer."""
    lib = _get_lib(lib_path)
    raw_bytes = _to_bytes(raw)
    ptr, length = _buf_arg(raw_bytes)
    out_val = ctypes.c_int64(0)
    err = int(lib.ratjson_parse_i64(ptr, length, ctypes.byref(out_val)))
    if err != ERR_OK:
        raise RatJsonError(err, 0)
    return int(out_val.value)


def parse_f64(
    raw: bytes | bytearray | str,
    lib_path: str | os.PathLike[str] | None = None,
) -> float:
    """Parse a JSON number token into an IEEE 754 float64."""
    lib = _get_lib(lib_path)
    raw_bytes = _to_bytes(raw)
    ptr, length = _buf_arg(raw_bytes)
    out_val = ctypes.c_double(0.0)
    err = int(lib.ratjson_parse_f64(ptr, length, ctypes.byref(out_val)))
    if err != ERR_OK:
        raise RatJsonError(err, 0)
    return float(out_val.value)
