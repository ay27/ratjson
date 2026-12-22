#![cfg(feature = "serde")]

use std::borrow::Cow;
use std::collections::BTreeMap;
use std::error::Error as StdError;
use std::path::Path;

use ratjson::{ERR_DUPLICATE_KEY, ERR_UNEXPECTED_BYTE, Library, ParseOptions, SerdeError};
use serde::Deserialize;
use serde::de::IgnoredAny;

fn open_lib() -> Library {
    Library::open_default().expect("failed to load libratjson.so")
}

fn assert_borrowed_from(slice: &str, input: &[u8]) {
    let base = input.as_ptr() as usize;
    let end = base + input.len();
    let ptr = slice.as_ptr() as usize;
    assert!(
        ptr >= base && ptr + slice.len() <= end,
        "expected {slice:?} ({ptr:#x}..{:#x}) to borrow directly inside input ({base:#x}..{end:#x})",
        ptr + slice.len()
    );
}

#[derive(Debug, Deserialize, PartialEq)]
struct ZeroCopyRecord<'a> {
    id: u64,
    name: &'a str,
    #[serde(borrow)]
    tag: Cow<'a, str>,
    #[serde(borrow)]
    note: Cow<'a, str>,
    active: bool,
    empty: Option<u32>,
    score: Option<f64>,
}

#[test]
fn derive_struct_and_true_zero_copy_borrowing() {
    let lib = open_lib();
    let input = br#"{"id":42,"name":"ada-lovelace","tag":"plain-tag","note":"line1\nline2","active":true,"empty":null,"score":98.5}"#;

    let rec: ZeroCopyRecord<'_> = lib.from_slice(input).expect("deserialize should succeed");
    assert_eq!(rec.id, 42);
    assert_eq!(rec.name, "ada-lovelace");
    assert_eq!(rec.tag, Cow::Borrowed("plain-tag"));
    assert_eq!(rec.note, Cow::<str>::Owned("line1\nline2".to_owned()));
    assert!(rec.active);
    assert_eq!(rec.empty, None);
    assert_eq!(rec.score, Some(98.5));

    // Verify true zero-copy borrowing: pointers lie inside `input` even after `Document` is dropped.
    assert_borrowed_from(rec.name, input);
    match &rec.tag {
        Cow::Borrowed(s) => assert_borrowed_from(s, input),
        Cow::Owned(_) => panic!("unescaped Cow<str> should borrow zero-copy"),
    }
    assert!(matches!(rec.note, Cow::Owned(_)));

    // Escaped string cannot be borrowed as `&str` and must return a clean error.
    let err = lib.from_slice::<&str>(br#""has\nescape""#).unwrap_err();
    assert!(err.offset().is_some());
}

#[test]
fn zero_copy_borrow_for_object_keys_and_subtree() {
    let lib = open_lib();
    let input = br#"{"outer":{"alpha":"one","beta":"two"}}"#;

    let map: BTreeMap<&str, BTreeMap<&str, &str>> = lib.from_slice(input).unwrap();
    for (outer_k, inner) in &map {
        assert_borrowed_from(outer_k, input);
        for (k, v) in inner {
            assert_borrowed_from(k, input);
            assert_borrowed_from(v, input);
        }
    }
    assert_eq!(map["outer"]["alpha"], "one");
    assert_eq!(map["outer"]["beta"], "two");

    // Deserialize a subtree via `Document::deserialize_node` and `NodeRef::deserialize`,
    // dropping the Document before inspecting borrowed `&str` values.
    let inner_borrowed: BTreeMap<&str, &str> = {
        let doc = lib.parse(input).unwrap();
        let node = doc.query_pointer("/outer").unwrap();
        let via_node_ref: BTreeMap<&str, &str> = node.deserialize().unwrap();
        assert_eq!(via_node_ref["alpha"], "one");
        doc.deserialize_node(node.index()).unwrap()
    };
    assert_eq!(inner_borrowed["beta"], "two");
    assert_borrowed_from(inner_borrowed["beta"], input);
}

#[derive(Debug, Deserialize, PartialEq)]
struct EscapedFields {
    #[serde(rename = "a")]
    alpha: String,
    #[serde(rename = "quote\"key")]
    quote_key: String,
    #[serde(rename = "nl\nkey")]
    nl_key: String,
    #[serde(rename = "\u{1F600}")]
    emoji_key: String,
}

#[test]
fn escaped_strings_and_escaped_keys() {
    let lib = open_lib();
    let input = br#"{"\u0061":"hello \"world\"\nline2","quote\"key":"\uD83D\uDE00","nl\nkey":"tab\there\\slash","\uD83D\uDE00":"smile \uD83D\uDE00"}"#;

    let parsed: EscapedFields = lib.from_slice(input).unwrap();
    assert_eq!(
        parsed,
        EscapedFields {
            alpha: "hello \"world\"\nline2".to_owned(),
            quote_key: "\u{1F600}".to_owned(),
            nl_key: "tab\there\\slash".to_owned(),
            emoji_key: "smile \u{1F600}".to_owned(),
        }
    );

    let as_value: serde_json::Value = lib.from_slice(input).unwrap();
    let expected: serde_json::Value = serde_json::from_slice(input).unwrap();
    assert_eq!(as_value, expected);
}

#[test]
fn numbers_integers_signed_unsigned_zero_and_floats() {
    let lib = open_lib();

    // 0, -0, -0.0
    assert_eq!(lib.from_slice::<i64>(b"0").unwrap(), 0);
    assert_eq!(lib.from_slice::<u64>(b"0").unwrap(), 0);
    assert_eq!(lib.from_slice::<i64>(b"-0").unwrap(), 0);
    assert_eq!(lib.from_slice::<u64>(b"-0").unwrap(), 0);
    assert_eq!(lib.from_slice::<i32>(b"-0").unwrap(), 0);
    assert_eq!(lib.from_slice::<u8>(b"-0").unwrap(), 0);

    let neg_zero_int_as_f64: f64 = lib.from_slice(b"-0").unwrap();
    assert_eq!(neg_zero_int_as_f64, 0.0);
    assert!(neg_zero_int_as_f64.is_sign_negative());

    let neg_zero_float: f64 = lib.from_slice(b"-0.0").unwrap();
    assert_eq!(neg_zero_float, 0.0);
    assert!(neg_zero_float.is_sign_negative());
    let neg_zero_f32: f32 = lib.from_slice(b"-0.0").unwrap();
    assert!(neg_zero_f32.is_sign_negative());

    let neg_zero_val: serde_json::Value = lib.from_slice(b"-0.0").unwrap();
    assert!(neg_zero_val.as_f64().unwrap().is_sign_negative());
    let neg_zero_int_val: serde_json::Value = lib.from_slice(b"-0").unwrap();
    assert_eq!(neg_zero_int_val.as_i64(), Some(0));

    // i64::MIN, i64::MAX, i64::MAX + 1, u64::MAX
    assert_eq!(lib.from_slice::<i64>(b"-9223372036854775808").unwrap(), i64::MIN);
    assert_eq!(lib.from_slice::<i64>(b"9223372036854775807").unwrap(), i64::MAX);
    assert_eq!(
        lib.from_slice::<u64>(b"9223372036854775808").unwrap(),
        (i64::MAX as u64) + 1
    );
    assert_eq!(
        lib.from_slice::<u64>(b"18446744073709551615").unwrap(),
        u64::MAX
    );

    // Narrow integer bounds
    assert_eq!(lib.from_slice::<i8>(b"-128").unwrap(), i8::MIN);
    assert_eq!(lib.from_slice::<i8>(b"127").unwrap(), i8::MAX);
    assert!(lib.from_slice::<i8>(b"128").is_err());
    assert!(lib.from_slice::<i8>(b"-129").is_err());
    assert_eq!(lib.from_slice::<u8>(b"255").unwrap(), u8::MAX);
    assert!(lib.from_slice::<u8>(b"256").is_err());
    assert!(lib.from_slice::<u8>(b"-1").is_err());
    assert_eq!(lib.from_slice::<i16>(b"-32768").unwrap(), i16::MIN);
    assert_eq!(lib.from_slice::<u16>(b"65535").unwrap(), u16::MAX);
    assert_eq!(lib.from_slice::<i32>(b"-2147483648").unwrap(), i32::MIN);
    assert_eq!(lib.from_slice::<u32>(b"4294967295").unwrap(), u32::MAX);

    // 128-bit integers
    assert_eq!(
        lib.from_slice::<u128>(b"340282366920938463463374607431768211455")
            .unwrap(),
        u128::MAX
    );
    assert_eq!(
        lib.from_slice::<i128>(b"-170141183460469231731687303715884105728")
            .unwrap(),
        i128::MIN
    );

    // Integer overflow errors for typed i64 / u64, float fallback for deserialize_any
    assert!(lib.from_slice::<i64>(b"9223372036854775808").is_err());
    assert!(lib.from_slice::<i64>(b"-9223372036854775809").is_err());
    assert!(lib.from_slice::<u64>(b"18446744073709551616").is_err());
    assert!(lib.from_slice::<u64>(b"-1").is_err());
    assert!(lib.from_slice::<i64>(b"1.0").is_err());
    assert!(lib.from_slice::<u64>(b"1e2").is_err());

    let huge_pos: serde_json::Value = lib.from_slice(b"18446744073709551616").unwrap();
    let huge_pos_ref: serde_json::Value = serde_json::from_slice(b"18446744073709551616").unwrap();
    assert_eq!(huge_pos, huge_pos_ref);

    let huge_neg: serde_json::Value = lib.from_slice(b"-9223372036854775809").unwrap();
    let huge_neg_ref: serde_json::Value = serde_json::from_slice(b"-9223372036854775809").unwrap();
    assert_eq!(huge_neg, huge_neg_ref);

    // High-precision / boundary f64 bit-for-bit parity with serde_json
    for raw in [
        b"3.141592653589793".as_slice(),
        b"-2.5e-3",
        b"1.7976931348623157e308",
        b"5e-324",
        b"2.2250738585072014e-308",
        b"0.1",
        b"1e23",
        b"-123456.78901234567",
    ] {
        let got: f64 = lib.from_slice(raw).unwrap();
        let expected: f64 = serde_json::from_slice(raw).unwrap();
        assert_eq!(
            got.to_bits(),
            expected.to_bits(),
            "f64 bit mismatch for {:?}",
            std::str::from_utf8(raw)
        );
    }

    // Overflowing float (> f64::MAX) returns error
    assert!(lib.from_slice::<f64>(b"1e400").is_err());
    assert!(lib.from_slice::<serde_json::Value>(b"1e400").is_err());
}

#[derive(Debug, Deserialize, PartialEq)]
struct NestedContainer<'a> {
    matrix: Vec<Vec<i32>>,
    #[serde(borrow)]
    lookup: BTreeMap<String, Option<Vec<&'a str>>>,
    #[serde(borrow)]
    opt_present: Option<BTreeMap<&'a str, u64>>,
    opt_absent: Option<Vec<i32>>,
}

#[test]
fn nested_vec_btreemap_and_option() {
    let lib = open_lib();
    let input = br#"{
        "matrix": [[1, 2], [], [3, 4, 5]],
        "lookup": {
            "a": ["x", "y"],
            "b": null,
            "c": []
        },
        "opt_present": {"k1": 10, "k2": 18446744073709551615},
        "opt_absent": null
    }"#;

    let got: NestedContainer<'_> = lib.from_slice(input).unwrap();
    assert_eq!(got.matrix, vec![vec![1, 2], vec![], vec![3, 4, 5]]);
    assert_eq!(got.lookup["a"], Some(vec!["x", "y"]));
    assert_eq!(got.lookup["b"], None);
    assert_eq!(got.lookup["c"], Some(vec![]));
    assert_eq!(got.opt_absent, None);

    let present = got.opt_present.as_ref().unwrap();
    assert_eq!(present["k1"], 10);
    assert_eq!(present["k2"], u64::MAX);
    assert_borrowed_from(got.lookup["a"].as_ref().unwrap()[0], input);
}

#[derive(Debug, Deserialize, PartialEq)]
enum ExternalEnum<'a> {
    Unit,
    Newtype(u64),
    BorrowedNewtype(&'a str),
    Tuple(i32, String, bool),
    Struct {
        x: f64,
        #[serde(borrow)]
        y: Option<&'a str>,
    },
}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(tag = "kind")]
enum InternalEnum {
    Ping,
    Metric { name: String, value: i64 },
}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(untagged)]
enum UntaggedEnum {
    Int(i64),
    Text(String),
    List(Vec<u32>),
}

#[test]
fn enum_variants_external_internal_and_untagged() {
    let lib = open_lib();

    assert_eq!(
        lib.from_slice::<ExternalEnum<'_>>(br#""Unit""#).unwrap(),
        ExternalEnum::Unit
    );
    assert_eq!(
        lib.from_slice::<ExternalEnum<'_>>(br#"{"Unit":null}"#).unwrap(),
        ExternalEnum::Unit
    );
    assert_eq!(
        lib.from_slice::<ExternalEnum<'_>>(br#"{"Newtype":99}"#).unwrap(),
        ExternalEnum::Newtype(99)
    );

    let borrowed_input = br#"{"BorrowedNewtype":"zero-copy"}"#;
    let bn: ExternalEnum<'_> = lib.from_slice(borrowed_input).unwrap();
    assert_eq!(bn, ExternalEnum::BorrowedNewtype("zero-copy"));
    if let ExternalEnum::BorrowedNewtype(s) = bn {
        assert_borrowed_from(s, borrowed_input);
    }

    assert_eq!(
        lib.from_slice::<ExternalEnum<'_>>(br#"{"Tuple":[-7,"ok\n!",true]}"#)
            .unwrap(),
        ExternalEnum::Tuple(-7, "ok\n!".to_owned(), true)
    );
    let struct_input = br#"{"Struct":{"x":1.25,"y":"hi"}}"#;
    let sv: ExternalEnum<'_> = lib.from_slice(struct_input).unwrap();
    assert_eq!(sv, ExternalEnum::Struct { x: 1.25, y: Some("hi") });
    if let ExternalEnum::Struct { y: Some(s), .. } = sv {
        assert_borrowed_from(s, struct_input);
    }

    // Escaped variant name
    assert_eq!(
        lib.from_slice::<ExternalEnum<'_>>(br#""\u0055nit""#).unwrap(),
        ExternalEnum::Unit
    );

    // Invalid externally-tagged enum shapes
    assert!(lib.from_slice::<ExternalEnum<'_>>(b"{}").is_err());
    assert!(lib.from_slice::<ExternalEnum<'_>>(br#"{"Newtype":1,"Unit":null}"#).is_err());
    assert!(lib.from_slice::<ExternalEnum<'_>>(br#""Newtype""#).is_err());
    assert!(lib.from_slice::<ExternalEnum<'_>>(br#""Tuple""#).is_err());
    assert!(lib.from_slice::<ExternalEnum<'_>>(br#""Struct""#).is_err());

    // Internally-tagged & untagged enums
    assert_eq!(
        lib.from_slice::<InternalEnum>(br#"{"kind":"Ping"}"#).unwrap(),
        InternalEnum::Ping
    );
    assert_eq!(
        lib.from_slice::<InternalEnum>(br#"{"kind":"Metric","name":"qps","value":1200}"#)
            .unwrap(),
        InternalEnum::Metric {
            name: "qps".to_owned(),
            value: 1200,
        }
    );
    assert_eq!(
        lib.from_slice::<UntaggedEnum>(b"-42").unwrap(),
        UntaggedEnum::Int(-42)
    );
    assert_eq!(
        lib.from_slice::<UntaggedEnum>(br#""abc""#).unwrap(),
        UntaggedEnum::Text("abc".to_owned())
    );
    assert_eq!(
        lib.from_slice::<UntaggedEnum>(b"[1,2,3]").unwrap(),
        UntaggedEnum::List(vec![1, 2, 3])
    );
}

#[derive(Debug, Deserialize, PartialEq)]
struct UnitMarker;

#[derive(Debug, Deserialize, PartialEq)]
struct NewtypeId(u64);

#[derive(Debug, Deserialize, PartialEq)]
struct PairTuple(i32, String);

#[derive(Debug, Deserialize, PartialEq)]
struct WithIgnored<'a> {
    keep: &'a str,
    skip_obj: IgnoredAny,
    skip_arr: IgnoredAny,
}

#[test]
fn ignored_any_newtype_unit_tuple_char_and_bytes() {
    let lib = open_lib();

    // IgnoredAny (including unknown fields in a struct)
    let input = br#"{
        "unknown_huge": {"nested": [1, 2, {"deep": "x\ny"}]},
        "keep": "hello",
        "skip_obj": {"a": [true, null, 123456789012345678901234567890]},
        "skip_arr": [[[[42]]]]
    }"#;
    let parsed: WithIgnored<'_> = lib.from_slice(input).unwrap();
    assert_eq!(parsed.keep, "hello");
    assert_borrowed_from(parsed.keep, input);
    let _: IgnoredAny = lib.from_slice(input).unwrap();

    // Unit, unit struct, newtype struct, tuple, tuple struct, positional struct
    assert_eq!(lib.from_slice::<()>(b"null").unwrap(), ());
    assert!(lib.from_slice::<()>(b"1").is_err());
    assert_eq!(lib.from_slice::<UnitMarker>(b"null").unwrap(), UnitMarker);
    assert_eq!(lib.from_slice::<NewtypeId>(b"777").unwrap(), NewtypeId(777));
    assert_eq!(
        lib.from_slice::<PairTuple>(br#"[-5,"pair"]"#).unwrap(),
        PairTuple(-5, "pair".to_owned())
    );
    assert_eq!(lib.from_slice::<(i32, bool)>(b"[1,true]").unwrap(), (1, true));
    // Trailing elements in tuple / fixed array must fail.
    assert!(lib.from_slice::<(i32, i32)>(b"[1,2,3]").is_err());
    assert!(lib.from_slice::<[i32; 2]>(b"[1,2,3]").is_err());

    // char: single scalar value (plain, multibyte, escaped, surrogate pair)
    assert_eq!(lib.from_slice::<char>(br#""z""#).unwrap(), 'z');
    assert_eq!(lib.from_slice::<char>(br#""\n""#).unwrap(), '\n');
    assert_eq!(lib.from_slice::<char>("\"é\"".as_bytes()).unwrap(), 'é');
    assert_eq!(lib.from_slice::<char>(br#""\uD83D\uDE00""#).unwrap(), '\u{1F600}');
    assert!(lib.from_slice::<char>(br#""""#).is_err());
    assert!(lib.from_slice::<char>(br#""ab""#).is_err());
    assert!(lib.from_slice::<char>(b"65").is_err());

    // Borrowed bytes from unescaped string & Vec<u8> from JSON array
    let bytes_input = br#""raw-bytes""#;
    let borrowed_bytes: &[u8] = lib.from_slice(bytes_input).unwrap();
    assert_eq!(borrowed_bytes, b"raw-bytes");
    let base = bytes_input.as_ptr() as usize;
    let ptr = borrowed_bytes.as_ptr() as usize;
    assert!(ptr >= base && ptr + borrowed_bytes.len() <= base + bytes_input.len());
    assert_eq!(lib.from_slice::<Vec<u8>>(b"[0,127,255]").unwrap(), vec![0, 127, 255]);
}

#[test]
fn strict_options_reject_duplicate_keys_and_preserve_error_details() {
    let lib = open_lib();
    let strict = ParseOptions {
        reject_duplicate_keys: true,
        ..ParseOptions::default()
    };

    for payload in [br#"{"a":1,"a":2}"#.as_slice(), br#"{"a":1,"\u0061":2}"#] {
        // Default options allow duplicate keys.
        assert!(lib.from_slice::<serde_json::Value>(payload).is_ok());

        // Strict options reject both literal and escaped duplicate keys with code + offset.
        let err: SerdeError = lib
            .from_slice_with_options::<serde_json::Value>(payload, strict)
            .unwrap_err();
        assert_eq!(err.code(), Some(ERR_DUPLICATE_KEY));
        assert!(err.offset().unwrap() > 0);
        assert!(err.ratjson_error().is_some());
        assert!(err.source().is_some());
        assert!(err.to_string().contains("duplicate key"));
    }

    // Syntax error preserves RatJsonError code & exact byte offset
    let syntax_err = lib.from_slice::<serde_json::Value>(b"[1, @]").unwrap_err();
    assert_eq!(syntax_err.code(), Some(ERR_UNEXPECTED_BYTE));
    assert_eq!(syntax_err.offset(), Some(4));
}

#[test]
fn corrupted_or_out_of_bounds_node_index_returns_error() {
    let lib = open_lib();
    let doc = lib.parse(br#"{"a":[1,2]}"#).unwrap();

    // Out-of-bounds indices
    assert!(doc.deserialize_node::<serde_json::Value>(doc.node_count()).is_err());
    assert!(doc.deserialize_node::<serde_json::Value>(usize::MAX).is_err());

    // Container end nodes (ARRAY_END / OBJECT_END)
    let root_end = doc.nodes()[0].extra;
    assert!(doc.deserialize_node::<serde_json::Value>(root_end).is_err());
    assert!(doc.deserialize_node::<IgnoredAny>(root_end).is_err());
}

#[test]
fn serde_json_value_parity_on_real_corpora() {
    // Note: dev-dependency enables `serde_json`'s `float_roundtrip` feature so
    // `serde_json` uses exact IEEE-754 RNE parsing (matching `ratjson::parse_f64`)
    // instead of its 1-ULP approximate default parser on 17-digit floats in `canada.json`.
    let lib = open_lib();
    let corpora_dir = Path::new("/workspace/bench_json/corpora");
    let files = ["twitter.json", "canada.json", "citm_catalog.json"];

    let mut checked = 0usize;
    for name in files {
        let path = corpora_dir.join(name);
        if !path.is_file() {
            continue;
        }
        let raw = std::fs::read(&path)
            .unwrap_or_else(|e| panic!("failed to read {}: {e}", path.display()));
        let got: serde_json::Value = lib
            .from_slice(&raw)
            .unwrap_or_else(|e| panic!("ratjson from_slice failed on {name}: {e}"));
        let expected: serde_json::Value = serde_json::from_slice(&raw)
            .unwrap_or_else(|e| panic!("serde_json from_slice failed on {name}: {e}"));
        assert_eq!(got, expected, "serde_json::Value parity mismatch on {name}");
        checked += 1;
    }

    if corpora_dir.is_dir() {
        assert_eq!(
            checked, 3,
            "expected all 3 corpora in {}",
            corpora_dir.display()
        );
    }
}
