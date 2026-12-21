# ratjson

A formally verified RFC 8259 JSON parser, validator, RFC 6901 JSON Pointer query engine, and formatter built in Rattle — **one verified core, three deliverables**:

1. **Static CLI (`ratjson_o3`)** — self-contained `x86_64-linux` static PIE ELF binary (`265,064` bytes, **zero `DT_NEEDED`**) with full machine-code verification.
2. **C-ABI Shared Library (`libratjson.so`)** — thin FFI forwarding layer (`214,864` bytes, `BIND_NOW`, `NODELETE`) exporting 13 `ratjson_*` symbols (`bindings/c/ratjson.h`).
3. **Language Bindings** — zero-dependency Python (`ctypes`, plus optional CPython C-API extension template) and zero-dependency Rust (`dlopen`/`dlsym`) bindings over `libratjson.so`.

> **Platform:** `x86_64-linux` only (`#![targets("x86_64-linux")]`).

## Architecture

```text
crates/json_core   (proved = True, #[total], SWAR + RFC 3629 UTF-8 + RFC 8259 + RFC 6901)
   ├── crates/json_cli   (proved = True, o3 = True -> ratjson_o3 static PIE ELF)
   └── crates/json_ffi   (proved = False, thin C-ABI layer -> libratjson.so)
          ├── bindings/c       (ratjson.h + dlopen smoke test)
          ├── bindings/python  (stdlib ctypes + optional c_ext template)
          └── bindings/rust    (zero-dep dlopen/dlsym wrapper + bench binary)
```

## Verification Matrix

| Component | `proved` | What Is Verified | Notes |
|---|---|---|---|
| `crates/json_core` | `True` | AnTT proof of termination (`#[total]`), zero OOB/overflow/panic, `valid_tape` structural invariant (`start <= end <= input.len()`, container jump indices in bounds) | Pure Rattle library; streaming zero-tape `validate` + flat tape `parse`; zero `unsafe`, zero custom axioms |
| `crates/json_cli` (`ratjson_o3`) | `True` | Full machine-code `verdict` (`o3 = True`), static `x86_64-linux` PIE ELF (**zero `DT_NEEDED`**) | Subcommands: `validate`, `fmt`, `get`, `stats`, `bench` |
| `crates/json_ffi` (`libratjson.so`) | `False` | Thin forwarding layer calling verified `json_core` | Rattle's FFI rule mandates `proved = False` for `extern "C" fn` / `rattle_join`; no machine-code `verdict` covers the `.so` |
| `bindings/{c,python,rust}` | N/A | Tested via `c_smoke_test`, `unittest` (13/13), and `ratjson_test` | Consumer bindings over `libratjson.so` |

### Roadmap (Phase 1.5)
- `twin` reference equivalence proof against a minimal specification parser.
- Formal round-trip theorem covering `parse` and `format_compact`.

## Conformance (`nst/JSONTestSuite`)

Executed all **318** cases in `test_parsing/` via [`bench/run_conformance.py`](bench/run_conformance.py) (crash-isolated Python worker + CLI `validate` and `fmt` round-validation):

| Target | `y_*` Accepted | `n_*` Rejected | `i_*` Accepted / Rejected | `y_*` `fmt` Round-Check | Crashes / Timeouts |
|---|---:|---:|---:|---:|---:|
| `ratjson_o3` CLI | **95 / 95** (100%) | **188 / 188** (100%) | 11 / 24 (35 total) | **95 / 95** (100%) | **0 / 0** |
| Python `ctypes` (`validate`) | **95 / 95** (100%) | **188 / 188** (100%) | 11 / 24 (35 total) | — | **0 / 0** |
| Python `ctypes` (`parse` / `loads`) | **95 / 95** / **95 / 95** | **188 / 188** | 11 / 24 (`validate`/`parse` diffs: **0**) | — | **0 / 0** |

**`i_*` policy (identical across CLI, `validate`, `parse`, and `loads`):**
- **Accepted (11):** 10 syntactically valid RFC 8259 large/overflow/underflow numbers (stored as lossless raw byte spans on the tape) and `i_structure_500_nested_arrays.json` (within `DEFAULT_MAX_DEPTH = 1024`).
- **Rejected (24):** strict RFC 3629 UTF-8 violations, overlong/truncated sequences, out-of-range code points, UTF-8/UTF-16 BOMs, UTF-16 encodings, and lone or inverted UTF-16 surrogates (`ERR_INVALID_SURROGATE`).

## Real-Corpora Benchmarks

Measured with [`bench/run_bench.py`](bench/run_bench.py) (corpora stored outside the repository):
- **CPU:** `AMD EPYC 7K62 48-Core Processor` (32 cores, `x86_64`)
- **OS / Kernel:** `Linux 5.4.119-19.0009.54`
- **Python:** `3.12.3`
- **Methodology:** 5 warmup iterations + 50 measured iterations; reports median latency (ms) and decimal throughput (`MB/s = bytes / 1e6 / s`). `fmt (tape->compact)` times serialization from a pre-parsed tape (matching `json.dumps` from a pre-parsed object) and preserves raw number spans without float re-formatting.

### `twitter.json` (631,515 bytes)

| Target | Mode | Median (ms) | Throughput (MB/s) |
|---|---|---:|---:|
| `ratjson_o3` CLI | `validate` | 0.857 | 736.6 |
| `ratjson_o3` CLI | `parse` | 0.878 | 719.2 |
| `ratjson_o3` CLI | `fmt (tape->compact)` | 0.238 | 2,649.8 |
| Rust FFI (`libratjson.so`) | `validate` | 0.854 | 739.9 |
| Rust FFI (`libratjson.so`) | `parse` | 0.870 | 726.1 |
| Rust FFI (`libratjson.so`) | `fmt (tape->compact)` | 0.273 | 2,313.9 |
| Python `ratjson` (`ctypes`) | `validate` | 0.931 | 677.9 |
| Python `ratjson` (`ctypes`) | `parse` | 0.957 | 660.0 |
| Python `ratjson` (`ctypes`) | `parse + get(/statuses/0/user/screen_name)` | 0.963 | 655.7 |
| Python `ratjson` (`ctypes`) | `fmt (tape->compact)` | 0.295 | 2,137.8 |
| Python `ratjson` (`ctypes`) | `fmt (parse+compact)` | 1.267 | 498.4 |
| Python `ratjson` (`ctypes`) | `loads` | 21.604 | 29.2 |
| Python stdlib `json` | `json.loads(bytes)` | 4.361 | 144.8 |
| Python stdlib `json` | `json.dumps(compact)` | 2.362 | 267.3 |

### `canada.json` (2,251,051 bytes)

| Target | Mode | Median (ms) | Throughput (MB/s) |
|---|---|---:|---:|
| `ratjson_o3` CLI | `validate` | 4.049 | 555.9 |
| `ratjson_o3` CLI | `parse` | 4.365 | 515.6 |
| `ratjson_o3` CLI | `fmt (tape->compact)` | 1.252 | 1,796.6 |
| Rust FFI (`libratjson.so`) | `validate` | 4.058 | 554.7 |
| Rust FFI (`libratjson.so`) | `parse` | 4.236 | 531.4 |
| Rust FFI (`libratjson.so`) | `fmt (tape->compact)` | 1.271 | 1,770.9 |
| Python `ratjson` (`ctypes`) | `validate` | 4.226 | 532.7 |
| Python `ratjson` (`ctypes`) | `parse` | 4.406 | 510.9 |
| Python `ratjson` (`ctypes`) | `parse + get(/features/0/properties/name)` | 4.420 | 509.4 |
| Python `ratjson` (`ctypes`) | `fmt (tape->compact)` | 1.405 | 1,602.5 |
| Python `ratjson` (`ctypes`) | `fmt (parse+compact)` | 5.866 | 383.7 |
| Python `ratjson` (`ctypes`) | `loads` | 170.249 | 13.2 |
| Python stdlib `json` | `json.loads(bytes)` | 55.039 | 40.9 |
| Python stdlib `json` | `json.dumps(compact)` | 63.711 | 35.3 |

### `citm_catalog.json` (1,727,204 bytes)

| Target | Mode | Median (ms) | Throughput (MB/s) |
|---|---|---:|---:|
| `ratjson_o3` CLI | `validate` | 1.588 | 1,087.6 |
| `ratjson_o3` CLI | `parse` | 1.692 | 1,020.8 |
| `ratjson_o3` CLI | `fmt (tape->compact)` | 0.526 | 3,281.8 |
| Rust FFI (`libratjson.so`) | `validate` | 1.588 | 1,087.6 |
| Rust FFI (`libratjson.so`) | `parse` | 1.697 | 1,017.8 |
| Rust FFI (`libratjson.so`) | `fmt (tape->compact)` | 0.533 | 3,241.2 |
| Python `ratjson` (`ctypes`) | `validate` | 1.655 | 1,043.7 |
| Python `ratjson` (`ctypes`) | `parse` | 1.768 | 976.8 |
| Python `ratjson` (`ctypes`) | `parse + get(/performances/0/eventId)` | 1.803 | 958.1 |
| Python `ratjson` (`ctypes`) | `fmt (tape->compact)` | 0.559 | 3,089.4 |
| Python `ratjson` (`ctypes`) | `fmt (parse+compact)` | 2.345 | 736.5 |
| Python `ratjson` (`ctypes`) | `loads` | 50.890 | 33.9 |
| Python stdlib `json` | `json.loads(bytes)` | 10.400 | 166.1 |
| Python stdlib `json` | `json.dumps(compact)` | 5.522 | 312.8 |

> **Key takeaway:** In Python, `parse() + doc.get(...)` avoids materializing unused objects and is **4.5×–12.5× faster** than `json.loads(bytes)` on these corpora (`fmt` from tape is **9.9×–50.9× faster** than `json.dumps`). Full eager `ratjson.loads()` runs a pure-Python `ctypes` tape walker, so it is slower than CPython's C `_json` extension; see `bindings/python/c_ext/` for an optional CPython C-API extension template when `Python.h` is available.

## Binary Artifacts

Inspected on an `x86_64` Linux host via `stat`, `file`, `readelf -d`, and `nm -D`:

| Artifact | Size (bytes) | ELF Type | Dynamic Tags | Exported `ratjson_*` Symbols |
|---|---:|---|---|---:|
| `ratjson_o3` | 265,064 | `ELF 64-bit LSB shared object, x86-64, static-pie linked, not stripped` | **Zero `DT_NEEDED`** (`FLAGS_1: PIE`) | N/A |
| `libratjson.so` | 214,864 | `ELF 64-bit LSB shared object, x86-64, dynamically linked, not stripped` | `NEEDED: [libc.so.6]`, `FLAGS: BIND_NOW`, `FLAGS_1: NOW NODELETE` | **13** |

Exported C-ABI symbols (`nm -D libratjson.so`): `ratjson_buf_free`, `ratjson_buf_len`, `ratjson_buf_ptr`, `ratjson_doc_free`, `ratjson_doc_max_depth`, `ratjson_doc_node_count`, `ratjson_doc_nodes_ptr`, `ratjson_format`, `ratjson_parse`, `ratjson_query_pointer`, `ratjson_unescape`, `ratjson_validate`, `ratjson_version`.

## Quickstart

### CLI (`ratjson_o3`)

```bash
ratjson_o3 validate data.json
ratjson_o3 fmt --pretty 2 data.json
ratjson_o3 get --raw statuses[0].user.screen_name twitter.json
ratjson_o3 get /features/0/properties/name canada.json
ratjson_o3 stats data.json
ratjson_o3 bench --iters 50 --mode parse twitter.json
```

### C (`bindings/c/ratjson.h`)

```c
#include "ratjson.h"
#include <stdio.h>
#include <string.h>

int main(void) {
    const char *src = "{\"hello\":\"world\"}";
    size_t err_off = 0;
    uint32_t rc = ratjson_validate((const uint8_t *)src, strlen(src), &err_off);
    if (rc != RATJSON_ERR_OK) {
        fprintf(stderr, "invalid JSON (code=%u, offset=%zu)\n", rc, err_off);
        return 1;
    }

    uint32_t err_code = 0;
    RatJsonDoc *doc = ratjson_parse((const uint8_t *)src, strlen(src), &err_code, &err_off);
    if (!doc) return 1;

    size_t idx = 0;
    if (ratjson_query_pointer(doc, (const uint8_t *)src, strlen(src),
                              (const uint8_t *)"/hello", 6, &idx) == RATJSON_ERR_OK) {
        RatJsonBuf *buf = NULL;
        if (ratjson_format(doc, (const uint8_t *)src, strlen(src), idx, 0, &buf) == RATJSON_ERR_OK) {
            fwrite(ratjson_buf_ptr(buf), 1, ratjson_buf_len(buf), stdout);
            putchar('\n');
            ratjson_buf_free(buf);
        }
    }
    ratjson_doc_free(doc);
    return 0;
}
```

### Python (`bindings/python`, stdlib `ctypes`)

```python
import ratjson

raw = b'{"user": {"name": "ada"}, "scores": [1, 2, 3]}'
assert ratjson.validate(raw)

with ratjson.parse(raw) as doc:
    print(doc.get("/user/name"))   # "ada" (lazy subtree materialization)
    print(doc.node_count, doc.max_depth)
    print(doc.fmt(indent=2).decode())

print(ratjson.loads(raw))
```

> An optional CPython C-API extension template lives under `bindings/python/c_ext/` for environments where `Python.h` is installed.

### Rust (`bindings/rust`, zero external crates)

```rust
use ratjson::Library;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let lib = Library::open_default()?;
    let input = br#"{"hello":"world"}"#;
    let doc = lib.parse(input)?;
    let node = doc.query_pointer("/hello")?;
    println!("{} ({} nodes)", node.unescaped_string()?, doc.node_count());
    Ok(())
}
```

## Build & Test

Configure your remote build host via environment variables or a local git-ignored `.env.local`:

```bash
export RATJSON_REMOTE_HOST=<ssh-host>
export RATJSON_REMOTE_DIR=<remote-repo-dir>
export RATJSON_REMOTE_CONTAINER=ratshade-dev
export RATJSON_REMOTE_WORKSPACE=/workspace/ratjson
```

```bash
./scripts/sync_remote.sh
./scripts/remote_build.sh bazel build //:ratjson //:ratjson_o3 //:libratjson.so
./scripts/remote_build.sh bazel test --test_output=errors //crates/json_core:json_core_test //crates/json_cli:cli_test //bindings/c:c_smoke_test //bindings/rust:ratjson_test
./scripts/remote_build.sh exec env RATJSON_LIB=/workspace/ratjson/bazel-bin/crates/json_ffi/libratjson.so PYTHONPATH=/workspace/ratjson/bindings/python python3 -m unittest discover -s bindings/python/tests -v
```

### Conformance & Benchmarks

Corpora are kept outside the repository (default `/workspace/bench_json/` inside the build container):

```bash
./scripts/remote_build.sh exec python3 bench/run_conformance.py
./scripts/remote_build.sh exec python3 bench/run_bench.py --iters 50 --warmup 5
```

## License

MIT — see [LICENSE](LICENSE).
