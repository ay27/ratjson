#![forbid(unsafe_code)]

//! Zero-copy Serde `Deserializer` over a parsed `ratjson::Document` tape.
//!
//! Unescaped strings and object keys (`FLAG_HAS_ESCAPE == 0`) borrow directly
//! from the original input slice (`&'de str` via `visit_borrowed_str`). Escaped
//! strings are decoded on demand through `ratjson_unescape`.

use std::fmt;

use serde::de::{
    self, DeserializeSeed, EnumAccess, Error as _, MapAccess, SeqAccess, VariantAccess, Visitor,
};

use crate::{
    Document, ERR_INVALID_NUMBER, ERR_INVALID_UTF8, FLAG_HAS_ESCAPE, FLAG_IS_FLOAT, RatJsonError,
    RatJsonNode, TAG_ARRAY_END, TAG_ARRAY_START, TAG_FALSE, TAG_KEY, TAG_NULL, TAG_NUMBER,
    TAG_OBJECT_END, TAG_OBJECT_START, TAG_STRING, TAG_TRUE,
};

/// Error returned during Serde deserialization over a `ratjson` document.
///
/// Preserves the underlying [`RatJsonError`] (including `code` and byte `offset`)
/// whenever deserialization fails in `libratjson.so` parsing, unescaping, or
/// numeric conversion.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SerdeError {
    source: Option<RatJsonError>,
    offset: Option<usize>,
    message: String,
}

impl SerdeError {
    /// Create a custom deserialization error annotated with a byte offset in the JSON input.
    pub fn custom_at(offset: usize, message: impl Into<String>) -> Self {
        Self {
            source: None,
            offset: Some(offset),
            message: message.into(),
        }
    }

    /// Wrap a [`RatJsonError`], preserving its error code and byte offset.
    pub fn from_ratjson(err: RatJsonError) -> Self {
        let offset = Some(err.offset);
        let message = err.to_string();
        Self {
            source: Some(err),
            offset,
            message,
        }
    }

    /// Underlying `ratjson` error code, if this error originated in `libratjson.so`.
    pub fn code(&self) -> Option<u32> {
        self.source.as_ref().map(|e| e.code)
    }

    /// Byte offset in the JSON input associated with this error, if known.
    pub fn offset(&self) -> Option<usize> {
        self.offset
    }

    /// Human-readable error message.
    pub fn message(&self) -> &str {
        &self.message
    }

    /// Underlying [`RatJsonError`], if present.
    pub fn ratjson_error(&self) -> Option<&RatJsonError> {
        self.source.as_ref()
    }

    fn invalid_type_at(offset: usize, unexp: de::Unexpected<'_>, exp: &dyn de::Expected) -> Self {
        let mut err: Self = de::Error::invalid_type(unexp, exp);
        err.offset = Some(offset);
        err
    }

    fn invalid_value_at(offset: usize, unexp: de::Unexpected<'_>, exp: &dyn de::Expected) -> Self {
        let mut err: Self = de::Error::invalid_value(unexp, exp);
        err.offset = Some(offset);
        err
    }

    fn with_default_offset(mut self, offset: usize) -> Self {
        if self.offset.is_none() {
            self.offset = Some(offset);
        }
        self
    }
}

fn attach_offset<T>(res: Result<T, SerdeError>, offset: usize) -> Result<T, SerdeError> {
    res.map_err(|err| err.with_default_offset(offset))
}

impl From<RatJsonError> for SerdeError {
    fn from(err: RatJsonError) -> Self {
        Self::from_ratjson(err)
    }
}

impl fmt::Display for SerdeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.source.is_some() {
            f.write_str(&self.message)
        } else if let Some(offset) = self.offset {
            write!(f, "{} at byte offset {offset}", self.message)
        } else {
            f.write_str(&self.message)
        }
    }
}

impl std::error::Error for SerdeError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        self.source
            .as_ref()
            .map(|e| e as &(dyn std::error::Error + 'static))
    }
}

impl de::Error for SerdeError {
    fn custom<T: fmt::Display>(msg: T) -> Self {
        Self {
            source: None,
            offset: None,
            message: msg.to_string(),
        }
    }
}

pub(crate) fn deserialize_node<'de, T>(
    doc: &Document<'de>,
    node_idx: usize,
) -> Result<T, SerdeError>
where
    T: serde::Deserialize<'de>,
{
    // Validate `node_idx` up front so empty/corrupted tapes fail deterministically.
    let _ = node_at(doc, node_idx)?;
    T::deserialize(NodeDeserializer { doc, idx: node_idx })
}

struct NodeDeserializer<'doc, 'de> {
    doc: &'doc Document<'de>,
    idx: usize,
}

fn node_at<'doc, 'de>(
    doc: &'doc Document<'de>,
    idx: usize,
) -> Result<&'doc RatJsonNode, SerdeError> {
    let nodes = doc.nodes();
    nodes.get(idx).ok_or_else(|| {
        SerdeError::custom(format!(
            "tape node index {idx} out of bounds (tape length {})",
            nodes.len()
        ))
    })
}

fn raw_span_in<'de>(data: &'de [u8], node: &RatJsonNode) -> Result<&'de [u8], SerdeError> {
    if node.start <= node.end && node.end <= data.len() {
        Ok(&data[node.start..node.end])
    } else {
        Err(SerdeError::custom_at(
            node.start,
            format!(
                "corrupted tape byte span {}..{} for input length {}",
                node.start,
                node.end,
                data.len()
            ),
        ))
    }
}

fn raw_span<'de>(doc: &Document<'de>, node: &RatJsonNode) -> Result<&'de [u8], SerdeError> {
    raw_span_in(doc.data(), node)
}

fn validate_container(
    nodes: &[RatJsonNode],
    idx: usize,
    expected_end_tag: u8,
) -> Result<(usize, usize), SerdeError> {
    let node = nodes.get(idx).ok_or_else(|| {
        SerdeError::custom(format!(
            "tape node index {idx} out of bounds (tape length {})",
            nodes.len()
        ))
    })?;
    let end = node.extra;
    if end <= idx || end >= nodes.len() {
        return Err(SerdeError::custom_at(
            node.start,
            format!(
                "corrupted container end index {end} for start index {idx} (tape length {})",
                nodes.len()
            ),
        ));
    }
    if nodes[end].tag != expected_end_tag {
        return Err(SerdeError::custom_at(
            node.start,
            format!(
                "corrupted container end tag {} at index {end}, expected {expected_end_tag}",
                nodes[end].tag
            ),
        ));
    }
    let start = idx
        .checked_add(1)
        .ok_or_else(|| SerdeError::custom_at(node.start, "tape index overflow"))?;
    Ok((start, end))
}

fn next_sibling(nodes: &[RatJsonNode], idx: usize, container_end: usize) -> Result<usize, SerdeError> {
    if idx >= container_end || idx >= nodes.len() {
        return Err(SerdeError::custom(format!(
            "tape child index {idx} out of container bounds {container_end} (tape length {})",
            nodes.len()
        )));
    }
    let node = &nodes[idx];
    let next = match node.tag {
        TAG_ARRAY_START => {
            let (_, end) = validate_container(nodes, idx, TAG_ARRAY_END)?;
            if end >= container_end {
                return Err(SerdeError::custom_at(
                    node.start,
                    format!("nested array end index {end} escapes parent end {container_end}"),
                ));
            }
            end.checked_add(1)
        }
        TAG_OBJECT_START => {
            let (_, end) = validate_container(nodes, idx, TAG_OBJECT_END)?;
            if end >= container_end {
                return Err(SerdeError::custom_at(
                    node.start,
                    format!("nested object end index {end} escapes parent end {container_end}"),
                ));
            }
            end.checked_add(1)
        }
        TAG_ARRAY_END | TAG_OBJECT_END => {
            return Err(SerdeError::custom_at(
                node.start,
                format!("unexpected container end tag {} inside container", node.tag),
            ));
        }
        _ => idx.checked_add(1),
    };
    let next = next.ok_or_else(|| SerdeError::custom_at(node.start, "tape index overflow"))?;
    if next <= idx || next > container_end {
        return Err(SerdeError::custom_at(
            node.start,
            format!("invalid sibling transition {idx} -> {next} (container end {container_end})"),
        ));
    }
    Ok(next)
}

/// Strict RFC 8259 unsigned integer parser (`0` or `[1-9][0-9]*`).
fn parse_u64_strict(raw: &[u8], offset: usize) -> Result<u64, RatJsonError> {
    if raw.is_empty() {
        return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset));
    }
    if raw[0] == b'0' {
        return if raw.len() == 1 {
            Ok(0)
        } else {
            Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset + 1))
        };
    }
    if !raw[0].is_ascii_digit() {
        return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset));
    }
    let mut acc: u64 = u64::from(raw[0] - b'0');
    for (i, &b) in raw.iter().enumerate().skip(1) {
        if !b.is_ascii_digit() {
            return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset + i));
        }
        let digit = u64::from(b - b'0');
        acc = acc
            .checked_mul(10)
            .and_then(|v| v.checked_add(digit))
            .ok_or_else(|| RatJsonError::from_code(ERR_INVALID_NUMBER, offset + i))?;
    }
    Ok(acc)
}

/// Strict RFC 8259 unsigned 128-bit integer parser (`0` or `[1-9][0-9]*`).
fn parse_u128_strict(raw: &[u8], offset: usize) -> Result<u128, RatJsonError> {
    if raw.is_empty() {
        return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset));
    }
    if raw[0] == b'0' {
        return if raw.len() == 1 {
            Ok(0)
        } else {
            Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset + 1))
        };
    }
    if !raw[0].is_ascii_digit() {
        return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset));
    }
    let mut acc: u128 = u128::from(raw[0] - b'0');
    for (i, &b) in raw.iter().enumerate().skip(1) {
        if !b.is_ascii_digit() {
            return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset + i));
        }
        let digit = u128::from(b - b'0');
        acc = acc
            .checked_mul(10)
            .and_then(|v| v.checked_add(digit))
            .ok_or_else(|| RatJsonError::from_code(ERR_INVALID_NUMBER, offset + i))?;
    }
    Ok(acc)
}

/// Strict RFC 8259 signed 128-bit integer parser (`-?(0|[1-9][0-9]*)`, `-0` -> `0`).
fn parse_i128_strict(raw: &[u8], offset: usize) -> Result<i128, RatJsonError> {
    if raw.is_empty() {
        return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset));
    }
    if raw[0] == b'-' {
        let mag = parse_u128_strict(&raw[1..], offset + 1)?;
        if mag == 0 {
            return Ok(0);
        }
        let min_abs = i128::MIN.unsigned_abs();
        if mag > min_abs {
            return Err(RatJsonError::from_code(ERR_INVALID_NUMBER, offset));
        }
        if mag == min_abs {
            return Ok(i128::MIN);
        }
        return Ok(-(mag as i128));
    }
    let mag = parse_u128_strict(raw, offset)?;
    i128::try_from(mag).map_err(|_| RatJsonError::from_code(ERR_INVALID_NUMBER, offset))
}

fn parse_i64_node(doc: &Document<'_>, node: &RatJsonNode) -> Result<i64, SerdeError> {
    let raw = raw_span(doc, node)?;
    if raw == b"-0" {
        return Ok(0);
    }
    doc.parse_i64_raw(raw)
        .map_err(|e| SerdeError::from_ratjson(RatJsonError::from_code(e.code, node.start)))
}

fn parse_u64_node(doc: &Document<'_>, node: &RatJsonNode) -> Result<u64, SerdeError> {
    let raw = raw_span(doc, node)?;
    if raw == b"-0" {
        return Ok(0);
    }
    if raw.starts_with(b"-") {
        return Err(SerdeError::custom_at(
            node.start,
            "invalid value: negative integer, expected unsigned integer",
        ));
    }
    if let Ok(v) = doc.parse_i64_raw(raw)
        && let Ok(u) = u64::try_from(v)
    {
        return Ok(u);
    }
    parse_u64_strict(raw, node.start).map_err(SerdeError::from)
}

fn parse_f64_node(doc: &Document<'_>, node: &RatJsonNode) -> Result<f64, SerdeError> {
    let raw = raw_span(doc, node)?;
    doc.parse_f64_raw(raw)
        .map_err(|e| SerdeError::from_ratjson(RatJsonError::from_code(e.code, node.start)))
}

fn decode_string_like<'de, V>(
    doc: &Document<'de>,
    node: &RatJsonNode,
    visitor: V,
) -> Result<V::Value, SerdeError>
where
    V: Visitor<'de>,
{
    let raw = raw_span(doc, node)?;
    if (node.flags & FLAG_HAS_ESCAPE) == 0 {
        let s = std::str::from_utf8(raw)
            .map_err(|_| SerdeError::from_ratjson(RatJsonError::from_code(ERR_INVALID_UTF8, node.start)))?;
        attach_offset(visitor.visit_borrowed_str(s), node.start)
    } else {
        let buf = doc
            .unescape_raw(raw)
            .map_err(|e| SerdeError::from_ratjson(RatJsonError::from_code(e.code, node.start)))?;
        let s = std::str::from_utf8(&buf)
            .map_err(|_| SerdeError::from_ratjson(RatJsonError::from_code(ERR_INVALID_UTF8, node.start)))?;
        attach_offset(visitor.visit_string(s.to_owned()), node.start)
    }
}

fn unexpected_for_node<'a>(doc: &'a Document<'_>, node: &RatJsonNode) -> de::Unexpected<'a> {
    match node.tag {
        TAG_NULL => de::Unexpected::Unit,
        TAG_FALSE => de::Unexpected::Bool(false),
        TAG_TRUE => de::Unexpected::Bool(true),
        TAG_NUMBER => {
            if let Ok(raw) = raw_span(doc, node) {
                if (node.flags & FLAG_IS_FLOAT) != 0 {
                    if let Ok(v) = doc.parse_f64_raw(raw) {
                        return de::Unexpected::Float(v);
                    }
                } else if raw == b"-0" {
                    return de::Unexpected::Signed(0);
                } else if raw.starts_with(b"-") {
                    if let Ok(v) = doc.parse_i64_raw(raw) {
                        return de::Unexpected::Signed(v);
                    }
                    if let Ok(v) = doc.parse_f64_raw(raw) {
                        return de::Unexpected::Float(v);
                    }
                } else {
                    if let Ok(v) = parse_u64_strict(raw, node.start) {
                        return de::Unexpected::Unsigned(v);
                    }
                    if let Ok(v) = doc.parse_f64_raw(raw) {
                        return de::Unexpected::Float(v);
                    }
                }
            }
            de::Unexpected::Other("number")
        }
        TAG_STRING | TAG_KEY => {
            if (node.flags & FLAG_HAS_ESCAPE) == 0
                && let Ok(raw) = raw_span(doc, node)
                && let Ok(s) = std::str::from_utf8(raw)
            {
                return de::Unexpected::Str(s);
            }
            de::Unexpected::Other("string")
        }
        TAG_ARRAY_START => de::Unexpected::Seq,
        TAG_OBJECT_START => de::Unexpected::Map,
        _ => de::Unexpected::Other("tape node"),
    }
}

impl<'doc, 'de> NodeDeserializer<'doc, 'de> {
    fn node(&self) -> Result<&'doc RatJsonNode, SerdeError> {
        node_at(self.doc, self.idx)
    }

    fn require_integer_node(&self, exp: &dyn de::Expected) -> Result<&'doc RatJsonNode, SerdeError> {
        let node = self.node()?;
        if node.tag != TAG_NUMBER {
            return Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                exp,
            ));
        }
        if (node.flags & FLAG_IS_FLOAT) != 0 {
            return Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                exp,
            ));
        }
        Ok(node)
    }

    fn deserialize_number_any<V>(self, node: &RatJsonNode, visitor: V) -> Result<V::Value, SerdeError>
    where
        V: Visitor<'de>,
    {
        if (node.flags & FLAG_IS_FLOAT) != 0 {
            let v = parse_f64_node(self.doc, node)?;
            return attach_offset(visitor.visit_f64(v), node.start);
        }

        let raw = raw_span(self.doc, node)?;
        if raw == b"-0" {
            return attach_offset(visitor.visit_i64(0), node.start);
        }
        if raw.starts_with(b"-") {
            if let Ok(v) = self.doc.parse_i64_raw(raw) {
                return attach_offset(visitor.visit_i64(v), node.start);
            }
            let f = parse_f64_node(self.doc, node)?;
            return attach_offset(visitor.visit_f64(f), node.start);
        }
        if let Ok(v) = self.doc.parse_i64_raw(raw)
            && let Ok(u) = u64::try_from(v)
        {
            return attach_offset(visitor.visit_u64(u), node.start);
        }
        if let Ok(u) = parse_u64_strict(raw, node.start) {
            return attach_offset(visitor.visit_u64(u), node.start);
        }
        let f = parse_f64_node(self.doc, node)?;
        attach_offset(visitor.visit_f64(f), node.start)
    }
}

impl<'doc, 'de> de::Deserializer<'de> for NodeDeserializer<'doc, 'de> {
    type Error = SerdeError;

    fn deserialize_any<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        match node.tag {
            TAG_NULL => visitor.visit_unit(),
            TAG_FALSE => visitor.visit_bool(false),
            TAG_TRUE => visitor.visit_bool(true),
            TAG_NUMBER => self.deserialize_number_any(node, visitor),
            TAG_STRING | TAG_KEY => decode_string_like(self.doc, node, visitor),
            TAG_ARRAY_START => self.deserialize_seq(visitor),
            TAG_OBJECT_START => self.deserialize_map(visitor),
            tag => Err(SerdeError::custom_at(
                node.start,
                format!("unexpected tape node tag {tag} at index {}", self.idx),
            )),
        }
    }

    fn deserialize_bool<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        match node.tag {
            TAG_TRUE => visitor.visit_bool(true),
            TAG_FALSE => visitor.visit_bool(false),
            _ => Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            )),
        }
    }

    fn deserialize_i8<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_i64_node(self.doc, node)?;
        let narrowed = i8::try_from(v).map_err(|_| {
            SerdeError::invalid_value_at(node.start, de::Unexpected::Signed(v), &visitor)
        })?;
        visitor.visit_i8(narrowed)
    }

    fn deserialize_i16<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_i64_node(self.doc, node)?;
        let narrowed = i16::try_from(v).map_err(|_| {
            SerdeError::invalid_value_at(node.start, de::Unexpected::Signed(v), &visitor)
        })?;
        visitor.visit_i16(narrowed)
    }

    fn deserialize_i32<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_i64_node(self.doc, node)?;
        let narrowed = i32::try_from(v).map_err(|_| {
            SerdeError::invalid_value_at(node.start, de::Unexpected::Signed(v), &visitor)
        })?;
        visitor.visit_i32(narrowed)
    }

    fn deserialize_i64<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_i64_node(self.doc, node)?;
        visitor.visit_i64(v)
    }

    fn deserialize_i128<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let raw = raw_span(self.doc, node)?;
        let v = parse_i128_strict(raw, node.start).map_err(SerdeError::from)?;
        visitor.visit_i128(v)
    }

    fn deserialize_u8<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_u64_node(self.doc, node)?;
        let narrowed = u8::try_from(v).map_err(|_| {
            SerdeError::invalid_value_at(node.start, de::Unexpected::Unsigned(v), &visitor)
        })?;
        visitor.visit_u8(narrowed)
    }

    fn deserialize_u16<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_u64_node(self.doc, node)?;
        let narrowed = u16::try_from(v).map_err(|_| {
            SerdeError::invalid_value_at(node.start, de::Unexpected::Unsigned(v), &visitor)
        })?;
        visitor.visit_u16(narrowed)
    }

    fn deserialize_u32<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_u64_node(self.doc, node)?;
        let narrowed = u32::try_from(v).map_err(|_| {
            SerdeError::invalid_value_at(node.start, de::Unexpected::Unsigned(v), &visitor)
        })?;
        visitor.visit_u32(narrowed)
    }

    fn deserialize_u64<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let v = parse_u64_node(self.doc, node)?;
        visitor.visit_u64(v)
    }

    fn deserialize_u128<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.require_integer_node(&visitor)?;
        let raw = raw_span(self.doc, node)?;
        let v = if raw == b"-0" {
            0
        } else if raw.starts_with(b"-") {
            return Err(SerdeError::custom_at(
                node.start,
                "invalid value: negative integer, expected unsigned integer",
            ));
        } else {
            parse_u128_strict(raw, node.start).map_err(SerdeError::from)?
        };
        visitor.visit_u128(v)
    }

    fn deserialize_f32<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        if node.tag != TAG_NUMBER {
            return Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            ));
        }
        let v = parse_f64_node(self.doc, node)?;
        visitor.visit_f32(v as f32)
    }

    fn deserialize_f64<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        if node.tag != TAG_NUMBER {
            return Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            ));
        }
        let v = parse_f64_node(self.doc, node)?;
        visitor.visit_f64(v)
    }

    fn deserialize_char<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        if node.tag != TAG_STRING && node.tag != TAG_KEY {
            return Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            ));
        }
        let raw = raw_span(self.doc, node)?;
        let decoded: std::borrow::Cow<'de, str> = if (node.flags & FLAG_HAS_ESCAPE) == 0 {
            let s = std::str::from_utf8(raw).map_err(|_| {
                SerdeError::from_ratjson(RatJsonError::from_code(ERR_INVALID_UTF8, node.start))
            })?;
            std::borrow::Cow::Borrowed(s)
        } else {
            let buf = self.doc.unescape_raw(raw).map_err(|e| {
                SerdeError::from_ratjson(RatJsonError::from_code(e.code, node.start))
            })?;
            let s = std::str::from_utf8(&buf).map_err(|_| {
                SerdeError::from_ratjson(RatJsonError::from_code(ERR_INVALID_UTF8, node.start))
            })?;
            std::borrow::Cow::Owned(s.to_owned())
        };

        let mut chars = decoded.chars();
        match (chars.next(), chars.next()) {
            (Some(c), None) => visitor.visit_char(c),
            _ => Err(SerdeError::invalid_value_at(
                node.start,
                de::Unexpected::Str(&decoded),
                &"a single Unicode scalar value",
            )),
        }
    }

    fn deserialize_str<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        match node.tag {
            TAG_STRING | TAG_KEY => decode_string_like(self.doc, node, visitor),
            _ => Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            )),
        }
    }

    fn deserialize_string<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        self.deserialize_str(visitor)
    }

    fn deserialize_bytes<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        match node.tag {
            TAG_STRING | TAG_KEY => {
                let raw = raw_span(self.doc, node)?;
                if (node.flags & FLAG_HAS_ESCAPE) == 0 {
                    let s = std::str::from_utf8(raw).map_err(|_| {
                        SerdeError::from_ratjson(RatJsonError::from_code(
                            ERR_INVALID_UTF8,
                            node.start,
                        ))
                    })?;
                    visitor.visit_borrowed_bytes(s.as_bytes())
                } else {
                    let buf = self.doc.unescape_raw(raw).map_err(|e| {
                        SerdeError::from_ratjson(RatJsonError::from_code(e.code, node.start))
                    })?;
                    visitor.visit_byte_buf(buf.as_bytes().to_vec())
                }
            }
            TAG_ARRAY_START => self.deserialize_seq(visitor),
            _ => Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            )),
        }
    }

    fn deserialize_byte_buf<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        self.deserialize_bytes(visitor)
    }

    fn deserialize_option<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        if node.tag == TAG_NULL {
            visitor.visit_none()
        } else {
            visitor.visit_some(self)
        }
    }

    fn deserialize_unit<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        if node.tag == TAG_NULL {
            visitor.visit_unit()
        } else {
            Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            ))
        }
    }

    fn deserialize_unit_struct<V>(
        self,
        _name: &'static str,
        visitor: V,
    ) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        self.deserialize_unit(visitor)
    }

    fn deserialize_newtype_struct<V>(
        self,
        _name: &'static str,
        visitor: V,
    ) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let _ = self.node()?;
        visitor.visit_newtype_struct(self)
    }

    fn deserialize_seq<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        if node.tag != TAG_ARRAY_START {
            return Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            ));
        }
        let nodes = self.doc.nodes();
        let (start, end) = validate_container(nodes, self.idx, TAG_ARRAY_END)?;
        let remaining = if node.count == u32::MAX {
            None
        } else {
            Some((node.count as usize).min(end.saturating_sub(start)))
        };
        let mut access = TapeSeqAccess {
            doc: self.doc,
            cur: start,
            end,
            remaining,
        };
        let ret = attach_offset(visitor.visit_seq(&mut access), node.start)?;
        if access.cur != access.end {
            let offset = nodes.get(access.cur).map_or(node.end, |n| n.start);
            return Err(SerdeError::custom_at(
                offset,
                "trailing elements in JSON array",
            ));
        }
        Ok(ret)
    }

    fn deserialize_tuple<V>(self, _len: usize, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        self.deserialize_seq(visitor)
    }

    fn deserialize_tuple_struct<V>(
        self,
        _name: &'static str,
        _len: usize,
        visitor: V,
    ) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        self.deserialize_seq(visitor)
    }

    fn deserialize_map<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        if node.tag != TAG_OBJECT_START {
            return Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            ));
        }
        let nodes = self.doc.nodes();
        let (start, end) = validate_container(nodes, self.idx, TAG_OBJECT_END)?;
        let remaining = if node.count == u32::MAX {
            None
        } else {
            Some((node.count as usize).min(end.saturating_sub(start) / 2))
        };
        let mut access = TapeMapAccess {
            doc: self.doc,
            cur: start,
            end,
            pending_val: None,
            remaining,
        };
        let ret = attach_offset(visitor.visit_map(&mut access), node.start)?;
        if access.pending_val.is_some() {
            return Err(SerdeError::custom_at(
                node.start,
                "map visitor read key without deserializing its value",
            ));
        }
        if access.cur != access.end {
            let offset = nodes.get(access.cur).map_or(node.end, |n| n.start);
            return Err(SerdeError::custom_at(
                offset,
                "trailing entries in JSON object",
            ));
        }
        Ok(ret)
    }

    fn deserialize_struct<V>(
        self,
        _name: &'static str,
        _fields: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        match node.tag {
            TAG_OBJECT_START => self.deserialize_map(visitor),
            TAG_ARRAY_START => self.deserialize_seq(visitor),
            _ => Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            )),
        }
    }

    fn deserialize_enum<V>(
        self,
        _name: &'static str,
        _variants: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        match node.tag {
            TAG_STRING | TAG_KEY => visitor.visit_enum(UnitEnumAccess {
                doc: self.doc,
                idx: self.idx,
                offset: node.start,
            }),
            TAG_OBJECT_START => {
                let nodes = self.doc.nodes();
                let (start, end) = validate_container(nodes, self.idx, TAG_OBJECT_END)?;
                if start >= end {
                    return Err(SerdeError::custom_at(
                        node.start,
                        "expected externally tagged enum object with 1 entry, found empty object",
                    ));
                }
                let key_node = &nodes[start];
                if key_node.tag != TAG_KEY {
                    return Err(SerdeError::custom_at(
                        key_node.start,
                        format!("expected object key in enum representation, found tag {}", key_node.tag),
                    ));
                }
                let val_idx = start
                    .checked_add(1)
                    .ok_or_else(|| SerdeError::custom_at(key_node.start, "tape index overflow"))?;
                if val_idx >= end {
                    return Err(SerdeError::custom_at(
                        key_node.start,
                        "corrupted enum object: key missing value node",
                    ));
                }
                let after_val = next_sibling(nodes, val_idx, end)?;
                if after_val != end {
                    let extra_off = nodes.get(after_val).map_or(node.end, |n| n.start);
                    return Err(SerdeError::custom_at(
                        extra_off,
                        "expected externally tagged enum object with 1 entry, found trailing keys",
                    ));
                }
                visitor.visit_enum(MapEnumAccess {
                    doc: self.doc,
                    key_idx: start,
                    val_idx,
                })
            }
            _ => Err(SerdeError::invalid_type_at(
                node.start,
                unexpected_for_node(self.doc, node),
                &visitor,
            )),
        }
    }

    fn deserialize_identifier<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        self.deserialize_str(visitor)
    }

    fn deserialize_ignored_any<V>(self, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        let node = self.node()?;
        match node.tag {
            TAG_ARRAY_START => {
                let _ = validate_container(self.doc.nodes(), self.idx, TAG_ARRAY_END)?;
            }
            TAG_OBJECT_START => {
                let _ = validate_container(self.doc.nodes(), self.idx, TAG_OBJECT_END)?;
            }
            TAG_ARRAY_END | TAG_OBJECT_END => {
                return Err(SerdeError::custom_at(
                    node.start,
                    format!("unexpected container end tag {} at index {}", node.tag, self.idx),
                ));
            }
            _ => {}
        }
        visitor.visit_unit()
    }
}

struct TapeSeqAccess<'doc, 'de> {
    doc: &'doc Document<'de>,
    cur: usize,
    end: usize,
    remaining: Option<usize>,
}

impl<'doc, 'de> SeqAccess<'de> for TapeSeqAccess<'doc, 'de> {
    type Error = SerdeError;

    fn next_element_seed<T>(&mut self, seed: T) -> Result<Option<T::Value>, Self::Error>
    where
        T: DeserializeSeed<'de>,
    {
        if self.cur >= self.end {
            return Ok(None);
        }
        let elem_idx = self.cur;
        let next = next_sibling(self.doc.nodes(), elem_idx, self.end)?;
        self.cur = next;
        if let Some(rem) = self.remaining.as_mut() {
            *rem = rem.saturating_sub(1);
        }
        seed.deserialize(NodeDeserializer {
            doc: self.doc,
            idx: elem_idx,
        })
        .map(Some)
    }

    fn size_hint(&self) -> Option<usize> {
        self.remaining
    }
}

struct TapeMapAccess<'doc, 'de> {
    doc: &'doc Document<'de>,
    cur: usize,
    end: usize,
    pending_val: Option<usize>,
    remaining: Option<usize>,
}

impl<'doc, 'de> MapAccess<'de> for TapeMapAccess<'doc, 'de> {
    type Error = SerdeError;

    fn next_key_seed<K>(&mut self, seed: K) -> Result<Option<K::Value>, Self::Error>
    where
        K: DeserializeSeed<'de>,
    {
        if self.pending_val.is_some() {
            return Err(SerdeError::custom(
                "next_key_seed called before previous value was deserialized",
            ));
        }
        if self.cur >= self.end {
            return Ok(None);
        }
        let nodes = self.doc.nodes();
        let key_idx = self.cur;
        let key_node = nodes.get(key_idx).ok_or_else(|| {
            SerdeError::custom(format!(
                "tape key index {key_idx} out of bounds (tape length {})",
                nodes.len()
            ))
        })?;
        if key_node.tag != TAG_KEY {
            return Err(SerdeError::custom_at(
                key_node.start,
                format!("corrupted object tape: expected TAG_KEY, found tag {}", key_node.tag),
            ));
        }
        let val_idx = key_idx
            .checked_add(1)
            .ok_or_else(|| SerdeError::custom_at(key_node.start, "tape index overflow"))?;
        if val_idx >= self.end || val_idx >= nodes.len() {
            return Err(SerdeError::custom_at(
                key_node.start,
                "corrupted object tape: key missing value node",
            ));
        }
        self.pending_val = Some(val_idx);
        seed.deserialize(NodeDeserializer {
            doc: self.doc,
            idx: key_idx,
        })
        .map(Some)
    }

    fn next_value_seed<V>(&mut self, seed: V) -> Result<V::Value, Self::Error>
    where
        V: DeserializeSeed<'de>,
    {
        let val_idx = self.pending_val.take().ok_or_else(|| {
            SerdeError::custom("next_value_seed called before next_key_seed")
        })?;
        let next = next_sibling(self.doc.nodes(), val_idx, self.end)?;
        self.cur = next;
        if let Some(rem) = self.remaining.as_mut() {
            *rem = rem.saturating_sub(1);
        }
        seed.deserialize(NodeDeserializer {
            doc: self.doc,
            idx: val_idx,
        })
    }

    fn size_hint(&self) -> Option<usize> {
        self.remaining
    }
}

struct UnitEnumAccess<'doc, 'de> {
    doc: &'doc Document<'de>,
    idx: usize,
    offset: usize,
}

impl<'doc, 'de> EnumAccess<'de> for UnitEnumAccess<'doc, 'de> {
    type Error = SerdeError;
    type Variant = UnitOnlyVariantAccess;

    fn variant_seed<V>(self, seed: V) -> Result<(V::Value, Self::Variant), Self::Error>
    where
        V: DeserializeSeed<'de>,
    {
        let variant = seed.deserialize(NodeDeserializer {
            doc: self.doc,
            idx: self.idx,
        })?;
        Ok((
            variant,
            UnitOnlyVariantAccess {
                offset: self.offset,
            },
        ))
    }
}

struct UnitOnlyVariantAccess {
    offset: usize,
}

impl<'de> VariantAccess<'de> for UnitOnlyVariantAccess {
    type Error = SerdeError;

    fn unit_variant(self) -> Result<(), Self::Error> {
        Ok(())
    }

    fn newtype_variant_seed<T>(self, _seed: T) -> Result<T::Value, Self::Error>
    where
        T: DeserializeSeed<'de>,
    {
        Err(SerdeError::invalid_type_at(
            self.offset,
            de::Unexpected::UnitVariant,
            &"newtype variant",
        ))
    }

    fn tuple_variant<V>(self, _len: usize, _visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        Err(SerdeError::invalid_type_at(
            self.offset,
            de::Unexpected::UnitVariant,
            &"tuple variant",
        ))
    }

    fn struct_variant<V>(
        self,
        _fields: &'static [&'static str],
        _visitor: V,
    ) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        Err(SerdeError::invalid_type_at(
            self.offset,
            de::Unexpected::UnitVariant,
            &"struct variant",
        ))
    }
}

struct MapEnumAccess<'doc, 'de> {
    doc: &'doc Document<'de>,
    key_idx: usize,
    val_idx: usize,
}

impl<'doc, 'de> EnumAccess<'de> for MapEnumAccess<'doc, 'de> {
    type Error = SerdeError;
    type Variant = MapVariantAccess<'doc, 'de>;

    fn variant_seed<V>(self, seed: V) -> Result<(V::Value, Self::Variant), Self::Error>
    where
        V: DeserializeSeed<'de>,
    {
        let variant = seed.deserialize(NodeDeserializer {
            doc: self.doc,
            idx: self.key_idx,
        })?;
        Ok((
            variant,
            MapVariantAccess {
                doc: self.doc,
                val_idx: self.val_idx,
            },
        ))
    }
}

struct MapVariantAccess<'doc, 'de> {
    doc: &'doc Document<'de>,
    val_idx: usize,
}

impl<'doc, 'de> VariantAccess<'de> for MapVariantAccess<'doc, 'de> {
    type Error = SerdeError;

    fn unit_variant(self) -> Result<(), Self::Error> {
        serde::Deserialize::deserialize(NodeDeserializer {
            doc: self.doc,
            idx: self.val_idx,
        })
    }

    fn newtype_variant_seed<T>(self, seed: T) -> Result<T::Value, Self::Error>
    where
        T: DeserializeSeed<'de>,
    {
        seed.deserialize(NodeDeserializer {
            doc: self.doc,
            idx: self.val_idx,
        })
    }

    fn tuple_variant<V>(self, len: usize, visitor: V) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        de::Deserializer::deserialize_tuple(
            NodeDeserializer {
                doc: self.doc,
                idx: self.val_idx,
            },
            len,
            visitor,
        )
    }

    fn struct_variant<V>(
        self,
        fields: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Self::Error>
    where
        V: Visitor<'de>,
    {
        de::Deserializer::deserialize_struct(
            NodeDeserializer {
                doc: self.doc,
                idx: self.val_idx,
            },
            "",
            fields,
            visitor,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mk_node(tag: u8, start: usize, end: usize, extra: usize) -> RatJsonNode {
        RatJsonNode {
            tag,
            flags: 0,
            pad: 0,
            count: 0,
            start,
            end,
            extra,
        }
    }

    #[test]
    fn parse_u64_strict_boundaries_and_rejections() {
        assert_eq!(parse_u64_strict(b"0", 10).unwrap(), 0);
        assert_eq!(parse_u64_strict(b"1", 0).unwrap(), 1);
        assert_eq!(
            parse_u64_strict(b"9223372036854775808", 0).unwrap(),
            (i64::MAX as u64) + 1
        );
        assert_eq!(parse_u64_strict(b"18446744073709551615", 0).unwrap(), u64::MAX);

        for bad in [
            b"".as_slice(),
            b"00",
            b"01",
            b"-0",
            b"-1",
            b"+1",
            b"18446744073709551616",
            b"999999999999999999999",
            b"12a",
            b"1.0",
        ] {
            let err = parse_u64_strict(bad, 5).unwrap_err();
            assert_eq!(err.code, ERR_INVALID_NUMBER, "expected error for {bad:?}");
            assert!(err.offset >= 5);
        }
    }

    #[test]
    fn parse_i128_and_u128_strict_boundaries() {
        assert_eq!(parse_i128_strict(b"-0", 0).unwrap(), 0);
        assert_eq!(parse_i128_strict(i128::MIN.to_string().as_bytes(), 0).unwrap(), i128::MIN);
        assert_eq!(parse_i128_strict(i128::MAX.to_string().as_bytes(), 0).unwrap(), i128::MAX);
        assert_eq!(parse_u128_strict(u128::MAX.to_string().as_bytes(), 0).unwrap(), u128::MAX);
        assert!(parse_i128_strict(b"-170141183460469231731687303715884105729", 0).is_err());
        assert!(parse_u128_strict(b"340282366920938463463374607431768211456", 0).is_err());
    }

    #[test]
    fn corrupted_tape_bounds_return_errors() {
        // Out-of-bounds span
        let bad_span = mk_node(TAG_STRING, 5, 3, 0);
        assert!(raw_span_in(b"abcdef", &bad_span).is_err());
        let oob_span = mk_node(TAG_STRING, 0, 10, 0);
        assert!(raw_span_in(b"abc", &oob_span).is_err());

        // Container with self-pointing / OOB / wrong-tag extra
        let bad_self = [mk_node(TAG_ARRAY_START, 0, 2, 0)];
        assert!(validate_container(&bad_self, 0, TAG_ARRAY_END).is_err());

        let bad_oob = [mk_node(TAG_ARRAY_START, 0, 2, 5)];
        assert!(validate_container(&bad_oob, 0, TAG_ARRAY_END).is_err());

        let wrong_end = [
            mk_node(TAG_ARRAY_START, 0, 2, 1),
            mk_node(TAG_OBJECT_END, 1, 2, 0),
        ];
        assert!(validate_container(&wrong_end, 0, TAG_ARRAY_END).is_err());

        // Nested container escaping parent end
        let escaping = [
            mk_node(TAG_ARRAY_START, 0, 4, 2),
            mk_node(TAG_ARRAY_START, 1, 4, 3),
            mk_node(TAG_ARRAY_END, 2, 3, 0),
            mk_node(TAG_ARRAY_END, 3, 4, 1),
        ];
        assert!(next_sibling(&escaping, 1, 2).is_err());
    }
}
