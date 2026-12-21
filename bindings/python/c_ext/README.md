# Optional CPython C-API Extension Template

This directory contains an optional CPython C-API extension template (`_ratjson_c.c`) that loads `libratjson.so` via `dlopen`/`dlsym` and builds Python objects directly from the flat `RatJsonNode` tape using an explicit heap stack.

It is **not** required or compiled by default: the main `ratjson` Python package (`bindings/python/ratjson/`) uses pure stdlib `ctypes` with zero build step and works in minimal Python environments that lack `Python.h`.

## Building (requires `python3-dev` / `Python.h`)

```bash
cd bindings/python/c_ext
python3 setup.py build_ext --inplace
RATJSON_LIB=/path/to/libratjson.so python3 -c "import _ratjson_c; print(_ratjson_c.loads(b'{\"ok\": true}'))"
```
