# ratjson

A formally verified RFC 8259 JSON parser, validator, RFC 6901 JSON Pointer & JSONPath query engine, streaming JSONL processor, structural diff engine, and formatter built in Rattle (**v0.4.0**) — **one verified core, three deliverables**:

1. **Static CLI (`ratjson_o3`)** — self-contained `x86_64-linux` static PIE ELF binary (`415,280` bytes, **zero `DT_NEEDED`**) with full machine-code verification.
2. **C-ABI Shared Library (`libratjson.so`)** — thin FFI forwarding layer (`294,256` bytes, `BIND_NOW`, `NODELETE`, max `GLIBC_2.34`) exporting **20** `ratjson_*` symbols (`bindings/c/ratjson.h`, `RATJSON_VERSION 0x000400`).
3. **Language Bindings** — zero-dependency Python (`ctypes` with auto-loaded CPython C-API extension `_ratjson_c` in the self-contained `cp312-linux_x86_64` wheel, beating stdlib `json.loads` out of the box) and zero-dependency Rust (`dlopen`/`dlsym`, optional zero-copy `serde::Deserializer`) bindings over `libratjson.so`.

> **Platform:** `x86_64-linux` only (`#![targets("x86_64-linux")]`).  
> **ABI Stability:** Retains the 32-byte `TapeNode` / `RatJsonNode` layout across `v0.1.0`–`v0.4.0`.

## Architecture

```text
crates/json_core   (proved = True, #[total], SWAR + RFC 3629 UTF-8 + RFC 8259 + RFC 6901 + JSONPath + num + options + diff)
   ├── crates/json_cli   (proved = True, o3 = True -> ratjson_o3 static PIE ELF)
   └── crates/json_ffi   (proved = False, thin C-ABI layer -> libratjson.so, 20 exports)
          ├── bindings/c       (ratjson.h + dlopen smoke test)
          ├── bindings/python  (stdlib ctypes + auto-loaded _ratjson_c extension / wheel)
          └── bindings/rust    (zero-dep dlopen/dlsym wrapper + optional serde::Deserializer)
```

## Verification Matrix

| Component | `proved` | What Is Verified | Notes |
|---|---|---|---|
| `crates/json_core` | `True` | AnTT proof of termination (`#[total]`), zero OOB/overflow/panic, `valid_tape` structural invariant (`start <= end <= input.len()`, container jump indices in bounds), `query_jsonpath` index bounds (`all_lt (length tape.now.nodes) res`), plus all functional theorems (`Swar`, `Utf8`, `Parser`, `Grammar`, `RoundTrip`, `Num`) | Pure Rattle library; streaming zero-tape `validate` + flat tape `parse` + `ParseOptions` + `query_many` + `query_jsonpath` + `diff_tapes`; zero `unsafe`, zero custom axioms; `31/31` unit tests |
| `crates/json_cli` (`ratjson_o3`) | `True` | Full machine-code `verdict` (`o3 = True`), static `x86_64-linux` PIE ELF (**zero `DT_NEEDED`**) | Subcommands: `validate`, `fmt`, `get` (`-p`/`--pointer`), `query`, `stats`, `validate-jsonl`, `stream`, `diff`, `bench`; `7/7` CLI tests |
| `crates/json_ffi` (`libratjson.so`) | `False` | Thin forwarding layer calling verified `json_core` | Rattle's FFI rule mandates `proved = False` for `extern "C" fn` / `rattle_join`; no machine-code `verdict` covers the `.so` |
| `bindings/{c,python,rust}` | N/A | Tested via `c_smoke_test` (`-std=c11 -Wall -Wextra -Werror -Wpedantic`), Python `unittest` (`22/22` auto `_ratjson_c` & `22/22` `RATJSON_NO_C_EXT=1`), Rust `cargo test` (`13/13` default zero-dep, `26/26` `--all-features` incl. `serde`) & Bazel `ratjson_test` (`13/13`) | Consumer bindings over `libratjson.so` (**20** C exports) |

### Proved Functional Correctness Theorems (`crates/json_core`)

All modules below verify at `proved = True` with zero `unproved`, zero custom axioms, zero `unsafe`, and all 64-bit SWAR fast-paths intact:

| Module | Spec & Proof Files | Key Proved Theorems & Scope |
|---|---|---|
| **`Swar`** | [`specs/Swar.antt`](crates/json_core/specs/Swar.antt), [`proofs/Swar.antt`](crates/json_core/proofs/Swar.antt) | SWAR ↔ scalar `twin` equivalence (`scan_twin_unique`, `scan_while_spec`, `scan_twin_eq_scalar`), carry-free per-lane proofs for `eq_zero_lanes`, `eq_byte_lanes`, `non_ws_lanes`, `special_string_lanes`, `special_unescape_lanes`, `non_digit_lanes` (`swar-non_digit_lanes-returns-clause-lanes`), branchless `tzcnt` `first_hi_byte` (`swar-first_hi_byte-returns-clause-first_nonzero`), `skip_digits_swar` (`swar-skip_digits_swar-returns-clause-scalar_eq`), inline 0/1-space `skip_ws` → `skip_ws_swar`, `skip_plain_string`, and `skip_plain_unescape`. |
| **`Utf8`** | [`specs/Utf8.antt`](crates/json_core/specs/Utf8.antt), [`proofs/Utf8.antt`](crates/json_core/proofs/Utf8.antt) | Strict RFC 3629 UTF-8 output soundness (`utf8_dfa_append`, `valid_utf8_append`, `valid_utf8_between_plain`, `parse_hex4` bounds, `validate_utf8_multibyte` valid slice, `push_utf8_scalar` preservation, and `utf8-unescape_string-returns-clause-valid_out`). |
| **`Parser`** | [`specs/Parser.antt`](crates/json_core/specs/Parser.antt), [`proofs/Parser.antt`](crates/json_core/proofs/Parser.antt) | `validate_with_limits` ↔ `parse_with_limits` equivalence (`spec_run_fuel_irrel`, `parser-validate_with_limits-returns-clause-refines_spec`, `parser-parse_with_limits-returns-clause-refines_spec`, `validate_parse_equiv`): agrees on `Ok` iff `Ok` with `valid_tape`, and exact same `JsonError` code & offset on `Err` (check-order parity covered by `validate_parse_check_order_parity_at_max_nodes`). |
| **`Grammar`** | [`specs/Grammar.antt`](crates/json_core/specs/Grammar.antt), [`proofs/RoundTrip.antt`](crates/json_core/proofs/RoundTrip.antt) | Declarative fuel-indexed RFC 8259 grammar (`JsonAst` / `JsonVal`, `rfc8259_value`, `rfc8259_doc`) and exact equivalence with executable parser/validator: `rfc8259_grammar_fuel_advances`, `rfc8259_grammar_equiv_spec_run`, `rfc8259_doc_equiv_spec_eval`, `validate_parse_rfc8259_equiv`, and `rfc8259_doc_valid`. |
| **`RoundTrip`** | [`specs/RoundTrip.antt`](crates/json_core/specs/RoundTrip.antt), [`proofs/RoundTrip.antt`](crates/json_core/proofs/RoundTrip.antt) | Semantic & code-level compact round-trip (`indent == 0` only): `spec_scan_number_complete`, `spec_scan_string_complete`, `spec_scan_number_sound`, `spec_scan_string_sound`, `rfc8259_emit_ast_roundtrip`, `rfc8259_doc_emit_compact`, `spec_eval_emit_compact`, `tape_encodes_ast` / `well_formed_tape` / `tape_matches_doc`, `spec_tape_eval_well_formed`, `parser-parse_with_limits-returns-clause-well_formed`, `serialize-format_node_into-returns-clause-compact_eq`, `spec_format_node_compact_eq_emit`, `spec_format_compact_eq_emit`, `format_compact_roundtrip`, and end-to-end `parse_format_roundtrip` (`compact = format_compact(input, &t1) ≡ emit_compact v`, re-validation `Ok ()`, `rfc8259_doc compact limits ≡ Ok v`, and idempotence). |
| **`Num`** | [`specs/Num.antt`](crates/json_core/specs/Num.antt), [`proofs/Num.antt`](crates/json_core/proofs/Num.antt) | Exact integer value equivalence for `parse_u64` / `parse_i64` (`dec_val_acc_positional`, `num-parse_u64-*`, `num-parse_i64-*`: strict RFC 8259 grammar, exact base-10 value in `ℕ` / `ℤ`, `-0 -> Ok(0)`, full `i64::MIN..=i64::MAX`, `ERR_INVALID_NUMBER` on syntax/overflow). See honest `parse_f64` boundary below. |
| **`JsonPath`** | [`specs/Lib.antt`](crates/json_core/specs/Lib.antt), [`proofs/Lib.antt`](crates/json_core/proofs/Lib.antt), [`proofs/Invariants.antt`](crates/json_core/proofs/Invariants.antt) | Iterative, zero-recursion `query_jsonpath` / `query_jsonpath_with_cap` (`crates/json_core/src/jsonpath.rt`, 35 `#[total]` functions): proves output tape-index bounds `all_lt (length tape.now.nodes) res` (`all_lt-{nil,get,push,set}` + 3 postcondition proofs + 21 loop invariants), `DEFAULT_MAX_NODES` (`ERR_NODE_LIMIT`) cap enforcement, and strict `ERR_INVALID_JSONPATH` validation. Supports `$`, `.name` (ASCII ident/`-`/`$`/valid UTF-8 `>= 0x80`), `.*`, `[*]`, `['...']`, `["..."]` (escapes + UTF-16 surrogates), `[i]` (signed/negative), `[start:end]` (RFC 9535 / Python clamping, step 1), and recursive descent `..name`/`..['k']`/`..["k"]`/`..*`/`..[*]`/`..[i]`/`..[start:end]` in deduplicated document order (O(k log k) bottom-up mergesort & dedup fallback). |

### Honest Verification Boundaries

- **`crates/json_ffi` (`libratjson.so`):** `proved = False` as required by Rattle for `extern "C" fn` / `rattle_join`; no machine-code `verdict` covers the `.so`.
- **`parse_f64` (Eisel-Lemire 128-bit fast path + exact `BigUint` fallback):** AnTT-proved for `#[total]` (zero panic/OOB/integer overflow), strict RFC 8259 syntax (`valid_rfc8259_number` via `num-scan_f64_parts-returns-clause-syntax_ok`), finite non-NaN output, exact sign-bit preservation including `-0.0`, and `ERR_INVALID_NUMBER`. Exact IEEE-754 binary64 round-to-nearest-even (RNE) rounding is **tested** (not formally proved) bit-for-bit via `to_bits()` unit tests (subnormals, `5e-324`, `2^-1075` boundary, subnormal→normal carry, `f64::MAX` / 31-digit overflow midpoint, halfway ties, `>770`-digit sticky fallback) plus a 2,072-case Python IEEE-754 cross-check.
- **Formatting round-trip:** Proved end-to-end for compact formatting (`indent == 0`: `format_compact` and `format_node_compact`). `format_pretty` (`indent > 0`) remains `#[total]`-only.
- **`tape_encodes_ast` & `parse()`:** `tape_encodes_ast` covers node tags, byte spans, valid RFC 8259 inner syntax, key/value alternation, and mutual container `extra` jump links (`TapeNode.flags` and `TapeNode.count` are checked by runtime tests). `parse_with_limits` exposes full `tape_matches_doc`; `parse()` uses `ParseLimits::default_limits()` and exposes `well_formed_tape`.
- **Target platform:** `x86_64-linux` only (`#![targets("x86_64-linux")]`).

## Roadmap

| Milestone | Status | Focus |
|---|---|---|
| **v0.1.0** | Shipped | Verified `json_core` (`proved = True`, `valid_tape`, `#[total]`), static PIE CLI `ratjson_o3`, `libratjson.so` (13 C exports), Python & Rust bindings, 318/318 `nst/JSONTestSuite`, up to 1,087.6 MB/s |
| **v0.2** | Shipped (4/4 proved) | SWAR ↔ scalar `twin`, RFC 3629 UTF-8 output soundness, `validate` ↔ `parse` equivalence, declarative RFC 8259 grammar equivalence, and compact round-trip (`parse_format_roundtrip`) |
| **v0.3** | Shipped (`v0.3.0`) | Multi-engine benchmarks (`simdjson v5.5.0`, `serde_json`, `sonic-rs`, `orjson`, `msgspec`, stdlib `json`, `jq`), compiled `_ratjson_c` beating stdlib `json.loads` (`1.12×–1.64×`), SWAR digit scanning + branchless `tzcnt`, verified `parse_u64`/`parse_i64` & bounded-proved `parse_f64` (`16B TapeNode` deferred for 32B ABI stability) |
| **v0.4** | Shipped (`v0.4.0`, 4/4) | Streaming `validate-jsonl` & `stream`, `ParseOptions` (`max_depth`/`max_nodes`/`--no-duplicate-keys`) across CLI/C/Python/Rust, `query_many` (`get -p` / `get_many`), structural `diff`, and proved JSONPath subset (`all_lt`, `query`, `ratjson_query_jsonpath`, **20** C exports) |
| **v0.5** | Partial | Prebuilt `x86_64-linux` Releases workflow (`v0.3.0`, `v0.4.0`), self-contained `cp312-linux_x86_64` wheel (`GLIBC_2.34`), Rust `serde::Deserializer` + crates.io metadata + GitHub Actions CI shipped; PyPI / crates.io registry uploads, older-glibc `manylinux` wheel, and multi-arch remain |

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for the full milestone checklist and verification boundary policy.

## Conformance (`nst/JSONTestSuite`)

Executed all **318** cases in `test_parsing/` via [`bench/run_conformance.py`](bench/run_conformance.py) (`v0.4.0` CLI + Python `ctypes` `0.47s`; clean-venv wheel `auto_c_ext` and `RATJSON_NO_C_EXT=1` `318/318` with `0` diffs across all engines):

| Target | `y_*` Accepted | `n_*` Rejected | `i_*` Accepted / Rejected | `y_*` `fmt` Round-Check | Crashes / Timeouts |
|---|---:|---:|---:|---:|---:|
| `ratjson_o3` CLI (`v0.4.0`) | **95 / 95** (100%) | **188 / 188** (100%) | 11 / 24 (35 total) | **95 / 95** (100%) | **0 / 0** |
| Python `ctypes` (`validate` / `parse` / `loads`) | **95 / 95** / **95 / 95** / **95 / 95** | **188 / 188** | 11 / 24 (`validate`/`parse` diffs: **0**) | — | **0 / 0** |
| Python wheel auto `_ratjson_c` (`validate` / `loads`) | **95 / 95** / **95 / 95** | **188 / 188** | 11 / 24 (`validate`/`loads` diffs: **0**) | — | **0 / 0** |

**`i_*` policy (identical across CLI, `ctypes`, and `_ratjson_c`):**
- **Accepted (11):** 10 syntactically valid RFC 8259 large/overflow/underflow numbers (stored as lossless raw byte spans on the tape) and `i_structure_500_nested_arrays.json` (within `DEFAULT_MAX_DEPTH = 1024`).
- **Rejected (24):** strict RFC 3629 UTF-8 violations, overlong/truncated sequences, out-of-range code points, UTF-8/UTF-16 BOMs, UTF-16 encodings, and lone or inverted UTF-16 surrogates (`ERR_INVALID_SURROGATE`).

## Real-Corpora Benchmarks (v0.3.0)

Measured with [`bench/run_full_bench.py`](bench/run_full_bench.py) (corpora stored outside the repository):

- **CPU / OS:** `AMD EPYC 7K62 48-Core Processor` (32 cores, `x86_64`), `Linux 5.4.119-19.0009.54`
- **Toolchains & Competitors:** Python `3.12.3`, `gcc`/`g++` `13.3.0`, `setuptools 84.2.1`, `jq-1.7`, `orjson 3.13.0`, `msgspec 0.23.0`, `rustc 1.99.0-nightly (d453bdd8f 2026-08-14)`, `cargo 1.99.0-nightly (eb98b54bc 2026-08-11)`, `serde_json 1.0.157`, `sonic-rs 0.5.12` (`cargo build --release --features sonic`, default `x86_64` target-cpu), `simdjson v5.5.0` (active ISA `haswell` / Intel/AMD AVX2, `-O3 -march=native -std=c++17`)
- **Methodology:** 5 warmup iterations + 50 measured iterations (except `jq` CLI: 2 warmup / 10 measured, which includes subprocess spawn, file I/O, and full parse/format overhead). Reports median latency (`ms`) and decimal throughput (`MB/s = bytes / 1e6 / s`). `fmt (tape->compact)` times serialization from a pre-parsed tape (matching `json.dumps` from a pre-parsed object) and preserves raw number spans without float re-formatting.
- **Scope caveats:**
  - `simdjson` `ondemand_validate` runs `stage1+recursive_walk(unescaped_key,get_string,get_number,get_bool,is_null)` — it unescapes keys/strings and converts numbers during traversal, whereas `ratjson` `validate` checks RFC 8259 syntax and strict RFC 3629 UTF-8 without numeric conversion or key unescaping.
  - `sonic-rs` `get_from_slice` is a lazy prefix scanner that stops at the matched value without validating the remainder of the document (e.g. `canada.json` pointer near byte 80 finishes in `0.0004 ms`; reported MB/s divides full file size by lookup time).

### Throughput Summary (`MB/s`, median `ms` in parentheses)

Pointers queried: `twitter.json` (`631,515` B) → `/statuses/0/user/screen_name`; `canada.json` (`2,251,051` B) → `/features/0/properties/name`; `citm_catalog.json` (`1,727,204` B) → `/performances/0/eventId`.

| Engine | Mode | `twitter.json` (0.632 MB) | `canada.json` (2.251 MB) | `citm_catalog.json` (1.727 MB) |
|---|---|---:|---:|---:|
| `ratjson_o3` CLI | `validate` | 942.3 (0.670) | 948.8 (2.372) | 1,396.9 (1.236) |
| `ratjson_o3` CLI | `parse` | 884.7 (0.713) | 708.6 (3.176) | 1,238.4 (1.394) |
| `ratjson_o3` CLI | `fmt (tape->compact)` | 2,532.9 (0.249) | 1,826.2 (1.232) | 3,151.8 (0.548) |
| Rust FFI (`libratjson.so`) | `validate` | 935.4 (0.675) | 883.3 (2.548) | 1,405.7 (1.229) |
| Rust FFI (`libratjson.so`) | `parse` | 910.4 (0.694) | 761.3 (2.957) | 1,263.5 (1.367) |
| Rust FFI (`libratjson.so`) | `fmt (tape->compact)` | 2,310.5 (0.273) | 1,674.7 (1.344) | 2,958.0 (0.584) |
| Py `ratjson` (`ctypes`) | `validate` | 844.5 (0.748) | 880.0 (2.558) | 1,323.7 (1.305) |
| Py `ratjson` (`ctypes`) | `parse` | 816.2 (0.774) | 756.6 (2.975) | 1,190.5 (1.451) |
| Py `ratjson` (`ctypes`) | `parse + get` | 809.1 (0.781) | 748.5 (3.007) | 1,184.1 (1.459) |
| Py `ratjson` (`ctypes`) | `fmt (tape->compact)` | 2,159.3 (0.293) | 1,539.8 (1.462) | 2,820.2 (0.612) |
| Py `ratjson` (`ctypes`) | `loads` | 29.2 (21.659) | 13.2 (170.464) | 33.5 (51.500) |
| Py `_ratjson_c` | `validate` | 940.9 (0.671) | 823.2 (2.735) | 1,394.5 (1.239) |
| Py `_ratjson_c` | `loads` | 195.4 (3.232) | 46.2 (48.673) | 267.3 (6.461) |
| Py `_ratjson_c` | `get (parse+ptr+mat)` | 897.9 (0.703) | 729.7 (3.085) | 1,263.7 (1.367) |
| Py `_ratjson_c` | `fmt (parse+compact)` | 640.5 (0.986) | 498.0 (4.520) | 876.8 (1.970) |
| Py stdlib `json` | `json.loads(bytes)` | 155.2 (4.070) | 41.5 (54.299) | 162.8 (10.608) |
| Py stdlib `json` | `json.dumps(compact)` | 272.3 (2.319) | 36.1 (62.350) | 309.4 (5.582) |
| `orjson v3.13.0` | `orjson.loads(bytes)` | 410.1 (1.540) | 250.2 (8.999) | 454.9 (3.797) |
| `orjson v3.13.0` | `orjson.dumps` | 2,119.8 (0.298) | 568.9 (3.957) | 2,895.4 (0.597) |
| `msgspec v0.23.0` | `msgspec.json.decode` | 313.6 (2.013) | 207.0 (10.875) | 319.7 (5.402) |
| `msgspec v0.23.0` | `msgspec.json.encode` | 1,244.3 (0.508) | 460.0 (4.894) | 2,432.0 (0.710) |
| `simdjson v5.5.0 (haswell)` | `ondemand_validate` | 1,672.4 (0.378) | 643.1 (3.500) | 1,896.4 (0.911) |
| `simdjson v5.5.0 (haswell)` | `ondemand_get` | 5,304.3 (0.119) | 4,601.7 (0.489) | 5,918.5 (0.292) |
| `simdjson v5.5.0 (haswell)` | `dom_parse` | 2,465.6 (0.256) | 701.5 (3.209) | 2,637.4 (0.655) |
| `simdjson v5.5.0 (haswell)` | `dom_get` | 2,453.6 (0.257) | 701.8 (3.208) | 2,640.8 (0.654) |
| Rust `serde_json 1.0.157` | `from_slice (DOM)` | 166.7 (3.787) | 170.4 (13.211) | 289.7 (5.963) |
| Rust `serde_json 1.0.157` | `from_slice + pointer` | 166.3 (3.797) | 170.2 (13.226) | 281.3 (6.141) |
| Rust `sonic-rs 0.5.12` | `from_slice (DOM)` | 745.7 (0.847) | 660.8 (3.407) | 967.4 (1.785) |
| Rust `sonic-rs 0.5.12` | `get_from_slice (lazy*)` | 368,660.2 (0.0017) | 5,613,593.5 (0.0004) | 10,001.1 (0.1727) |
| `jq` CLI (spawn, 2/10) | `jq empty` | 47.6 (13.273) | 45.1 (49.867) | 53.3 (32.405) |
| `jq` CLI (spawn, 2/10) | `jq -c .` | 27.6 (22.894) | 25.6 (87.784) | 39.0 (44.257) |

### Honest Takeaways

- **Wave 2 SWAR digit gains vs `v0.1.0`:** `ratjson_o3` `validate` jumped from `555.9 -> 948.8 MB/s` (**+70.7%**) on float-heavy `canada.json`, `736.6 -> 942.3 MB/s` (**+27.9%**) on `twitter.json`, and `1,087.6 -> 1,396.9 MB/s` (**+28.4%**) on `citm_catalog.json`.
- **Python `_ratjson_c.loads` beats stdlib `json.loads(bytes)` on all 3 corpora:** **1.26×** on `twitter.json` (`3.232` vs `4.070 ms`), **1.12×** on `canada.json` (`48.673` vs `54.299 ms`), and **1.64×** on `citm_catalog.json` (`6.461` vs `10.608 ms`). Specialized C/Rust loaders remain faster on eager full Python object materialization (`orjson`: `1.70×–5.41×`, `msgspec`: `1.20×–4.48×`).
- **Selective Python extraction & tape formatting:** `ctypes` `parse + get` is **5.2×–18.1× faster** than `json.loads(bytes)` (and `_ratjson_c.get` is **5.8×–17.6× faster**); tape-to-compact `fmt` is **7.9×–42.7× faster** than `json.dumps(compact)`.
- **Vs Rust parsers:** `ratjson_o3` `parse` is **4.16×–5.31× faster** than `serde_json` `from_slice`, and **1.07×–1.28× faster** than `sonic-rs` `from_slice` (built with default `x86_64` target-cpu). `sonic-rs` `get_from_slice` is much faster only because it performs lazy prefix scanning without validating the rest of the document.
- **Vs `simdjson v5.5.0 (haswell)` AVX2:** `simdjson` `dom_parse` is **2.78×** faster on `twitter.json`, **2.13×** faster on `citm_catalog.json`, and essentially tied on float-heavy `canada.json` (`701.5` vs `708.6 MB/s`). `simdjson` `ondemand_validate` is **1.77×** / **1.36×** faster on `twitter.json` / `citm_catalog.json`, while `ratjson_o3` syntax-only `validate` leads on `canada.json` (`948.8` vs `643.1 MB/s`, **1.48×**) — noting that `simdjson` also unescapes strings and converts numbers during its walk. For a single early pointer, `simdjson` `ondemand_get` skips the remainder of the document (`4,601.7–5,918.5 MB/s`).
- **Vs `jq` CLI:** `jq` figures include subprocess spawn and file I/O (2/10 iters), measuring `45.1–53.3 MB/s` (`jq empty`) and `25.6–39.0 MB/s` (`jq -c .`).

### Out-of-the-Box Python Wheel `loads()` (`v0.4.0`)

Measured inside a clean Python `3.12.3` venv installing `ratjson-0.4.0-cp312-cp312-linux_x86_64.whl` with **`RATJSON_LIB` and `PYTHONPATH` unset** (5 warmup / 50 measured iterations, median `ms`, decimal `MB/s = bytes / 1e6 / s`, equality checked against stdlib `json.loads`):

| Corpus | `ratjson.loads` (auto `_ratjson_c`) | stdlib `json.loads(bytes)` | Speedup vs stdlib | `RATJSON_NO_C_EXT=1` (`ctypes`) |
|---|---:|---:|---:|---:|
| `twitter.json` (`631,515` B) | **193.5 MB/s** (`3.263 ms`) | 157.5 MB/s (`4.010 ms`) | **1.23×** | 29.6 MB/s (`21.317 ms`) |
| `canada.json` (`2,251,051` B) | **46.6 MB/s** (`48.268 ms`) | 41.4 MB/s (`54.318 ms`) | **1.13×** | 13.8 MB/s (`163.051 ms`) |
| `citm_catalog.json` (`1,727,204` B) | **273.9 MB/s** (`6.305 ms`) | 168.2 MB/s (`10.268 ms`) | **1.63×** | 34.3 MB/s (`50.412 ms`) |

## Binary Artifacts (`v0.4.0`)

Inspected on `x86_64` Linux via `stat`, `readelf -d`/`-V`, and `nm -D --defined-only`:

| Artifact | Size (bytes) | Dynamic Tags / Max `GLIBC_*` | Exported `ratjson_*` Symbols |
|---|---:|---|---:|
| `ratjson_o3` | 415,280 | **Zero `DT_NEEDED`** (`FLAGS_1: PIE`, static-PIE `x86-64`) | N/A |
| `libratjson.so` | 294,256 | `NEEDED: [libc.so.6]`, `BIND_NOW`, `NOW NODELETE`, max **`GLIBC_2.34`** | **20** |
| `ratjson-0.4.0-cp312-cp312-linux_x86_64.whl` | 145,195 | Bundles `libratjson.so` (`294,256` B) + `_ratjson_c.cpython-312-x86_64-linux-gnu.so` (`73,704` B), both max **`GLIBC_2.34`** | 7 zip members |

Wheel SHA-256: `c79ba5fe89ae0b5dd7388ec2b397e60825554dfa5a086eb1f3a9e08dc9b76b76`.

Exported C-ABI symbols (`nm -D libratjson.so`, `RATJSON_VERSION = 0x000400`): `ratjson_buf_free`, `ratjson_buf_len`, `ratjson_buf_ptr`, `ratjson_diff`, `ratjson_doc_free`, `ratjson_doc_max_depth`, `ratjson_doc_node_count`, `ratjson_doc_nodes_ptr`, `ratjson_format`, `ratjson_parse`, `ratjson_parse_f64`, `ratjson_parse_i64`, `ratjson_parse_with_options`, `ratjson_query_jsonpath`, `ratjson_query_many`, `ratjson_query_pointer`, `ratjson_unescape`, `ratjson_validate`, `ratjson_validate_with_options`, `ratjson_version`.

## Quickstart

### CLI (`ratjson_o3`)

```bash
ratjson_o3 validate --no-duplicate-keys --max-depth 64 --max-nodes 100000 data.json
ratjson_o3 fmt --pretty 2 data.json
ratjson_o3 get --raw statuses[0].user.screen_name twitter.json
ratjson_o3 get -p /statuses/0/user/screen_name -p /search_metadata/count twitter.json
ratjson_o3 query --count '$.statuses[*].user.screen_name' twitter.json
ratjson_o3 query --raw '$.statuses[0:2].user.screen_name' twitter.json
ratjson_o3 stats data.json
ratjson_o3 validate-jsonl --no-duplicate-keys events.jsonl
ratjson_o3 stream --pointer /id --raw events.jsonl
ratjson_o3 diff a.json b.json
ratjson_o3 bench --iters 50 --mode parse twitter.json
```

### C (`bindings/c/ratjson.h`, 20 exports)

```c
#include "ratjson.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    const char *src = "{\"user\":{\"name\":\"ada\"},\"items\":[{\"id\":1},{\"id\":2}],\"n\":-42,\"x\":3.5}";
    uint32_t err_code = 0;
    size_t err_off = 0;
    RatJsonDoc *doc = ratjson_parse_with_options(
        (const uint8_t *)src, strlen(src),
        /*max_depth=*/64, /*max_nodes=*/1024, RATJSON_OPT_REJECT_DUPLICATE_KEYS,
        &err_code, &err_off);
    if (!doc) {
        fprintf(stderr, "parse error %u at %zu\n", err_code, err_off);
        return 1;
    }

    const uint8_t *ptrs[2] = {(const uint8_t *)"/user/name", (const uint8_t *)"/n"};
    const size_t lens[2] = {10, 2};
    size_t out_idx[2] = {0, 0};
    uint32_t out_rc[2] = {0, 0};
    ratjson_query_many(doc, (const uint8_t *)src, strlen(src), ptrs, lens, 2, out_idx, out_rc);

    const char *jp = "$.items[*].id";
    size_t jp_idx[8] = {0};
    size_t jp_count = 0;
    ratjson_query_jsonpath(
        doc, (const uint8_t *)src, strlen(src),
        (const uint8_t *)jp, strlen(jp), jp_idx, 8, &jp_count);
    /* Pass out_indices = NULL, out_cap = 0 for a 2-pass count query. */
    ratjson_doc_free(doc);

    int64_t iv = 0;
    double fv = 0.0;
    ratjson_parse_i64((const uint8_t *)"-42", 3, &iv);
    ratjson_parse_f64((const uint8_t *)"3.5", 3, &fv);

    uint32_t eq = 0;
    RatJsonBuf *diff_buf = NULL;
    const char *b = "{\"user\":{\"name\":\"grace\"},\"items\":[{\"id\":1},{\"id\":2}],\"n\":-42,\"x\":3.5}";
    if (ratjson_diff((const uint8_t *)src, strlen(src),
                     (const uint8_t *)b, strlen(b), &eq, &diff_buf) == RATJSON_ERR_OK) {
        fwrite(ratjson_buf_ptr(diff_buf), 1, ratjson_buf_len(diff_buf), stdout);
        putchar('\n');
        ratjson_buf_free(diff_buf);
    }
    return 0;
}
```

### Python (`bindings/python`, self-contained wheel or `ctypes`)

```bash
pip install ratjson-0.4.0-cp312-cp312-linux_x86_64.whl   # requires glibc >= 2.34, Python 3.12 x86_64
```

```python
import ratjson

raw = b'{"user": {"name": "ada"}, "scores": [1, 2, 3]}'
assert ratjson.validate(raw, reject_duplicate_keys=True)

with ratjson.parse(raw, max_depth=64, max_nodes=1024, reject_duplicate_keys=True) as doc:
    print(doc.get("/user/name"))                          # "ada"
    print(doc.get_many(["/user/name", "/missing"], allow_missing=True))
    print(doc.jsonpath("$.scores[-2:]"))                  # [2, 3]
    print(doc.fmt(indent=2).decode())

print(ratjson.jsonpath(raw, "$..name"))                   # ["ada"]
print(ratjson.diff(raw, b'{"user": {"name": "grace"}, "scores": [1, 2, 3]}'))
print(ratjson.parse_i64(b"-42"), ratjson.parse_f64(b"-0.0"))
print(ratjson.has_c_ext(), ratjson.loads(raw))            # auto-uses _ratjson_c unless RATJSON_NO_C_EXT=1
```

Set `RATJSON_NO_C_EXT=1` to force the pure `ctypes` path. See [`bindings/python/c_ext/README.md`](bindings/python/c_ext/README.md) for wheel bundling (`RATJSON_BUNDLE_LIB`), `load_library()`, and standalone `_ratjson_c` builds.

### Rust (`bindings/rust`, zero default deps + optional `serde`)

```rust
use ratjson::{Library, ParseOptions};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let lib = Library::open_default()?;
    let opts = ParseOptions { max_depth: 64, max_nodes: 1024, reject_duplicate_keys: true };
    let input = br#"{"hello":"world","items":[{"id":1},{"id":2}],"n":7}"#;
    let doc = lib.parse_with_options(input, opts)?;
    let hits = doc.query_many(&["/hello", "/n"])?;
    let ids = doc.jsonpath("$.items[*].id")?;
    println!("{} ({} nodes, {} matches)", hits[0].as_ref().unwrap().unescaped_string()?, doc.node_count(), ids.len());

    let (is_equal, patch) = lib.diff(input, br#"{"hello":"rust","items":[{"id":1},{"id":2}],"n":7}"#)?;
    println!("equal={is_equal} diff={}", patch.as_str()?);
    println!("{} {}", lib.parse_i64(b"-42")?, lib.parse_f64(b"3.5")?);
    Ok(())
}
```

With `features = ["serde"]` (`bindings/rust/src/serde_de.rs`, `#![forbid(unsafe_code)]`, zero-copy `&'de str` on unescaped strings/keys; see [`bindings/rust/README.md`](bindings/rust/README.md)):

```rust
use ratjson::Library;
use serde::Deserialize;

#[derive(Deserialize)]
struct User<'a> { name: &'a str, score: u64 }

let lib = Library::open_default()?;
let user: User<'_> = lib.from_slice(br#"{"name":"ada","score":99}"#)?;
```

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on `ubuntu-24.04` (`permissions: contents: read`, verifying `SHA256SUMS.txt` before loading artifacts) across three jobs: `c` (CLI + strict `c_smoke_test`), `python` (Python 3.12 `ctypes` with `RATJSON_NO_C_EXT=1` + compiled `_ratjson_c`), and `rust` (`cargo test` default, `--all-features`, and `cargo package --list --allow-dirty`). It defaults to `release_tag: v0.4.0` (covering `ratjson_query_jsonpath` once the `v0.4.0` release is published).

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
./scripts/remote_build.sh exec env RATJSON_LIB=/workspace/ratjson/bazel-bin/crates/json_ffi/libratjson.so cargo test --manifest-path bindings/rust/Cargo.toml --all-features
```

### Conformance & Benchmarks

Corpora are kept outside the repository (default `/workspace/bench_json/` inside the build container):

```bash
./scripts/remote_build.sh exec python3 bench/run_conformance.py --cext-path /workspace/bench_json/cext_build
./scripts/remote_build.sh exec python3 bench/run_full_bench.py
```

## License

MIT — see [LICENSE](LICENSE).
