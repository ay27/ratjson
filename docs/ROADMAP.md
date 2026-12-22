# ratjson Roadmap

This document tracks shipped baselines and upcoming milestones for `ratjson`. See [`README.md`](../README.md) for current benchmark methodology, conformance details, build instructions, and quickstart examples.

> **Current target platform:** `x86_64-linux` only (`#![targets("x86_64-linux")]`).  
> **Verification boundary:** `crates/json_core` and `crates/json_cli` remain `proved = True`. Only `crates/json_ffi` (`libratjson.so`) is `proved = False`, as required by Rattle for `extern "C" fn` / `rattle_join`.

## v0.1.0 — Verified Core & Initial Deliverables (Shipped)

- **Verified core (`crates/json_core`, `proved = True`):** Pure Rattle library with AnTT proofs of termination (`#[total]`), zero OOB/overflow/panic, and the `valid_tape` structural invariant (`start <= end <= input.len()`, container jump indices in bounds). Implements SWAR fast-paths, strict RFC 3629 UTF-8 validation, RFC 8259 parsing/validation, and RFC 6901 JSON Pointer lookup with zero `unsafe` and zero custom axioms.
- **Static CLI (`crates/json_cli`, `ratjson_o3`, `proved = True`):** Full machine-code `verdict` (`o3 = True`), `x86_64-linux` static PIE ELF (`265,064` bytes at v0.1.0, zero `DT_NEEDED`). Subcommands: `validate`, `fmt`, `get`, `stats`, `bench`.
- **C-ABI shared library (`crates/json_ffi`, `libratjson.so`, `proved = False`):** Thin FFI forwarding layer (`214,864` bytes at v0.1.0, `BIND_NOW`, `NODELETE`) exporting 13 `ratjson_*` symbols defined in [`bindings/c/ratjson.h`](../bindings/c/ratjson.h).
- **Language bindings:** Zero-dependency Python `ctypes` bindings (plus optional CPython C-API extension under `bindings/python/c_ext/`) and zero-dependency Rust `dlopen`/`dlsym` bindings (`bindings/rust`).
- **Conformance:** `318 / 318` `nst/JSONTestSuite` cases executed (`95 / 95` `y_*` accepted, `188 / 188` `n_*` rejected, `11 / 24` `i_*` accepted/rejected consistently across CLI/`validate`/`parse`/`loads`, `95 / 95` `y_*` `fmt` round-check, `0` crashes/timeouts).
- **Measured real-corpus throughput (`AMD EPYC 7K62`, `x86_64-linux`):** Up to `1,087.6 MB/s` (`citm_catalog.json` `validate`), `736.6 MB/s` (`twitter.json` `validate`), and `555.9 MB/s` (`canada.json` `validate`); tape-to-compact `fmt` up to `3,281.8 MB/s`.

## v0.2 — Functional Correctness Proofs (Shipped)

Strengthened formal specifications and AnTT proofs in `crates/json_core` (`proved = True`, zero `unproved`, zero custom axioms, zero `unsafe`, 64-bit SWAR fast-paths intact):

- [x] SWAR ↔ scalar `twin` equivalence (`skip_ws`, `skip_plain_string`, `skip_plain_unescape`) — proved in [`specs/Swar.antt`](../crates/json_core/specs/Swar.antt) & [`proofs/Swar.antt`](../crates/json_core/proofs/Swar.antt)
- [x] Strict RFC 3629 UTF-8 output soundness of `unescape_string` — proved in [`specs/Utf8.antt`](../crates/json_core/specs/Utf8.antt) & [`proofs/Utf8.antt`](../crates/json_core/proofs/Utf8.antt)
- [x] `validate_with_limits` ↔ `parse_with_limits` language & exact `JsonError` equivalence — proved in [`specs/Parser.antt`](../crates/json_core/specs/Parser.antt) & [`proofs/Parser.antt`](../crates/json_core/proofs/Parser.antt) (`validate_parse_equiv`; check-order parity tested by `validate_parse_check_order_parity_at_max_nodes`)
- [x] Compact round-trip (`parse_with_limits` ↔ `format_compact`, `indent == 0`) & declarative RFC 8259 grammar equivalence — proved in [`specs/Grammar.antt`](../crates/json_core/specs/Grammar.antt), [`specs/RoundTrip.antt`](../crates/json_core/specs/RoundTrip.antt) & [`proofs/RoundTrip.antt`](../crates/json_core/proofs/RoundTrip.antt) (`rfc8259_doc_equiv_spec_eval`, `validate_parse_rfc8259_equiv`, `rfc8259_doc_emit_compact`, `tape_matches_doc`, `parse_format_roundtrip`). `format_pretty` (`indent > 0`) remains `#[total]`-only; `tape_encodes_ast` omits `TapeNode.flags` and `TapeNode.count` (runtime-tested).

## v0.3 — Performance & Competitive Benchmarks (Shipped in v0.3.0)

Benchmarked `ratjson` honestly against industrial parsers and optimized verified hot paths:

- [x] Head-to-head comparison vs `simdjson` (`v5.5.0`, `haswell` AVX2; [`bench/run_full_bench.py`](../bench/run_full_bench.py), [`bench/simdjson_bench.cpp`](../bench/simdjson_bench.cpp)) — results recorded in [`README.md`](../README.md#real-corpora-benchmarks-v030)
- [x] Head-to-head comparison vs `serde_json` (`1.0.157`), `sonic-rs` (`0.5.12`, default `x86_64` target-cpu), `orjson` (`3.13.0`), `msgspec` (`0.23.0`), stdlib `json`, and `jq` (`1.7`, subprocess spawn overhead noted) — results recorded in [`README.md`](../README.md#real-corpora-benchmarks-v030)
- [x] Built and benchmarked `bindings/python/c_ext/` (`_ratjson_c` `0.3.0`, Python 3.12 + `python3-dev`) — beats stdlib `json.loads(bytes)` on all 3 corpora (`1.12×–1.64×`), passes `11/11` unit tests and `318/318` `JSONTestSuite`; details in [`bindings/python/c_ext/README.md`](../bindings/python/c_ext/README.md)
- [x] SWAR digit scanning + branchless `tzcnt` (`first_hi_byte`) + inline 0/1-space `skip_ws` fast path (`swar-non_digit_lanes-returns-clause-lanes`, `swar-skip_digits_swar-returns-clause-scalar_eq`) — lifted `ratjson_o3` `canada.json` `validate` from `555.9` (`v0.1.0`) / `660.6` (`v0.2`) to `948.8 MB/s`
- [ ] Compact 16-byte `TapeNode` layout — **deferred / won't-do** (keeping 32-byte `TapeNode` / `RatJsonNode` for C-ABI stability across `v0.1.0`–`v0.4.0`)
- [x] Verified numeric decoders (`parse_u64`, `parse_i64`, `parse_f64` in [`specs/Num.antt`](../crates/json_core/specs/Num.antt) & [`proofs/Num.antt`](../crates/json_core/proofs/Num.antt)) — `parse_u64`/`parse_i64` prove exact base-10 value equality in `ℕ` / `ℤ` (`-0 -> Ok(0)`); `parse_f64` (128-bit Eisel-Lemire + exact `BigUint` fallback) proves `#[total]`, RFC 8259 syntax, finite non-NaN output, and sign-bit preservation, while exact IEEE-754 binary64 RNE rounding is tested bit-for-bit (`to_bits()` + 2,072-case Python cross-check)

## v0.4 — Production Features (Shipped in v0.4.0, 4/4)

Expanded streaming, safety limits, batch queries, structural diff, and JSONPath while keeping per-operation `#[total]` termination guarantees:

- [x] NDJSON / JSONL streaming engine (`validate_jsonl_line`, CLI `validate-jsonl` and `stream`, constant memory via `read_until(b'\n')`, preserves invalid UTF-8 bytes for `ERR_INVALID_UTF8`)
- [x] `ParseOptions` / `ParseLimits` exposure across C-ABI (`ratjson_validate_with_options`, `ratjson_parse_with_options`), Python (`max_depth`, `max_nodes`, `reject_duplicate_keys`), Rust (`ParseOptions`), and CLI (`--max-depth`, `--max-nodes`, `--no-duplicate-keys`), with strict duplicate-key rejection (`ERR_DUPLICATE_KEY = 15`, anti-smuggling)
- [x] Batch multi-pointer extraction (`query_many`, `ratjson_query_many`, CLI `get -p`/`--pointer`, Python `doc.get_many`, Rust `doc.query_many`) and structural diff (`diff_tapes`, `format_diff_json`, `ratjson_diff`, CLI `diff`, Python `diff`, Rust `lib.diff`)
- [x] JSONPath subset (`crates/json_core/src/jsonpath.rt`, `ERR_INVALID_JSONPATH = 16`, 35 `#[total]` iterative functions proved `all_lt (length tape.now.nodes) res` via [`specs/Lib.antt`](../crates/json_core/specs/Lib.antt), [`proofs/Lib.antt`](../crates/json_core/proofs/Lib.antt), and [`proofs/Invariants.antt`](../crates/json_core/proofs/Invariants.antt)): supports `$`, `.name`, `.*`, `[*]`, `['...']`/`["..."]` (escapes + UTF-16 surrogates), signed `[i]`, `[start:end]` (step 1), and recursive descent `..` in deduplicated document order; exposed as CLI `query`, 20th C export `ratjson_query_jsonpath`, Python `doc.jsonpath`/`doc.jsonpath_indices`/`ratjson.jsonpath`, and Rust `Document::jsonpath`/`jsonpath_bytes`

## v0.5 — Distribution & Ecosystem (In Progress)

Make verified binaries and bindings straightforward to consume across toolchains:

- [x] Prebuilt `x86_64-linux` GitHub Releases (`v0.3.0` shipped; `v0.4.0` release artifacts built & verified: static CLI, `libratjson.so`, `ratjson.h`, SHA-256, `20` C exports; `.github/workflows/ci.yml` targets `v0.4.0` once tagged/published)
- [x] Self-contained `cp312-linux_x86_64` wheel (`ratjson-0.4.0-cp312-cp312-linux_x86_64.whl`, `145,195` B, bundling `libratjson.so` + `_ratjson_c`, both max `GLIBC_2.34`) with auto-accelerated `ratjson.loads()` and `RATJSON_NO_C_EXT=1` fallback
- [x] Rust `serde::Deserializer` (`features = ["serde"]`, `#![forbid(unsafe_code)]`, zero-copy `&'de str` on unescaped strings/keys, `float_roundtrip` dev-dep note for `canada.json`), crates.io metadata in [`bindings/rust/Cargo.toml`](../bindings/rust/Cargo.toml), and GitHub Actions CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml))
- [ ] Older-glibc `manylinux_x86_64` wheel + PyPI upload (current self-contained wheel requires `GLIBC_2.34`)
- [ ] crates.io registry upload for `ratjson`
- [ ] Multi-arch (`aarch64-linux` / macOS) tracking upstream Rattle; narrow `json_ffi` unproved boundary as Rattle evolves

## Verification Boundary Policy

| Component | Target Status | Policy |
|---|---|---|
| `crates/json_core` | `proved = True` | Never regress; all new fast-paths, decoders, and JSONPath evaluators carry proofs (`31/31` unit tests at `v0.4.0`) |
| `crates/json_cli` | `proved = True` | Full machine-code `verdict` (`o3 = True`), static `x86_64-linux` PIE ELF (`415,280` bytes, `7/7` CLI tests at `v0.4.0`) |
| `crates/json_ffi` | `proved = False` | Required by Rattle for `extern "C" fn` / `rattle_join`; no machine-code `verdict` covers `libratjson.so` (`294,256` bytes, **20** exports, max `GLIBC_2.34` at `v0.4.0`) today — narrow as Rattle evolves |
