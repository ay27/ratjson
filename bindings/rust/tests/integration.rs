use ratjson::{
    ERR_CONTROL_CHAR, ERR_INVALID_ESCAPE, ERR_INVALID_LITERAL, ERR_INVALID_NUMBER,
    ERR_INVALID_POINTER, ERR_INVALID_SURROGATE, ERR_INVALID_UTF8, ERR_NOT_FOUND, ERR_TRAILING_DATA,
    ERR_UNEXPECTED_EOF, Library, RatJsonNode, TAG_ARRAY_START, TAG_NUMBER, TAG_OBJECT_START,
    TAG_STRING, TAG_TRUE, VERSION,
};

fn open_lib() -> Library {
    Library::open_default().expect("failed to load libratjson.so")
}

#[test]
fn version_and_struct_layout() {
    let lib = open_lib();
    assert_eq!(lib.version(), VERSION);
    assert_eq!(lib.version(), 0x000100);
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
