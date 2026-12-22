use ratjson::{
    DIFF_ADDED, DIFF_CHANGED, DIFF_REMOVED, ERR_CONTROL_CHAR, ERR_DEPTH_LIMIT, ERR_DUPLICATE_KEY,
    ERR_INVALID_ESCAPE, ERR_INVALID_LITERAL, ERR_INVALID_NUMBER, ERR_INVALID_POINTER,
    ERR_INVALID_SURROGATE, ERR_INVALID_UTF8, ERR_NODE_LIMIT, ERR_NOT_FOUND, ERR_TRAILING_DATA,
    ERR_UNEXPECTED_EOF, Library, OPT_REJECT_DUPLICATE_KEYS, ParseOptions, RatJsonNode,
    TAG_ARRAY_START, TAG_NUMBER, TAG_OBJECT_START, TAG_STRING, TAG_TRUE, VERSION,
};

fn open_lib() -> Library {
    Library::open_default().expect("failed to load libratjson.so")
}

#[test]
fn version_and_struct_layout() {
    let lib = open_lib();
    assert_eq!(lib.version(), VERSION);
    assert_eq!(lib.version(), 0x000300);
    assert_eq!(ERR_DUPLICATE_KEY, 15);
    assert_eq!(OPT_REJECT_DUPLICATE_KEYS, 1);
    assert_eq!(DIFF_ADDED, 1);
    assert_eq!(DIFF_REMOVED, 2);
    assert_eq!(DIFF_CHANGED, 3);
    #[cfg(target_pointer_width = "64")]
    assert_eq!(std::mem::size_of::<RatJsonNode>(), 32);
}

#[test]
fn validate_valid_and_error_codes() {
    let lib = open_lib();
    assert!(lib.validate(b"null").is_ok());
    assert!(lib.validate(br#"{"a":[1,2,true,false,null,"ok"]}"#).is_ok());

    assert_eq!(lib.validate(b"").unwrap_err().code, ERR_UNEXPECTED_EOF);
    assert_eq!(lib.validate(b"01").unwrap_err().code, ERR_INVALID_NUMBER);
    assert_eq!(lib.validate(b"123 456").unwrap_err().code, ERR_TRAILING_DATA);
    assert_eq!(lib.validate(b"123 456").unwrap_err().offset, 4);
    assert_eq!(lib.validate(b"truX").unwrap_err().code, ERR_INVALID_LITERAL);
    assert_eq!(lib.validate(br#""\x20""#).unwrap_err().code, ERR_INVALID_ESCAPE);
    assert_eq!(lib.validate(b"\"a\x01b\"").unwrap_err().code, ERR_CONTROL_CHAR);
    assert_eq!(lib.validate(b"\"\xff\"").unwrap_err().code, ERR_INVALID_UTF8);
}

#[test]
fn parse_nodes_children_and_entries() {
    let lib = open_lib();
    let input = br#"{"name":"ratjson","nums":[1,2.5,3],"flag":true}"#;
    let doc = lib.parse(input).expect("parse should succeed");
    assert!(doc.node_count() > 0);
    assert_eq!(doc.max_depth(), 2);
    assert_eq!(doc.nodes().len(), doc.node_count());

    let root = doc.root();
    assert_eq!(root.tag(), TAG_OBJECT_START);
    assert_eq!(root.count(), 3);

    let pairs: Vec<(String, u8)> = root
        .entries()
        .map(|(k, v)| (k.unescaped_string().unwrap(), v.tag()))
        .collect();
    assert_eq!(
        pairs,
        vec![
            ("name".to_owned(), TAG_STRING),
            ("nums".to_owned(), TAG_ARRAY_START),
            ("flag".to_owned(), TAG_TRUE),
        ]
    );

    let nums = doc.query_pointer("/nums").unwrap();
    let elem_raw: Vec<&str> = nums.children().map(|n| n.as_str().unwrap()).collect();
    assert_eq!(elem_raw, vec!["1", "2.5", "3"]);
    assert!(!nums.children().next().unwrap().is_float());
    assert!(nums.children().nth(1).unwrap().is_float());
}

#[test]
fn unescape_and_surrogate_pairs() {
    let lib = open_lib();
    assert_eq!(lib.unescape(b"").unwrap().as_bytes(), b"");
    assert_eq!(lib.unescape(b"plain").unwrap().as_bytes(), b"plain");
    assert_eq!(lib.unescape(br#"a\nb\tc"#).unwrap().as_bytes(), b"a\nb\tc");
    assert_eq!(
        lib.unescape(br#"\uD83D\uDE00"#).unwrap().as_str().unwrap(),
        "\u{1F600}"
    );
    assert_eq!(
        lib.unescape(br#"\uD800"#).err().unwrap().code,
        ERR_INVALID_SURROGATE
    );

    let doc = lib.parse(br#"{"emoji":"\uD83D\uDE00","plain":"hi"}"#).unwrap();
    let emoji = doc.query_pointer("/emoji").unwrap();
    assert!(emoji.has_escape());
    assert_eq!(emoji.unescaped_string().unwrap(), "\u{1F600}");
    let plain = doc.query_pointer("/plain").unwrap();
    assert!(!plain.has_escape());
    assert_eq!(plain.as_str().unwrap(), "hi");
    assert_eq!(plain.unescaped_string().unwrap(), "hi");
}

#[test]
fn query_pointer_escaping_and_errors() {
    let lib = open_lib();
    let input = br#"{"a/b":[{"c~d":42}],"":"root_empty"}"#;
    let doc = lib.parse(input).unwrap();

    assert_eq!(doc.query_pointer("").unwrap().index(), 0);
    let num = doc.query_pointer("/a~1b/0/c~0d").unwrap();
    assert_eq!(num.tag(), TAG_NUMBER);
    assert_eq!(num.raw_bytes(), b"42");
    assert_eq!(
        doc.query_pointer("/").unwrap().as_str().unwrap(),
        "root_empty"
    );

    assert_eq!(
        doc.query_pointer("/missing").err().unwrap().code,
        ERR_NOT_FOUND
    );
    assert_eq!(
        doc.query_pointer("relative").err().unwrap().code,
        ERR_INVALID_POINTER
    );
    assert_eq!(
        doc.query_pointer("/bad~2").err().unwrap().code,
        ERR_INVALID_POINTER
    );
}

#[test]
fn format_compact_and_pretty() {
    let lib = open_lib();
    let input = br#"{  "a" : [ 1 , 2 ], "b":  "hi" }"#;
    let doc = lib.parse(input).unwrap();

    let compact = doc.format(0, 0).unwrap();
    assert_eq!(compact.as_bytes(), br#"{"a":[1,2],"b":"hi"}"#);

    let pretty = doc.format(0, 2).unwrap();
    assert!(pretty.as_str().unwrap().contains("\n  \"a\": ["));

    let sub = doc.query_pointer("/a").unwrap().format(0).unwrap();
    assert_eq!(sub.as_bytes(), b"[1,2]");
}

#[test]
fn deep_nesting_500_arrays() {
    let lib = open_lib();
    let depth = 500;
    let mut input = Vec::with_capacity(depth * 2 + 2);
    input.extend(std::iter::repeat_n(b'[', depth));
    input.extend_from_slice(b"42");
    input.extend(std::iter::repeat_n(b']', depth));

    assert!(lib.validate(&input).is_ok());
    let doc = lib.parse(&input).unwrap();
    assert_eq!(doc.max_depth(), depth);
    assert_eq!(doc.node_count(), depth * 2 + 1);
}

#[test]
fn lifetime_and_clone_drop_safety() {
    let lib = open_lib();
    let lib_clone = lib.clone();
    let input = br#"{"x":[10,20]}"#.to_vec();
    let doc = lib_clone.parse(&input).unwrap();
    drop(lib_clone);
    drop(lib);

    let x = doc.query_pointer("/x/1").unwrap();
    assert_eq!(x.as_str().unwrap(), "20");
    let formatted = doc.format(0, 0).unwrap();
    drop(doc);
    assert_eq!(formatted.as_bytes(), br#"{"x":[10,20]}"#);
}

#[test]
fn validate_and_parse_with_options() {
    let lib = open_lib();
    let dup_direct = br#"{"a":1,"a":2}"#;
    let dup_escaped = br#"{"a":1,"\u0061":2}"#;
    let nested_same = br#"{"a":{"a":1},"b":{"a":2}}"#;

    let lax = ParseOptions::default();
    let strict = ParseOptions {
        reject_duplicate_keys: true,
        ..ParseOptions::default()
    };

    assert!(lib.validate_with_options(dup_direct, lax).is_ok());
    assert!(lib.validate_with_options(dup_escaped, lax).is_ok());
    assert!(lib.validate_with_options(nested_same, strict).is_ok());
    assert!(lib.parse_with_options(nested_same, strict).is_ok());

    for payload in [dup_direct.as_slice(), dup_escaped.as_slice()] {
        let err = lib.validate_with_options(payload, strict).unwrap_err();
        assert_eq!(err.code, ERR_DUPLICATE_KEY);
        assert!(err.offset > 0);
        let parse_err = lib.parse_with_options(payload, strict).err().unwrap();
        assert_eq!(parse_err.code, ERR_DUPLICATE_KEY);
        assert!(parse_err.offset > 0);
    }

    let deep = b"[[[1]]]";
    assert_eq!(
        lib.validate_with_options(
            deep,
            ParseOptions {
                max_depth: 2,
                ..ParseOptions::default()
            }
        )
        .unwrap_err()
        .code,
        ERR_DEPTH_LIMIT
    );
    assert!(
        lib.parse_with_options(
            deep,
            ParseOptions {
                max_depth: 3,
                ..ParseOptions::default()
            }
        )
        .is_ok()
    );

    let arr = b"[1,2,3]";
    assert_eq!(
        lib.parse_with_options(
            arr,
            ParseOptions {
                max_nodes: 3,
                ..ParseOptions::default()
            }
        )
        .err()
        .unwrap()
        .code,
        ERR_NODE_LIMIT
    );
    assert!(lib.parse_with_options(arr, lax).is_ok());
}

#[test]
fn query_many_hits_misses_and_empty() {
    let lib = open_lib();
    let input = br#"{"a/b":[10,{"c~d":"hi"}],"k":true}"#;
    let doc = lib.parse(input).unwrap();

    assert!(doc.query_many(&[]).unwrap().is_empty());

    let res = doc
        .query_many(&["", "/a~1b/0", "/a~1b/1/c~0d", "/missing", "relative"])
        .unwrap();
    assert_eq!(res.len(), 5);
    assert_eq!(res[0].as_ref().unwrap().index(), 0);
    assert_eq!(res[1].as_ref().unwrap().raw_bytes(), b"10");
    assert_eq!(res[2].as_ref().unwrap().unescaped_string().unwrap(), "hi");
    assert_eq!(res[3].as_ref().err().unwrap().code, ERR_NOT_FOUND);
    assert_eq!(res[4].as_ref().err().unwrap().code, ERR_INVALID_POINTER);
}

#[test]
fn diff_equal_changes_and_errors() {
    let lib = open_lib();
    let (eq, buf) = lib
        .diff(
            br#"{"b":1,"a":"\u0061","z":-0}"#,
            br#"{ "a" : "a", "b": 1.0, "z": 0 }"#,
        )
        .unwrap();
    assert!(eq);
    assert_eq!(buf.as_bytes(), b"[]");

    let (eq2, diff_buf) = lib
        .diff(
            br#"{"keep":1,"rm":2,"chg":"old","arr":[1,2]}"#,
            br#"{"keep":1,"add":4,"chg":"new","arr":[1,9,3]}"#,
        )
        .unwrap();
    assert!(!eq2);
    let diff_str = diff_buf.as_str().unwrap();
    assert!(diff_str.contains(r#"{"op":"add","path":"/add"}"#));
    assert!(diff_str.contains(r#"{"op":"remove","path":"/rm"}"#));
    assert!(diff_str.contains(r#"{"op":"replace","path":"/chg"}"#));
    assert!(diff_str.contains(r#"{"op":"replace","path":"/arr/1"}"#));
    assert!(diff_str.contains(r#"{"op":"add","path":"/arr/2"}"#));

    assert!(lib.diff(b"{bad", b"{}").is_err());
    assert!(lib.diff(b"{}", b"[").is_err());
}

#[test]
fn parse_i64_and_parse_f64() {
    let lib = open_lib();
    assert_eq!(lib.parse_i64(b"0").unwrap(), 0);
    assert_eq!(lib.parse_i64(b"-0").unwrap(), 0);
    assert_eq!(lib.parse_i64(b"-42").unwrap(), -42);
    assert_eq!(lib.parse_i64(b"9223372036854775807").unwrap(), i64::MAX);
    assert_eq!(lib.parse_i64(b"-9223372036854775808").unwrap(), i64::MIN);
    for bad in [
        b"9223372036854775808".as_slice(),
        b"-9223372036854775809",
        b"1.5",
        b"abc",
        b"",
    ] {
        assert!(lib.parse_i64(bad).is_err(), "expected error for {bad:?}");
    }

    assert_eq!(lib.parse_f64(b"0").unwrap(), 0.0);
    assert_eq!(lib.parse_f64(b"42").unwrap(), 42.0);
    assert!((lib.parse_f64(b"3.14159").unwrap() - 3.14159).abs() < 1e-12);
    assert!((lib.parse_f64(b"-2.5e-3").unwrap() - (-0.0025)).abs() < 1e-12);
    for bad in [b"abc".as_slice(), b"", b"1e400"] {
        assert!(lib.parse_f64(bad).is_err(), "expected error for {bad:?}");
    }
}
