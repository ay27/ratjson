# ratjson

Safe Rust bindings for `libratjson.so` — a formally verified RFC 8259 JSON parser, validator, RFC 6901 JSON Pointer & JSONPath query engine, structural diff engine, and formatter built in Rattle.

- **Zero default dependencies:** loads `libratjson.so` at runtime via `dlopen`/`dlsym`/`dlclose` using only `std` and `libdl`.
- **Optional `serde` feature:** zero-copy `serde::Deserializer<'de>` borrowing unescaped strings (`&'de str`) directly from the input slice.
- **Platform:** `x86_64-linux` only (`libratjson.so` targets `x86_64-linux`).

## Installation

Zero-dependency default build:

```toml
[dependencies]
ratjson = "0.4.0"
```

With optional Serde deserialization:

```toml
[dependencies]
ratjson = { version = "0.4.0", features = ["serde"] }
```

### Locating `libratjson.so`

`Library::open_default()` searches for `libratjson.so` in order:

1. `RATJSON_LIB` environment variable (recommended in production/CI)
2. `./libratjson.so`
3. `bazel-bin/crates/json_ffi/libratjson.so`
4. `<current_exe_dir>/libratjson.so`

You can also load an explicit path with `Library::open("/path/to/libratjson.so")`.

## Quickstart

### Validate, Parse, JSON Pointer, JSONPath, Options & Diff

```rust,no_run
use ratjson::{Library, ParseOptions};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let lib = Library::open_default()?;

    let opts = ParseOptions {
        max_depth: 64,
        max_nodes: 100_000,
        reject_duplicate_keys: true,
    };
    let input = br#"{"users":[{"name":"ada","score":99},{"name":"grace","score":100}]}"#;
    let doc = lib.parse_with_options(input, opts)?;

    // RFC 6901 JSON Pointer
    let first_name = doc.query_pointer("/users/0/name")?;
    assert_eq!(first_name.as_str()?, "ada");

    // JSONPath subset ($, .field, ['field'], [idx], [start:end], [*], .*, ..)
    let names: Vec<&str> = doc
        .jsonpath("$.users[*].name")?
        .into_iter()
        .map(|n| n.as_str().unwrap())
        .collect();
    assert_eq!(names, vec!["ada", "grace"]);

    // Structural JSON diff
    let other = br#"{"users":[{"name":"ada","score":99},{"name":"grace","score":101}]}"#;
    let (is_equal, patch) = lib.diff(input, other)?;
    assert!(!is_equal);
    println!("{}", patch.as_str()?);

    Ok(())
}
```

### Serde Deserialization (`features = ["serde"]`)

Unescaped strings and object keys borrow zero-copy directly from the input slice (`&'de str`), while escaped strings (including UTF-16 surrogate pairs) are decoded via `ratjson_unescape`.

```rust,no_run
use ratjson::{Library, ParseOptions};
use serde::Deserialize;

#[derive(Debug, Deserialize, PartialEq)]
struct User<'a> {
    name: &'a str, // zero-copy borrow directly from `input` when unescaped
    score: u64,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let lib = Library::open_default()?;
    let input = br#"{"name":"ada","score":99}"#;

    let user: User<'_> = lib.from_slice(input)?;
    assert_eq!(user, User { name: "ada", score: 99 });

    // Reject duplicate keys (including escaped equivalents like "a" vs "\u0061")
    let strict = ParseOptions {
        reject_duplicate_keys: true,
        ..ParseOptions::default()
    };
    assert!(lib.from_slice_with_options::<User<'_>>(br#"{"name":"a","\u006eame":"b","score":1}"#, strict).is_err());

    // Or deserialize a subtree from a pre-parsed Document
    let doc = lib.parse(br#"{"winner":{"name":"grace","score":100}}"#)?;
    let winner_node = doc.query_pointer("/winner")?;
    let winner: User<'_> = doc.deserialize_node(winner_node.index())?;
    assert_eq!(winner.name, "grace");

    Ok(())
}
```

## Verification Boundary & Platform

- **`crates/json_core` (`proved = True`):** Formally verified in Rattle / AnTT for termination (`#[total]`), zero OOB/overflow/panic, strict RFC 3629 UTF-8, declarative RFC 8259 grammar equivalence, compact formatting round-trip, `parse_u64`/`parse_i64` exactness, and `query_jsonpath` output index bounds (`zero unsafe`, `zero custom axioms`).
- **`crates/json_ffi` (`libratjson.so`, `proved = False`):** Thin C-ABI forwarding layer (20 `ratjson_*` exports, `VERSION = 0x000400`) calling the AnTT-proved `json_core`. Rattle requires `proved = False` for `extern "C" fn` / FFI boundaries, so no machine-code `verdict` covers `libratjson.so` itself.
- **`parse_f64`:** AnTT-proved for totality, RFC 8259 syntax, finiteness, and sign-bit preservation (including `-0.0`); exact binary64 round-to-nearest-even precision is verified by unit tests and cross-checks rather than formally proved.
- **`bindings/rust`:** Safe dynamic-loading Rust wrapper over `libratjson.so` (`x86_64-linux` only).

## License

MIT
