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
| `crates/json_core` | `True` | AnTT proof of termination (`#[total]`), zero OOB/overflow/panic, `valid_tape` structural invariant (`start <= end <= input.len()`, container jump indices in bounds), plus v0.2 functional theorems: SWAR ↔ scalar `twin` equivalence, strict RFC 3629 UTF-8 output soundness, and `validate_with_limits` ↔ `parse_with_limits` equivalence | Pure Rattle library; streaming zero-tape `validate` + flat tape `parse`; zero `unsafe`, zero custom axioms |
| `crates/json_cli` (`ratjson_o3`) | `True` | Full machine-code `verdict` (`o3 = True`), static `x86_64-linux` PIE ELF (**zero `DT_NEEDED`**) | Subcommands: `validate`, `fmt`, `get`, `stats`, `bench` |
| `crates/json_ffi` (`libratjson.so`) | `False` | Thin forwarding layer calling verified `json_core` | Rattle's FFI rule mandates `proved = False` for `extern "C" fn` / `rattle_join`; no machine-code `verdict` covers the `.so` |
| `bindings/{c,python,rust}` | N/A | Tested via `c_smoke_test`, `unittest` (13/13), and `ratjson_test` | Consumer bindings over `libratjson.so` |

### Proved v0.2 Functional Correctness Theorems

All three theorems below are proved inside `crates/json_core` (`proved = True`, zero `unproved`, zero custom axioms, zero `unsafe`, 64-bit SWAR fast-paths intact):

- **SWAR ↔ scalar `twin` equivalence** ([`specs/Swar.antt`](crates/json_core/specs/Swar.antt), [`proofs/Swar.antt`](crates/json_core/proofs/Swar.antt)): `scan_twin_unique`, `scan_while_spec`, `scan_twin_eq_scalar`, carry-free per-lane proofs (`eq_zero_lanes`, `eq_byte_lanes`, `non_ws_lanes`, `special_string_lanes`, `special_unescape_lanes`, `first_hi_byte`), and scalar equivalence for `skip_ws`, `skip_plain_string`, and `skip_plain_unescape`.
- **Strict RFC 3629 UTF-8 output soundness** ([`specs/Utf8.antt`](crates/json_core/specs/Utf8.antt), [`proofs/Utf8.antt`](crates/json_core/proofs/Utf8.antt)): `utf8_dfa_append`, `valid_utf8_append`, `valid_utf8_between_plain`, `parse_hex4` bounds, `validate_utf8_multibyte` valid slice, `push_utf8_scalar` preservation, and `unescape_string` output validity (`utf8-unescape_string-returns-clause-valid_out`).
- **`validate_with_limits` ↔ `parse_with_limits` equivalence** ([`specs/Parser.antt`](crates/json_core/specs/Parser.antt), [`proofs/Parser.antt`](crates/json_core/proofs/Parser.antt)): `spec_run_fuel_irrel`, `parser-validate_with_limits-returns-clause-refines_spec`, `parser-parse_with_limits-returns-clause-refines_spec`, and explicit theorem `validate_parse_equiv` (agreeing on `Ok` iff `Ok` with `valid_tape`, and exact same `JsonError` code & offset on `Err`). Aligns `validate_with_limits` to scan scalar values and object keys before `max_nodes` checks (matching `parse_with_limits`), covered by `validate_parse_check_order_parity_at_max_nodes`.

## Roadmap

| Milestone | Status | Focus |
|---|---|---|
| **v0.1.0** | Shipped | Verified `json_core` (`proved = True`, `valid_tape`, `#[total]`), static PIE CLI `ratjson_o3`, `libratjson.so` (13 C exports), Python & Rust bindings, 318/318 `nst/JSONTestSuite`, up to 1,087.6 MB/s |
| **v0.2** | Active (3/4 proved) | SWAR ↔ scalar `twin` equivalence, RFC 3629 UTF-8 output soundness, and `validate` ↔ `parse` equivalence proved; round-trip & minimal RFC 8259 spec parser remaining |
| **v0.3** | Planned | `simdjson v5.5.0` head-to-head measured; `serde_json`/`sonic-rs`, `orjson`/`msgspec`, `jq`, CPython C-API `_ratjson_c` extension, SWAR digit scanning, 16-byte `TapeNode`, verified numeric decoders pending |
| **v0.4** | Planned | NDJSON/JSONL streaming, `ParseLimits` C/Python/Rust exposure, strict duplicate-key rejection, batch multi-pointer / JSONPath subset, `ratjson diff` |
| **v0.5** | Planned | Prebuilt `x86_64-linux` releases, `manylinux_x86_64` wheels, Rust `serde::Deserializer` + CI, multi-arch tracking upstream Rattle |

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for the full milestone checklist and verification boundary policy.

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

### Head-to-Head vs `simdjson` (v0.2)

Measured after the v0.2 proof updates with [`bench/run_compare.py`](bench/run_compare.py) and [`bench/simdjson_bench.cpp`](bench/simdjson_bench.cpp) on the same host (`AMD EPYC 7K62 48-Core Processor`, 32 cores, `Linux 5.4.119-19.0009.54`, `Python 3.12.3`), 5 warmup + 50 measured iterations (median latency in `ms`, decimal `MB/s = bytes / 1e6 / s`):

- **Baseline:** **formally verified pure-Rattle 64-bit SWAR** (`ratjson`) vs **industrial hand-tuned 256-bit AVX2 SIMD** (`simdjson v5.5.0`, active ISA `haswell` / `Intel/AMD AVX2`, compiled with `g++ 13.3.0 -O3 -march=native -std=c++17`).
- **`ondemand_validate` scope note:** `simdjson` `ondemand_validate` performs `stage1+recursive_walk(unescaped_key,get_string,get_number,get_bool,is_null)` — it traverses the full value tree (`13,914` / `167,179` / `37,778` value nodes), unescapes keys/strings, and converts numbers to binary64/`i64`/`u64`. By contrast, `ratjson` `validate` checks RFC 8259 syntax and strict RFC 3629 UTF-8 without numeric conversion or key unescaping.
- **Pointer parity:** `simdjson` `ondemand_get` and `dom_get` checksums matched identically on all three corpora (`/statuses/0/user/screen_name`, `/features/0/properties/name`, `/performances/0/eventId`).

| Target | Mode | `twitter.json` MB/s (ms) | `canada.json` MB/s (ms) | `citm_catalog.json` MB/s (ms) |
|---|---|---:|---:|---:|
| `ratjson_o3` CLI | `validate` | 736.4 (0.857) | 660.6 (3.407) | 1,089.1 (1.585) |
| `ratjson_o3` CLI | `parse` | 688.0 (0.917) | 554.9 (4.056) | 1,023.8 (1.687) |
| `ratjson_o3` CLI | `fmt (tape->compact)` | 2,514.9 (0.251) | 1,816.8 (1.239) | 3,330.7 (0.518) |
| Rust FFI (`libratjson.so`) | `validate` | 706.6 (0.894) | 627.5 (3.587) | 1,089.8 (1.585) |
| Rust FFI (`libratjson.so`) | `parse` | 693.4 (0.911) | 533.2 (4.222) | 1,018.9 (1.695) |
| Rust FFI (`libratjson.so`) | `fmt (tape->compact)` | 2,470.1 (0.256) | 1,768.5 (1.273) | 3,124.7 (0.553) |
| Python `ratjson` (`ctypes`) | `validate` | 657.6 (0.960) | 569.3 (3.954) | 1,044.1 (1.654) |
| Python `ratjson` (`ctypes`) | `parse` | 634.6 (0.995) | 518.6 (4.341) | 975.5 (1.771) |
| Python `ratjson` (`ctypes`) | `parse + get(ptr)` | 631.8 (1.000) | 513.4 (4.385) | 969.0 (1.782) |
| Python `ratjson` (`ctypes`) | `fmt (tape->compact)` | 2,313.4 (0.273) | 1,595.4 (1.411) | 3,180.1 (0.543) |
| Python `ratjson` (`ctypes`) | `loads` | 29.3 (21.559) | 13.1 (172.298) | 33.9 (50.975) |
| Python stdlib `json` | `json.loads(bytes)` | 145.8 (4.331) | 40.9 (55.063) | 165.2 (10.456) |
| Python stdlib `json` | `json.dumps(compact)` | 270.4 (2.335) | 35.5 (63.371) | 313.3 (5.512) |
| `simdjson v5.5.0 (haswell)` | `ondemand_validate` | 1,618.8 (0.390) | 643.6 (3.498) | 1,894.7 (0.912) |
| `simdjson v5.5.0 (haswell)` | `ondemand_get(ptr)` | 5,340.5 (0.118) | 4,599.8 (0.489) | 5,907.2 (0.292) |
| `simdjson v5.5.0 (haswell)` | `dom_parse` | 2,517.1 (0.251) | 703.8 (3.198) | 2,630.9 (0.656) |
| `simdjson v5.5.0 (haswell)` | `dom_get(ptr)` | 2,518.7 (0.251) | 704.0 (3.198) | 2,606.7 (0.663) |

> **Honest reading:** On full DOM/tape parse, industrial AVX2 `simdjson` (`dom_parse`) is **1.27×–3.65× faster** than proved pure-Rattle SWAR `ratjson_o3` (`parse`), and `ondemand_validate` is **1.74×–2.20× faster** on `twitter.json` and `citm_catalog.json`. On float-heavy `canada.json`, `ratjson_o3` syntax-only `validate` (`660.6 MB/s`, `3.407 ms`) edges `simdjson` `ondemand_validate` (`643.6 MB/s`, `3.498 ms`), largely because `simdjson` also converts numbers and unescapes strings during its walk. For a single early pointer, `simdjson` `ondemand_get` skips the rest of the document (`4,599.8–5,907.2 MB/s`). Compared to v0.1.0, `ratjson_o3` stayed flat or faster (`citm_catalog.json` `validate`: `1,087.6 -> 1,089.1 MB/s`, `canada.json` `validate`: `555.9 -> 660.6 MB/s`, `twitter.json` `validate`: `736.6 -> 736.4 MB/s`; `twitter.json` `parse` variance of `-4.3%` is ~0.04 ms at sub-millisecond scale). In this same run, Python `parse + get` is **4.3×–12.6× faster** than `json.loads(bytes)`, and tape `fmt` is **8.6×–44.9× faster** than `json.dumps`.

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
./scripts/remote_build.sh exec env RATJSON_LIB=/workspace/ratjson/bazel-bin/crates/json_ffi/libratjson.so PYTHONPATH=/workspace/ratjson/bindings/python python3 bench/run_compare.py --iters 50 --warmup 5
```

## License

MIT — see [LICENSE](LICENSE).
