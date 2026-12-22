# ratjson Roadmap

This document tracks shipped baselines and upcoming milestones for `ratjson`. See [`README.md`](../README.md) for current benchmark methodology, conformance details, build instructions, and quickstart examples.

> **Current target platform:** `x86_64-linux` only (`#![targets("x86_64-linux")]`).  
> **Verification boundary:** `crates/json_core` and `crates/json_cli` remain `proved = True`. Only `crates/json_ffi` (`libratjson.so`) is `proved = False`, as required by Rattle for `extern "C" fn` / `rattle_join`.

## v0.1.0 — Verified Core & Initial Deliverables (Shipped)

- **Verified core (`crates/json_core`, `proved = True`):** Pure Rattle library with AnTT proofs of termination (`#[total]`), zero OOB/overflow/panic, and the `valid_tape` structural invariant (`start <= end <= input.len()`, container jump indices in bounds). Implements SWAR fast-paths, strict RFC 3629 UTF-8 validation, RFC 8259 parsing/validation, and RFC 6901 JSON Pointer lookup with zero `unsafe` and zero custom axioms.
- **Static CLI (`crates/json_cli`, `ratjson_o3`, `proved = True`):** Full machine-code `verdict` (`o3 = True`), `x86_64-linux` static PIE ELF (`265,064` bytes, zero `DT_NEEDED`). Subcommands: `validate`, `fmt`, `get`, `stats`, `bench`.
- **C-ABI shared library (`crates/json_ffi`, `libratjson.so`, `proved = False`):** Thin FFI forwarding layer (`214,864` bytes, `BIND_NOW`, `NODELETE`) exporting 13 `ratjson_*` symbols defined in [`bindings/c/ratjson.h`](../bindings/c/ratjson.h).
- **Language bindings:** Zero-dependency Python `ctypes` bindings (plus an optional CPython C-API extension template under `bindings/python/c_ext/`) and zero-dependency Rust `dlopen`/`dlsym` bindings (`bindings/rust`).
- **Conformance:** `318 / 318` `nst/JSONTestSuite` cases executed (`95 / 95` `y_*` accepted, `188 / 188` `n_*` rejected, `11 / 24` `i_*` accepted/rejected consistently across CLI/`validate`/`parse`/`loads`, `95 / 95` `y_*` `fmt` round-check, `0` crashes/timeouts).
- **Measured real-corpus throughput (`AMD EPYC 7K62`, `x86_64-linux`):** Up to `1,087.6 MB/s` (`citm_catalog.json` `validate`), `736.6 MB/s` (`twitter.json` `validate`), and `555.9 MB/s` (`canada.json` `validate`); tape-to-compact `fmt` up to `3,281.8 MB/s`.

## v0.2 — Functional Correctness Proofs (Active)

Strengthen formal specifications and AnTT proofs in `crates/json_core` without sacrificing `proved = True`, zero custom axioms, zero `unsafe`, or 64-bit SWAR fast-paths:

- [x] SWAR ↔ scalar `twin` equivalence (`skip_ws`, `skip_plain_string`, `skip_plain_unescape`) — proved in [`specs/Swar.antt`](../crates/json_core/specs/Swar.antt) & [`proofs/Swar.antt`](../crates/json_core/proofs/Swar.antt) (`scan_twin_unique`, `scan_while_spec`, `scan_twin_eq_scalar`, per-lane proofs for `eq_zero_lanes`, `eq_byte_lanes`, `non_ws_lanes`, `special_string_lanes`, `special_unescape_lanes`, `first_hi_byte`, and scalar equivalence for all three scanners)
- [x] Strict RFC 3629 UTF-8 output soundness of `unescape_string` — proved in [`specs/Utf8.antt`](../crates/json_core/specs/Utf8.antt) & [`proofs/Utf8.antt`](../crates/json_core/proofs/Utf8.antt) (`utf8_dfa_append`, `valid_utf8_append`, `valid_utf8_between_plain`, `parse_hex4` bounds, `validate_utf8_multibyte` valid slice, `push_utf8_scalar` preservation, and `utf8-unescape_string-returns-clause-valid_out`)
- [x] `validate_with_limits` ↔ `parse_with_limits` language & exact `JsonError` equivalence — proved in [`specs/Parser.antt`](../crates/json_core/specs/Parser.antt) & [`proofs/Parser.antt`](../crates/json_core/proofs/Parser.antt) (`spec_run_fuel_irrel`, `parser-validate_with_limits-returns-clause-refines_spec`, `parser-parse_with_limits-returns-clause-refines_spec`, and `validate_parse_equiv`; aligns `validate_with_limits` `max_nodes` check order with `parse_with_limits`, tested by `validate_parse_check_order_parity_at_max_nodes`)
- [ ] Round-trip (`parse` ↔ `format_compact`) & minimal RFC 8259 spec parser equivalence

## v0.3 — Performance & Competitive Benchmarks (Planned)

Benchmark `ratjson` honestly against industrial parsers and optimize verified hot paths:

- [x] Head-to-head comparison vs `simdjson` (`v5.5.0`, `haswell` AVX2; [`bench/run_compare.py`](../bench/run_compare.py), [`bench/simdjson_bench.cpp`](../bench/simdjson_bench.cpp)) — results recorded in [`README.md`](../README.md#head-to-head-vs-simdjson-v02)
- [ ] Head-to-head comparison vs `serde_json` / `sonic-rs` (Rust), `orjson` / `msgspec` (Python), and `jq` (CLI)
- [ ] Build and benchmark `bindings/python/c_ext/` CPython C-API extension to beat stdlib `_json` on eager `loads()`
- [ ] SWAR digit scanning for float-heavy corpora (`canada.json`)
- [ ] Compact 16-byte `TapeNode` layout evaluation (vs current 32 bytes)
- [ ] Verified numeric decoders (`i64`/`u64`/`f64`, e.g. Eisel-Lemire fast path + exact fallback)

## v0.4 — Production Features (Planned)

Expand streaming, safety limits, and query ergonomics while keeping per-operation termination guarantees:

- [ ] NDJSON / JSONL streaming engine (`validate-jsonl` / `stream`, constant memory, `#[total]` per line)
- [ ] `ParseLimits` exposure in C-ABI / Python / Rust (`ratjson_parse_with_limits`) and strict duplicate-key rejection mode (anti-smuggling for gateways/JWT)
- [ ] Batch multi-pointer extraction (`doc.get_many([...])`), JSONPath subset (`$.items[*].id`), and `ratjson diff`

## v0.5 — Distribution & Ecosystem (Planned)

Make verified binaries and bindings straightforward to consume across toolchains:

- [ ] Prebuilt `x86_64-linux` GitHub Releases (static CLI, `libratjson.so`, `ratjson.h`, SHA-256, AnTT verdict summary)
- [ ] `manylinux_x86_64` Python wheels bundling `libratjson.so` + compiled `_ratjson_c`
- [ ] Rust crate polish + `serde::Deserializer` bridge + `cargo test` CI
- [ ] Multi-arch (`aarch64-linux` / macOS) tracking upstream Rattle; narrow `json_ffi` unproved boundary as Rattle evolves

## Verification Boundary Policy

| Component | Target Status | Policy |
|---|---|---|
| `crates/json_core` | `proved = True` | Never regress; all new fast-paths and decoders carry proofs |
| `crates/json_cli` | `proved = True` | Full machine-code `verdict` (`o3 = True`), static `x86_64-linux` PIE ELF |
| `crates/json_ffi` | `proved = False` | Required by Rattle for `extern "C" fn` / `rattle_join`; no machine-code `verdict` covers `libratjson.so` today — narrow as Rattle evolves |
