# Optional CPython C-API Extension (`_ratjson_c` v0.3.0)

This directory contains an optional CPython C-API extension (`_ratjson_c.c`, `RATJSON_VERSION 0x000300`) that loads `libratjson.so` via `dlopen`/`dlsym` and builds Python objects directly from the flat `RatJsonNode` tape.

Key implementation details (`v0.3.0`):
- Explicit iterative stack: inline for `depth <= 64`, heap-grown for deeper documents (no C recursion).
- Presized `PyList_New(count)` + `PyList_SET_ITEM` (guarded against count mismatch, overflow, and truncation) and `_PyDict_NewPresized(count)`.
- Inline `i64` fast path (up to 18 digits via `PyLong_FromLongLong`, fallback to `PyLong_FromString`) and stack-buffered `PyOS_string_to_double` (`< 64` bytes).
- `METH_O` `PyBytes_CheckExact` fast path for `loads` and `validate`.
- Exports: `version`, `validate`, `loads`, `get`, `fmt`, and `__version__ == "0.3.0"`.

It is **not** required or compiled by default: the main `ratjson` Python package ([`bindings/python/ratjson/`](../ratjson/)) uses pure stdlib `ctypes` with zero build step and works in environments that lack `Python.h`.

## Building (requires Python 3.12 + `python3-dev` / `Python.h`)

Verified with Python `3.12.3`, `gcc 13.3.0`, and `setuptools 84.2.1` on `x86_64-linux` (0 warnings under `-O3 -Wall -Wextra`):

```bash
cd bindings/python/c_ext
python3 setup.py build_ext --inplace
RATJSON_LIB=/path/to/libratjson.so python3 -c "import _ratjson_c; print(_ratjson_c.__version__, _ratjson_c.loads(b'{\"ok\": true}'))"
```

## Verification & Benchmarks (`v0.3.0`)

- **Unit tests:** `11/11 PASS` (primitives, escapes/surrogates, nested + 3-corpus parity vs `json.loads`, 500-array depth, `-0`/`-0.0`, 18/19-digit & big ints, error codes/offsets, `validate`, `loads`, `get`, `fmt`, `version == 0x000300`, refcount stability).
- **`nst/JSONTestSuite` conformance** ([`bench/run_conformance.py`](../../../bench/run_conformance.py) `--cext-path`): **318/318 PASS** (`y_*` `95/95` validate/loads, `n_*` `188/188` validate/loads, `i_*` `11/24`, `0` validate/loads diffs, `0` crashes/timeouts).

### `_ratjson_c` vs Python stdlib `json` (`AMD EPYC 7K62`, Python 3.12.3, median of 50)

| Corpus | `_ratjson_c.loads` ms (MB/s) | stdlib `json.loads(bytes)` ms (MB/s) | Speedup | `_ratjson_c.validate` ms (MB/s) | `_ratjson_c.get` ms (MB/s) | `_ratjson_c.fmt` ms (MB/s) |
|---|---:|---:|---:|---:|---:|---:|
| `twitter.json` (631,515 B) | 3.232 (195.4) | 4.070 (155.2) | **1.26×** | 0.671 (940.9) | 0.703 (897.9) | 0.986 (640.5) |
| `canada.json` (2,251,051 B) | 48.673 (46.2) | 54.299 (41.5) | **1.12×** | 2.735 (823.2) | 3.085 (729.7) | 4.520 (498.0) |
| `citm_catalog.json` (1,727,204 B) | 6.461 (267.3) | 10.608 (162.8) | **1.64×** | 1.239 (1,394.5) | 1.367 (1,263.7) | 1.970 (876.8) |

For full multi-engine comparisons against `orjson`, `msgspec`, `simdjson`, `serde_json`, `sonic-rs`, and `jq`, see [`README.md`](../../../README.md#real-corpora-benchmarks-v030).
