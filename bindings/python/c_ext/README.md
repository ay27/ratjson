# Optional CPython C-API Extension (`_ratjson_c` v0.4.0)

This directory contains an optional CPython C-API extension (`_ratjson_c.c`, `RATJSON_VERSION 0x000400`) that loads `libratjson.so` via `dlopen`/`dlsym` and builds Python objects directly from the flat `RatJsonNode` tape.

Key implementation details (`v0.4.0`):
- Explicit iterative stack: inline for `depth <= 64`, heap-grown for deeper documents (no C recursion).
- Presized `PyList_New(count)` + `PyList_SET_ITEM` (guarded against count mismatch, overflow, and truncation) and `_PyDict_NewPresized(count)`.
- Inline `i64` fast path (up to 18 digits via `PyLong_FromLongLong`, fallback to `PyLong_FromString`) and stack-buffered `PyOS_string_to_double` (`< 64` bytes).
- `METH_O` `PyBytes_CheckExact` fast path for `loads` and `validate`.
- `load_library(path)` (`PyUnicode_FSConverter`, `realpath`-aware equivalence no-op; raises `RuntimeError` when attempting to switch to a different library path because `libratjson.so` is linked `NODELETE`).
- Exports: `load_library`, `version`, `validate`, `loads`, `get`, `fmt`, and `__version__ == "0.4.0"`.

It is **not** required for the pure `ctypes` fallback: the main `ratjson` Python package ([`bindings/python/ratjson/`](../ratjson/)) works with zero build step in environments that lack `Python.h`.

## Automatic Acceleration & `RATJSON_NO_C_EXT`

When `ratjson._ratjson_c` (bundled in the platform wheel) or top-level `_ratjson_c` is importable, `ratjson.loads()` automatically accelerates default-option calls:
- Locates `libratjson.so` in order: `lib_path` → `RATJSON_LIB` → bundled `ratjson/libratjson.so` → repo `bazel-bin/crates/json_ffi/libratjson.so` → `"libratjson.so"`.
- Calls `load_library(resolved)` once, converts `bytearray`/`str` inputs via UTF-8, and translates `_ratjson_c` parse `ValueError` messages back into `RatJsonError(code, offset)`.
- Transparently falls back to pure `ctypes` when `RATJSON_NO_C_EXT` is set (`1`, `true`, or `yes`), when non-default options (`max_depth`, `max_nodes`, `reject_duplicate_keys`) are passed, when an explicit `lib_path` is passed, or when `RATJSON_LIB` points to a different library than the one already loaded.
- Check runtime status with `ratjson.has_c_ext()`.

## Installing or Building the Self-Contained Wheel

```bash
pip install ratjson-0.4.0-cp312-cp312-linux_x86_64.whl
```

Build via [`bindings/python/setup.py`](../setup.py) (requires Python `3.12` + `python3-dev`, `gcc`, `setuptools>=61.0`):

```bash
cd bindings/python
# Platform wheel bundling ratjson/libratjson.so + compiled ratjson._ratjson_c:
RATJSON_BUNDLE_LIB=/path/to/libratjson.so python3 -m pip wheel --no-build-isolation --no-deps -w dist .

# Pure-Python ctypes-only wheel (ratjson-0.4.0-py3-none-any.whl):
python3 -m pip wheel --no-build-isolation --no-deps -w dist .
```

**Built `v0.4.0` wheel artifact & glibc requirement:**
- **Filename:** `ratjson-0.4.0-cp312-cp312-linux_x86_64.whl` (see top-level [`README.md`](../../../README.md#binary-artifacts-v040) and release `SHA256SUMS.txt` for exact wheel byte size & SHA-256)
- **Contents (7 members):** `ratjson/__init__.py`, `ratjson/_ratjson_c.cpython-312-x86_64-linux-gnu.so` (`73,704` B), `ratjson/libratjson.so` (`294,256` B), and 4 `ratjson-0.4.0.dist-info/` metadata files.
- **Max `GLIBC_*` requirement (`readelf -V` / `objdump -T`, `DT_NEEDED: libc.so.6`):** **`GLIBC_2.34`** for both `libratjson.so` (`GLIBC_2.2.5`, `GLIBC_2.34`) and `_ratjson_c.cpython-312-x86_64-linux-gnu.so` (`GLIBC_2.2.5`, `GLIBC_2.3`, `GLIBC_2.3.4`, `GLIBC_2.4`, `GLIBC_2.14`, `GLIBC_2.34`).

## Standalone Extension Build (without wheel bundling)

Verified with Python `3.12.3`, `gcc 13.3.0`, and `setuptools` on `x86_64-linux` (0 warnings under `-O3 -Wall -Wextra`):

```bash
cd bindings/python/c_ext
python3 setup.py build_ext --inplace
python3 -c "import _ratjson_c; _ratjson_c.load_library('/path/to/libratjson.so'); print(_ratjson_c.__version__, _ratjson_c.loads(b'{\"ok\": true}'))"
```

## Verification & Benchmarks

- **Clean-venv wheel tests (`v0.4.0`, `RATJSON_LIB` & `PYTHONPATH` unset):** `ratjson.version() == 0x000400`, `ratjson.has_c_ext() == True`; `test_ratjson.py` **`22/22 PASS`** (default auto `_ratjson_c`, `0.015s`) and **`22/22 PASS`** (`RATJSON_NO_C_EXT=1` pure `ctypes`, `0.020s`).
- **`nst/JSONTestSuite` conformance (`v0.4.0` clean-venv wheel):** **318/318 PASS** for both auto `_ratjson_c` and `RATJSON_NO_C_EXT=1` (`y_*` `95/95` validate/loads, `n_*` `188/188` validate/loads, `i_*` `11/24`, `0` diffs, `0` crashes/timeouts); `bench/run_conformance.py --skip-cli` also **318/318 PASS** (`0.10s`).
- **Prior `v0.3.0` standalone `_ratjson_c` suite:** `11/11 PASS` (primitives, escapes/surrogates, nested + 3-corpus parity vs `json.loads`, 500-array depth, `-0`/`-0.0`, 18/19-digit & big ints, error codes/offsets, `validate`, `loads`, `get`, `fmt`, `version == 0x000300`, refcount stability).

### Out-of-the-Box Wheel `loads()` vs stdlib `json` (`v0.4.0`, Python 3.12.3, median of 50)

Decimal throughput (`MB/s = bytes / 1e6 / s`), clean venv with `RATJSON_LIB` and `PYTHONPATH` unset:

| Corpus | `ratjson.loads` (auto `_ratjson_c`) | stdlib `json.loads(bytes)` | Speedup | `RATJSON_NO_C_EXT=1` (`ctypes`) |
|---|---:|---:|---:|---:|
| `twitter.json` (631,515 B) | 3.263 ms (193.5 MB/s) | 4.010 ms (157.5 MB/s) | **1.23×** | 21.317 ms (29.6 MB/s) |
| `canada.json` (2,251,051 B) | 48.268 ms (46.6 MB/s) | 54.318 ms (41.4 MB/s) | **1.13×** | 163.051 ms (13.8 MB/s) |
| `citm_catalog.json` (1,727,204 B) | 6.305 ms (273.9 MB/s) | 10.268 ms (168.2 MB/s) | **1.63×** | 50.412 ms (34.3 MB/s) |

### Prior Standalone `_ratjson_c` Sub-Operations (`v0.3.0`, `AMD EPYC 7K62`, median of 50)

| Corpus | `_ratjson_c.validate` ms (MB/s) | `_ratjson_c.get` ms (MB/s) | `_ratjson_c.fmt` ms (MB/s) |
|---|---:|---:|---:|
| `twitter.json` (631,515 B) | 0.671 (940.9) | 0.703 (897.9) | 0.986 (640.5) |
| `canada.json` (2,251,051 B) | 2.735 (823.2) | 3.085 (729.7) | 4.520 (498.0) |
| `citm_catalog.json` (1,727,204 B) | 1.239 (1,394.5) | 1.367 (1,263.7) | 1.970 (876.8) |

For full multi-engine comparisons against `orjson`, `msgspec`, `simdjson`, `serde_json`, `sonic-rs`, and `jq` (`v0.3.0`), see [`README.md`](../../../README.md#real-corpora-benchmarks-v030).
