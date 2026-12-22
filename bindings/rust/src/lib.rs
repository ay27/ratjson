//! Safe, zero-dependency Rust bindings for `libratjson.so`.
//!
//! Loads the shared library dynamically via `dlopen`/`dlsym`/`dlclose` using
//! only the Rust standard library and `libdl`. Enable the optional `serde`
//! feature for zero-copy `serde::Deserializer` support (`Library::from_slice`,
//! `Library::from_slice_with_options`, `Document::deserialize_node`).

#[cfg(feature = "serde")]
mod serde_de;

#[cfg(feature = "serde")]
pub use serde_de::SerdeError;

use std::ffi::{CStr, CString, c_char, c_int, c_void};
use std::fmt;
use std::ops::Deref;
use std::path::{Path, PathBuf};
use std::ptr::NonNull;
use std::sync::{Arc, Mutex};

pub const VERSION: u32 = 0x000400;

pub const TAG_NULL: u8 = 0;
pub const TAG_FALSE: u8 = 1;
pub const TAG_TRUE: u8 = 2;
pub const TAG_NUMBER: u8 = 3;
pub const TAG_STRING: u8 = 4;
pub const TAG_KEY: u8 = 5;
pub const TAG_ARRAY_START: u8 = 6;
pub const TAG_ARRAY_END: u8 = 7;
pub const TAG_OBJECT_START: u8 = 8;
pub const TAG_OBJECT_END: u8 = 9;

pub const FLAG_HAS_ESCAPE: u8 = 1;
pub const FLAG_IS_FLOAT: u8 = 1;

pub const ERR_OK: u32 = 0;
pub const ERR_UNEXPECTED_EOF: u32 = 1;
pub const ERR_UNEXPECTED_BYTE: u32 = 2;
pub const ERR_TRAILING_DATA: u32 = 3;
pub const ERR_INVALID_UTF8: u32 = 4;
pub const ERR_INVALID_ESCAPE: u32 = 5;
pub const ERR_INVALID_SURROGATE: u32 = 6;
pub const ERR_CONTROL_CHAR: u32 = 7;
pub const ERR_INVALID_NUMBER: u32 = 8;
pub const ERR_INVALID_LITERAL: u32 = 9;
pub const ERR_DEPTH_LIMIT: u32 = 10;
pub const ERR_NODE_LIMIT: u32 = 11;
pub const ERR_INVALID_POINTER: u32 = 12;
pub const ERR_NULL_POINTER: u32 = 13;
pub const ERR_NOT_FOUND: u32 = 14;
pub const ERR_DUPLICATE_KEY: u32 = 15;
pub const ERR_INVALID_JSONPATH: u32 = 16;

pub const OPT_REJECT_DUPLICATE_KEYS: u32 = 1;

pub const DIFF_ADDED: u8 = 1;
pub const DIFF_REMOVED: u8 = 2;
pub const DIFF_CHANGED: u8 = 3;

/// Options for `Library::validate_with_options` and `Library::parse_with_options`.
///
/// A `max_depth` or `max_nodes` value of `0` selects the library default limit.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ParseOptions {
    pub max_depth: usize,
    pub max_nodes: usize,
    pub reject_duplicate_keys: bool,
}

impl ParseOptions {
    pub fn flags(self) -> u32 {
        if self.reject_duplicate_keys {
            OPT_REJECT_DUPLICATE_KEYS
        } else {
            0
        }
    }
}

const RTLD_NOW: c_int = 2;

#[link(name = "dl")]
unsafe extern "C" {
    fn dlopen(filename: *const c_char, flags: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    fn dlclose(handle: *mut c_void) -> c_int;
    fn dlerror() -> *const c_char;
}

/// Serializes `dlopen`/`dlsym`/`dlerror` calls because `dlerror` state may be shared.
static DL_LOCK: Mutex<()> = Mutex::new(());

#[repr(C)]
struct RatJsonDoc {
    _private: [u8; 0],
}

#[repr(C)]
struct RatJsonBuf {
    _private: [u8; 0],
}

/// C-ABI mirror of `json_core::TapeNode` (32 bytes on 64-bit targets).
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct RatJsonNode {
    pub tag: u8,
    pub flags: u8,
    pub pad: u16,
    pub count: u32,
    pub start: usize,
    pub end: usize,
    pub extra: usize,
}

#[cfg(target_pointer_width = "64")]
const _: () = assert!(std::mem::size_of::<RatJsonNode>() == 32);

/// Error returned by library loading, parsing, validation, unescaping, or queries.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RatJsonError {
    pub code: u32,
    pub offset: usize,
    pub message: String,
}

impl RatJsonError {
    pub fn from_code(code: u32, offset: usize) -> Self {
        Self {
            code,
            offset,
            message: error_message(code).to_owned(),
        }
    }

    pub fn load(message: impl Into<String>) -> Self {
        Self {
            code: ERR_NULL_POINTER,
            offset: 0,
            message: message.into(),
        }
    }
}

impl fmt::Display for RatJsonError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "ratjson error {} ({}) at byte offset {}",
            self.code, self.message, self.offset
        )
    }
}

impl std::error::Error for RatJsonError {}

pub fn error_message(code: u32) -> &'static str {
    match code {
        ERR_OK => "ok",
        ERR_UNEXPECTED_EOF => "unexpected end of input",
        ERR_UNEXPECTED_BYTE => "unexpected byte",
        ERR_TRAILING_DATA => "trailing data after JSON value",
        ERR_INVALID_UTF8 => "invalid UTF-8 sequence",
        ERR_INVALID_ESCAPE => "invalid escape sequence",
        ERR_INVALID_SURROGATE => "invalid UTF-16 surrogate",
        ERR_CONTROL_CHAR => "unescaped control character in string",
        ERR_INVALID_NUMBER => "invalid number",
        ERR_INVALID_LITERAL => "invalid literal",
        ERR_DEPTH_LIMIT => "nesting depth limit exceeded",
        ERR_NODE_LIMIT => "node count limit exceeded",
        ERR_INVALID_POINTER => "invalid JSON pointer",
        ERR_NULL_POINTER => "null pointer with non-zero length",
        ERR_NOT_FOUND => "JSON pointer target not found",
        ERR_DUPLICATE_KEY => "duplicate key in object",
        ERR_INVALID_JSONPATH => "invalid JSONPath expression",
        _ => "unknown error",
    }
}

type FnVersion = unsafe extern "C" fn() -> u32;
type FnValidate = unsafe extern "C" fn(*const u8, usize, *mut usize) -> u32;
type FnParse = unsafe extern "C" fn(*const u8, usize, *mut u32, *mut usize) -> *mut RatJsonDoc;
type FnDocFree = unsafe extern "C" fn(*mut RatJsonDoc);
type FnDocNodeCount = unsafe extern "C" fn(*const RatJsonDoc) -> usize;
type FnDocMaxDepth = unsafe extern "C" fn(*const RatJsonDoc) -> usize;
type FnDocNodesPtr = unsafe extern "C" fn(*const RatJsonDoc) -> *const RatJsonNode;
type FnQueryPointer = unsafe extern "C" fn(
    *const RatJsonDoc,
    *const u8,
    usize,
    *const u8,
    usize,
    *mut usize,
) -> u32;
type FnUnescape = unsafe extern "C" fn(*const u8, usize, *mut *mut RatJsonBuf) -> u32;
type FnFormat = unsafe extern "C" fn(
    *const RatJsonDoc,
    *const u8,
    usize,
    usize,
    u32,
    *mut *mut RatJsonBuf,
) -> u32;
type FnBufPtr = unsafe extern "C" fn(*const RatJsonBuf) -> *const u8;
type FnBufLen = unsafe extern "C" fn(*const RatJsonBuf) -> usize;
type FnBufFree = unsafe extern "C" fn(*mut RatJsonBuf);
type FnValidateWithOptions =
    unsafe extern "C" fn(*const u8, usize, usize, usize, u32, *mut usize) -> u32;
type FnParseWithOptions = unsafe extern "C" fn(
    *const u8,
    usize,
    usize,
    usize,
    u32,
    *mut u32,
    *mut usize,
) -> *mut RatJsonDoc;
type FnQueryMany = unsafe extern "C" fn(
    *const RatJsonDoc,
    *const u8,
    usize,
    *const *const u8,
    *const usize,
    usize,
    *mut usize,
    *mut u32,
) -> u32;
type FnDiff = unsafe extern "C" fn(
    *const u8,
    usize,
    *const u8,
    usize,
    *mut u32,
    *mut *mut RatJsonBuf,
) -> u32;
type FnParseI64 = unsafe extern "C" fn(*const u8, usize, *mut i64) -> u32;
type FnParseF64 = unsafe extern "C" fn(*const u8, usize, *mut f64) -> u32;
type FnQueryJsonpath = unsafe extern "C" fn(
    *const RatJsonDoc,
    *const u8,
    usize,
    *const u8,
    usize,
    *mut usize,
    usize,
    *mut usize,
) -> u32;

struct DlHandle(*mut c_void);

impl Drop for DlHandle {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: `self.0` came from a successful `dlopen`. `libratjson.so` is
            // linked with `-Wl,-z,nodelete`, so closing the handle never unmaps code
            // still referenced by any live caller.
            unsafe {
                dlclose(self.0);
            }
        }
    }
}

struct LibInner {
    _handle: DlHandle,
    version: FnVersion,
    validate: FnValidate,
    parse: FnParse,
    doc_free: FnDocFree,
    doc_node_count: FnDocNodeCount,
    doc_max_depth: FnDocMaxDepth,
    doc_nodes_ptr: FnDocNodesPtr,
    query_pointer: FnQueryPointer,
    unescape: FnUnescape,
    format: FnFormat,
    buf_ptr: FnBufPtr,
    buf_len: FnBufLen,
    buf_free: FnBufFree,
    validate_with_options: FnValidateWithOptions,
    parse_with_options: FnParseWithOptions,
    query_many: FnQueryMany,
    diff: FnDiff,
    parse_i64: FnParseI64,
    parse_f64: FnParseF64,
    query_jsonpath: FnQueryJsonpath,
}

// SAFETY: `LibInner` owns an immutable dynamic library handle and function pointers
// resolved once via `RTLD_NOW`. The exported `libratjson.so` routines operate only on
// caller-supplied buffers and per-handle `Arc`-backed immutable Rust values (`Tape`
// and `Vec<u8>`), with no unsynchronized global mutable state.
unsafe impl Send for LibInner {}
unsafe impl Sync for LibInner {}

fn last_dlerror() -> String {
    // SAFETY: Caller holds `DL_LOCK`, and `dlerror` returns either null or a valid
    // NUL-terminated string owned by the dynamic linker until the next `dl*` call.
    unsafe {
        let ptr = dlerror();
        if ptr.is_null() {
            "unknown dynamic linker error".to_owned()
        } else {
            CStr::from_ptr(ptr).to_string_lossy().into_owned()
        }
    }
}

unsafe fn load_symbol<T: Copy>(handle: *mut c_void, name: &CStr) -> Result<T, RatJsonError> {
    assert_eq!(
        std::mem::size_of::<T>(),
        std::mem::size_of::<*mut c_void>(),
        "symbol type size must match pointer size"
    );
    // SAFETY: Caller holds `DL_LOCK` and guarantees `handle` is a valid `dlopen` handle.
    // POSIX specifies clearing `dlerror()` before `dlsym` to detect errors unambiguously.
    unsafe {
        let _ = dlerror();
        let sym = dlsym(handle, name.as_ptr());
        let err = dlerror();
        if !err.is_null() || sym.is_null() {
            let detail = if err.is_null() {
                "null symbol".to_owned()
            } else {
                CStr::from_ptr(err).to_string_lossy().into_owned()
            };
            return Err(RatJsonError::load(format!(
                "dlsym({}) failed: {detail}",
                name.to_string_lossy()
            )));
        }
        Ok(std::mem::transmute_copy::<*mut c_void, T>(&sym))
    }
}

fn ptr_len(data: &[u8]) -> (*const u8, usize) {
    if data.is_empty() {
        (std::ptr::null(), 0)
    } else {
        (data.as_ptr(), data.len())
    }
}

/// Dynamically loaded handle to `libratjson.so`.
#[derive(Clone)]
pub struct Library {
    inner: Arc<LibInner>,
}

impl Library {
    /// Load `libratjson.so` from an explicit filesystem path.
    pub fn open<P: AsRef<Path>>(path: P) -> Result<Self, RatJsonError> {
        let path_ref = path.as_ref();
        let c_path = CString::new(path_ref.to_string_lossy().as_bytes())
            .map_err(|_| RatJsonError::load("library path contains an interior NUL byte"))?;

        let _guard = DL_LOCK
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());

        // SAFETY: `c_path` is a valid NUL-terminated path string and `DL_LOCK`
        // serializes dynamic linker calls.
        let raw_handle = unsafe { dlopen(c_path.as_ptr(), RTLD_NOW) };
        if raw_handle.is_null() {
            return Err(RatJsonError::load(format!(
                "dlopen({}) failed: {}",
                path_ref.display(),
                last_dlerror()
            )));
        }
        let handle = DlHandle(raw_handle);

        // SAFETY: Every symbol signature matches `bindings/c/ratjson.h` and `handle`
        // stays alive for the lifetime of `LibInner`.
        let inner = unsafe {
            LibInner {
                version: load_symbol(handle.0, c"ratjson_version")?,
                validate: load_symbol(handle.0, c"ratjson_validate")?,
                parse: load_symbol(handle.0, c"ratjson_parse")?,
                doc_free: load_symbol(handle.0, c"ratjson_doc_free")?,
                doc_node_count: load_symbol(handle.0, c"ratjson_doc_node_count")?,
                doc_max_depth: load_symbol(handle.0, c"ratjson_doc_max_depth")?,
                doc_nodes_ptr: load_symbol(handle.0, c"ratjson_doc_nodes_ptr")?,
                query_pointer: load_symbol(handle.0, c"ratjson_query_pointer")?,
                unescape: load_symbol(handle.0, c"ratjson_unescape")?,
                format: load_symbol(handle.0, c"ratjson_format")?,
                buf_ptr: load_symbol(handle.0, c"ratjson_buf_ptr")?,
                buf_len: load_symbol(handle.0, c"ratjson_buf_len")?,
                buf_free: load_symbol(handle.0, c"ratjson_buf_free")?,
                validate_with_options: load_symbol(handle.0, c"ratjson_validate_with_options")?,
                parse_with_options: load_symbol(handle.0, c"ratjson_parse_with_options")?,
                query_many: load_symbol(handle.0, c"ratjson_query_many")?,
                diff: load_symbol(handle.0, c"ratjson_diff")?,
                parse_i64: load_symbol(handle.0, c"ratjson_parse_i64")?,
                parse_f64: load_symbol(handle.0, c"ratjson_parse_f64")?,
                query_jsonpath: load_symbol(handle.0, c"ratjson_query_jsonpath")?,
                _handle: handle,
            }
        };

        Ok(Self {
            inner: Arc::new(inner),
        })
    }

    /// Locate and load `libratjson.so` from `RATJSON_LIB` or standard local paths.
    pub fn open_default() -> Result<Self, RatJsonError> {
        let mut candidates: Vec<PathBuf> = Vec::new();
        if let Some(env_val) = std::env::var_os("RATJSON_LIB")
            && !env_val.is_empty()
        {
            candidates.push(PathBuf::from(env_val));
        }
        candidates.push(PathBuf::from("./libratjson.so"));
        candidates.push(PathBuf::from("bazel-bin/crates/json_ffi/libratjson.so"));
        if let Ok(exe) = std::env::current_exe()
            && let Some(dir) = exe.parent()
        {
            candidates.push(dir.join("libratjson.so"));
        }

        for candidate in &candidates {
            if candidate.is_file() {
                return Self::open(candidate);
            }
        }

        let searched = candidates
            .iter()
            .map(|p| p.display().to_string())
            .collect::<Vec<_>>()
            .join(", ");
        Err(RatJsonError::load(format!(
            "could not locate libratjson.so; searched: {searched}. Set RATJSON_LIB explicitly."
        )))
    }

    /// Return the packed ABI version (`0x000400`).
    pub fn version(&self) -> u32 {
        // SAFETY: `ratjson_version` takes no arguments and has no preconditions.
        unsafe { (self.inner.version)() }
    }

    /// Validate UTF-8 RFC 8259 JSON without allocating a tape.
    pub fn validate(&self, data: &[u8]) -> Result<(), RatJsonError> {
        let (ptr, len) = ptr_len(data);
        let mut err_offset: usize = 0;
        // SAFETY: `ptr` is valid for `len` bytes (or null when `len == 0`), and
        // `err_offset` is a valid writable pointer.
        let code = unsafe { (self.inner.validate)(ptr, len, &mut err_offset) };
        if code == ERR_OK {
            Ok(())
        } else {
            Err(RatJsonError::from_code(code, err_offset))
        }
    }

    /// Validate UTF-8 RFC 8259 JSON with explicit depth, node, and duplicate-key options.
    pub fn validate_with_options(&self, data: &[u8], opts: ParseOptions) -> Result<(), RatJsonError> {
        let (ptr, len) = ptr_len(data);
        let mut err_offset: usize = 0;
        // SAFETY: `ptr` is valid for `len` bytes (or null when `len == 0`), and
        // `err_offset` is a valid writable pointer.
        let code = unsafe {
            (self.inner.validate_with_options)(
                ptr,
                len,
                opts.max_depth,
                opts.max_nodes,
                opts.flags(),
                &mut err_offset,
            )
        };
        if code == ERR_OK {
            Ok(())
        } else {
            Err(RatJsonError::from_code(code, err_offset))
        }
    }

    fn document_from_raw<'a>(
        &self,
        raw_doc: *mut RatJsonDoc,
        data: &'a [u8],
        err_code: u32,
        err_offset: usize,
    ) -> Result<Document<'a>, RatJsonError> {
        let Some(doc) = NonNull::new(raw_doc) else {
            let code = if err_code == ERR_OK {
                ERR_UNEXPECTED_EOF
            } else {
                err_code
            };
            return Err(RatJsonError::from_code(code, err_offset));
        };
        // SAFETY: `doc` is a valid live handle returned by `ratjson_parse*`.
        let (node_count, max_depth, nodes_ptr) = unsafe {
            (
                (self.inner.doc_node_count)(doc.as_ptr()),
                (self.inner.doc_max_depth)(doc.as_ptr()),
                (self.inner.doc_nodes_ptr)(doc.as_ptr()),
            )
        };
        Ok(Document {
            lib: Arc::clone(&self.inner),
            doc,
            data,
            node_count,
            max_depth,
            nodes_ptr,
        })
    }

    /// Parse UTF-8 RFC 8259 JSON into a zero-copy `Document` borrowing `data`.
    pub fn parse<'a>(&self, data: &'a [u8]) -> Result<Document<'a>, RatJsonError> {
        let (ptr, len) = ptr_len(data);
        let mut err_code: u32 = 0;
        let mut err_offset: usize = 0;
        // SAFETY: `ptr`/`len` match `data`; out-pointers are valid writable locals.
        let raw_doc = unsafe { (self.inner.parse)(ptr, len, &mut err_code, &mut err_offset) };
        self.document_from_raw(raw_doc, data, err_code, err_offset)
    }

    /// Parse UTF-8 RFC 8259 JSON with explicit depth, node, and duplicate-key options.
    pub fn parse_with_options<'a>(
        &self,
        data: &'a [u8],
        opts: ParseOptions,
    ) -> Result<Document<'a>, RatJsonError> {
        let (ptr, len) = ptr_len(data);
        let mut err_code: u32 = 0;
        let mut err_offset: usize = 0;
        // SAFETY: `ptr`/`len` match `data`; out-pointers are valid writable locals.
        let raw_doc = unsafe {
            (self.inner.parse_with_options)(
                ptr,
                len,
                opts.max_depth,
                opts.max_nodes,
                opts.flags(),
                &mut err_code,
                &mut err_offset,
            )
        };
        self.document_from_raw(raw_doc, data, err_code, err_offset)
    }

    /// Unescape JSON string interior bytes (excluding surrounding quotes).
    pub fn unescape(&self, raw: &[u8]) -> Result<OwnedBuf, RatJsonError> {
        unescape_with(&self.inner, raw)
    }

    /// Compute structural JSON diff between `a` and `b`.
    ///
    /// Returns `(is_equal, json_buf)` where `json_buf` contains the compact JSON array
    /// `[{"op":"add"|"remove"|"replace","path":"..."}]`.
    pub fn diff(&self, a: &[u8], b: &[u8]) -> Result<(bool, OwnedBuf), RatJsonError> {
        let (a_ptr, a_len) = ptr_len(a);
        let (b_ptr, b_len) = ptr_len(b);
        let mut is_equal: u32 = 0;
        let mut out_buf: *mut RatJsonBuf = std::ptr::null_mut();
        // SAFETY: `a_ptr`/`a_len` and `b_ptr`/`b_len` match slices; out-pointers are writable locals.
        let code = unsafe {
            (self.inner.diff)(a_ptr, a_len, b_ptr, b_len, &mut is_equal, &mut out_buf)
        };
        if code != ERR_OK {
            if !out_buf.is_null() {
                unsafe {
                    (self.inner.buf_free)(out_buf);
                }
            }
            return Err(RatJsonError::from_code(code, 0));
        }
        let buf = OwnedBuf::from_raw(Arc::clone(&self.inner), out_buf)?;
        Ok((is_equal != 0, buf))
    }

    /// Parse a JSON integer token into a signed 64-bit integer.
    pub fn parse_i64(&self, raw: &[u8]) -> Result<i64, RatJsonError> {
        parse_i64_with(&self.inner, raw)
    }

    /// Parse a JSON number token into an IEEE 754 `f64`.
    pub fn parse_f64(&self, raw: &[u8]) -> Result<f64, RatJsonError> {
        parse_f64_with(&self.inner, raw)
    }

    /// Parse UTF-8 RFC 8259 JSON and deserialize the root value via Serde.
    ///
    /// Unescaped string values and object keys are borrowed zero-copy from `data`
    /// (`&'de str`); escaped strings are decoded via `ratjson_unescape`.
    #[cfg(feature = "serde")]
    pub fn from_slice<'de, T>(&self, data: &'de [u8]) -> Result<T, SerdeError>
    where
        T: serde::Deserialize<'de>,
    {
        let doc = self.parse(data).map_err(SerdeError::from)?;
        doc.deserialize_node(0)
    }

    /// Parse UTF-8 RFC 8259 JSON with explicit options and deserialize via Serde.
    ///
    /// Use `ParseOptions { reject_duplicate_keys: true, .. }` to enforce strict
    /// unique object keys (including escaped equivalents such as `"a"` vs `"\u0061"`).
    #[cfg(feature = "serde")]
    pub fn from_slice_with_options<'de, T>(
        &self,
        data: &'de [u8],
        opts: ParseOptions,
    ) -> Result<T, SerdeError>
    where
        T: serde::Deserialize<'de>,
    {
        let doc = self
            .parse_with_options(data, opts)
            .map_err(SerdeError::from)?;
        doc.deserialize_node(0)
    }
}

fn parse_i64_with(lib: &Arc<LibInner>, raw: &[u8]) -> Result<i64, RatJsonError> {
    let (ptr, len) = ptr_len(raw);
    let mut out_val: i64 = 0;
    // SAFETY: `ptr`/`len` match `raw`, and `out_val` is a valid writable local.
    let code = unsafe { (lib.parse_i64)(ptr, len, &mut out_val) };
    if code == ERR_OK {
        Ok(out_val)
    } else {
        Err(RatJsonError::from_code(code, 0))
    }
}

fn parse_f64_with(lib: &Arc<LibInner>, raw: &[u8]) -> Result<f64, RatJsonError> {
    let (ptr, len) = ptr_len(raw);
    let mut out_val: f64 = 0.0;
    // SAFETY: `ptr`/`len` match `raw`, and `out_val` is a valid writable local.
    let code = unsafe { (lib.parse_f64)(ptr, len, &mut out_val) };
    if code == ERR_OK {
        Ok(out_val)
    } else {
        Err(RatJsonError::from_code(code, 0))
    }
}

fn unescape_with(lib: &Arc<LibInner>, raw: &[u8]) -> Result<OwnedBuf, RatJsonError> {
    let (ptr, len) = ptr_len(raw);
    let mut out_buf: *mut RatJsonBuf = std::ptr::null_mut();
    // SAFETY: `ptr`/`len` match `raw`, and `out_buf` is a valid writable pointer.
    let code = unsafe { (lib.unescape)(ptr, len, &mut out_buf) };
    if code != ERR_OK {
        return Err(RatJsonError::from_code(code, 0));
    }
    OwnedBuf::from_raw(Arc::clone(lib), out_buf)
}

/// Parsed JSON tape borrowing the original input slice `'a`.
pub struct Document<'a> {
    lib: Arc<LibInner>,
    doc: NonNull<RatJsonDoc>,
    data: &'a [u8],
    node_count: usize,
    max_depth: usize,
    nodes_ptr: *const RatJsonNode,
}

// SAFETY: After `ratjson_parse` returns, the backing `Tape` is only read through shared
// references until `Document::drop` runs exclusively with `&mut self`.
unsafe impl Send for Document<'_> {}
unsafe impl Sync for Document<'_> {}

impl Drop for Document<'_> {
    fn drop(&mut self) {
        // SAFETY: `self.doc` is uniquely owned by this `Document` and freed exactly once.
        unsafe {
            (self.lib.doc_free)(self.doc.as_ptr());
        }
    }
}

impl<'a> Document<'a> {
    pub fn node_count(&self) -> usize {
        self.node_count
    }

    pub fn max_depth(&self) -> usize {
        self.max_depth
    }

    pub fn data(&self) -> &'a [u8] {
        self.data
    }

    pub fn nodes(&self) -> &[RatJsonNode] {
        if self.node_count == 0 || self.nodes_ptr.is_null() {
            return &[];
        }
        // SAFETY: `nodes_ptr` points to an immutable slice of `node_count` `RatJsonNode`
        // elements owned by `self.doc` for the lifetime of `&self`.
        unsafe { std::slice::from_raw_parts(self.nodes_ptr, self.node_count) }
    }

    /// Return a handle to the root node (tape index `0`).
    pub fn root(&self) -> NodeRef<'_, 'a> {
        NodeRef { doc: self, idx: 0 }
    }

    /// Query an RFC 6901 JSON Pointer (e.g. `"/users/0/name"`, `""` for root).
    pub fn query_pointer(&self, pointer: &str) -> Result<NodeRef<'_, 'a>, RatJsonError> {
        self.query_pointer_bytes(pointer.as_bytes())
    }

    /// Query an RFC 6901 JSON Pointer given as raw UTF-8 bytes.
    pub fn query_pointer_bytes(&self, pointer: &[u8]) -> Result<NodeRef<'_, 'a>, RatJsonError> {
        let (data_ptr, data_len) = ptr_len(self.data);
        let (ptr, ptr_len_val) = ptr_len(pointer);
        let mut out_idx: usize = 0;
        // SAFETY: `self.doc` is live, `data` and `pointer` match their lengths, and
        // `out_idx` is a valid writable pointer.
        let code = unsafe {
            (self.lib.query_pointer)(
                self.doc.as_ptr(),
                data_ptr,
                data_len,
                ptr,
                ptr_len_val,
                &mut out_idx,
            )
        };
        if code != ERR_OK {
            return Err(RatJsonError::from_code(code, 0));
        }
        if out_idx >= self.node_count {
            return Err(RatJsonError::from_code(ERR_NOT_FOUND, out_idx));
        }
        Ok(NodeRef {
            doc: self,
            idx: out_idx,
        })
    }

    /// Query multiple RFC 6901 JSON Pointers in a single FFI call.
    pub fn query_many<'doc>(
        &'doc self,
        pointers: &[&str],
    ) -> Result<Vec<Result<NodeRef<'doc, 'a>, RatJsonError>>, RatJsonError> {
        let count = pointers.len();
        if count == 0 {
            return Ok(Vec::new());
        }
        let (data_ptr, data_len) = ptr_len(self.data);
        let mut ptrs: Vec<*const u8> = Vec::with_capacity(count);
        let mut lens: Vec<usize> = Vec::with_capacity(count);
        for p in pointers {
            let (ptr, len) = ptr_len(p.as_bytes());
            ptrs.push(ptr);
            lens.push(len);
        }
        let mut out_indices = vec![0usize; count];
        let mut out_codes = vec![0u32; count];
        // SAFETY: `self.doc` is live; `data`, `ptrs`, `lens`, `out_indices`, and `out_codes`
        // all match their lengths and remain alive for the duration of the call.
        let code = unsafe {
            (self.lib.query_many)(
                self.doc.as_ptr(),
                data_ptr,
                data_len,
                ptrs.as_ptr(),
                lens.as_ptr(),
                count,
                out_indices.as_mut_ptr(),
                out_codes.as_mut_ptr(),
            )
        };
        if code != ERR_OK {
            return Err(RatJsonError::from_code(code, 0));
        }
        let mut results = Vec::with_capacity(count);
        for i in 0..count {
            let entry_code = out_codes[i];
            if entry_code == ERR_OK {
                let idx = out_indices[i];
                if idx >= self.node_count {
                    results.push(Err(RatJsonError::from_code(ERR_NOT_FOUND, idx)));
                } else {
                    results.push(Ok(NodeRef { doc: self, idx }));
                }
            } else {
                results.push(Err(RatJsonError::from_code(entry_code, 0)));
            }
        }
        Ok(results)
    }

    /// Query a JSONPath expression and return all matching nodes in document order.
    pub fn jsonpath(&self, expr: &str) -> Result<Vec<NodeRef<'_, 'a>>, RatJsonError> {
        self.jsonpath_bytes(expr.as_bytes())
    }

    /// Query a JSONPath expression given as raw UTF-8 bytes.
    pub fn jsonpath_bytes(&self, expr: &[u8]) -> Result<Vec<NodeRef<'_, 'a>>, RatJsonError> {
        let (data_ptr, data_len) = ptr_len(self.data);
        let (expr_ptr, expr_len) = ptr_len(expr);
        let mut stack_buf = [0usize; 64];
        let mut out_count: usize = 0;
        // SAFETY: `self.doc` is live; `data`, `expr`, `stack_buf`, and `out_count`
        // all match their lengths and remain alive for the duration of the call.
        let code = unsafe {
            (self.lib.query_jsonpath)(
                self.doc.as_ptr(),
                data_ptr,
                data_len,
                expr_ptr,
                expr_len,
                stack_buf.as_mut_ptr(),
                stack_buf.len(),
                &mut out_count,
            )
        };
        if code != ERR_OK {
            return Err(RatJsonError::from_code(code, 0));
        }
        if out_count <= stack_buf.len() {
            return self.indices_to_nodes(&stack_buf[..out_count]);
        }
        let cap = out_count;
        let mut heap_buf = vec![0usize; cap];
        let mut retry_count: usize = 0;
        // SAFETY: `self.doc` is live; `data`, `expr`, `heap_buf`, and `retry_count`
        // all match their lengths and remain alive for the duration of the call.
        let retry_code = unsafe {
            (self.lib.query_jsonpath)(
                self.doc.as_ptr(),
                data_ptr,
                data_len,
                expr_ptr,
                expr_len,
                heap_buf.as_mut_ptr(),
                cap,
                &mut retry_count,
            )
        };
        if retry_code != ERR_OK {
            return Err(RatJsonError::from_code(retry_code, 0));
        }
        if retry_count > cap {
            return Err(RatJsonError::from_code(ERR_NODE_LIMIT, 0));
        }
        self.indices_to_nodes(&heap_buf[..retry_count])
    }

    fn indices_to_nodes(&self, indices: &[usize]) -> Result<Vec<NodeRef<'_, 'a>>, RatJsonError> {
        let mut nodes = Vec::with_capacity(indices.len());
        for &idx in indices {
            if idx >= self.node_count {
                return Err(RatJsonError::from_code(ERR_NOT_FOUND, idx));
            }
            nodes.push(NodeRef { doc: self, idx });
        }
        Ok(nodes)
    }

    /// Format the subtree at `node_idx` (`indent == 0` for compact JSON).
    pub fn format(&self, node_idx: usize, indent: u32) -> Result<OwnedBuf, RatJsonError> {
        if node_idx >= self.node_count {
            return Err(RatJsonError::from_code(ERR_NOT_FOUND, node_idx));
        }
        let (data_ptr, data_len) = ptr_len(self.data);
        let mut out_buf: *mut RatJsonBuf = std::ptr::null_mut();
        // SAFETY: `self.doc` is live, `data_ptr`/`data_len` match `self.data`, and
        // `out_buf` is a valid writable pointer.
        let code = unsafe {
            (self.lib.format)(
                self.doc.as_ptr(),
                data_ptr,
                data_len,
                node_idx,
                indent,
                &mut out_buf,
            )
        };
        if code != ERR_OK {
            return Err(RatJsonError::from_code(code, 0));
        }
        OwnedBuf::from_raw(Arc::clone(&self.lib), out_buf)
    }

    /// Deserialize the JSON subtree rooted at `node_idx` via Serde.
    ///
    /// Unescaped strings and object keys borrow directly from the underlying
    /// input slice `'a` (`visit_borrowed_str`); escaped strings are unescaped
    /// via `ratjson_unescape`.
    #[cfg(feature = "serde")]
    pub fn deserialize_node<T>(&self, node_idx: usize) -> Result<T, SerdeError>
    where
        T: serde::Deserialize<'a>,
    {
        serde_de::deserialize_node(self, node_idx)
    }

    #[cfg(feature = "serde")]
    pub(crate) fn unescape_raw(&self, raw: &[u8]) -> Result<OwnedBuf, RatJsonError> {
        unescape_with(&self.lib, raw)
    }

    #[cfg(feature = "serde")]
    pub(crate) fn parse_i64_raw(&self, raw: &[u8]) -> Result<i64, RatJsonError> {
        parse_i64_with(&self.lib, raw)
    }

    #[cfg(feature = "serde")]
    pub(crate) fn parse_f64_raw(&self, raw: &[u8]) -> Result<f64, RatJsonError> {
        parse_f64_with(&self.lib, raw)
    }
}

/// Borrowed reference to a single node inside a `Document`.
#[derive(Clone, Copy)]
pub struct NodeRef<'doc, 'data> {
    doc: &'doc Document<'data>,
    idx: usize,
}

impl<'doc, 'data> NodeRef<'doc, 'data> {
    pub fn index(&self) -> usize {
        self.idx
    }

    pub fn node(&self) -> &'doc RatJsonNode {
        &self.doc.nodes()[self.idx]
    }

    pub fn tag(&self) -> u8 {
        self.node().tag
    }

    pub fn flags(&self) -> u8 {
        self.node().flags
    }

    pub fn count(&self) -> u32 {
        self.node().count
    }

    pub fn has_escape(&self) -> bool {
        matches!(self.tag(), TAG_STRING | TAG_KEY) && (self.flags() & FLAG_HAS_ESCAPE) != 0
    }

    pub fn is_float(&self) -> bool {
        self.tag() == TAG_NUMBER && (self.flags() & FLAG_IS_FLOAT) != 0
    }

    /// Raw slice from the input buffer for this node's `[start..end]` span.
    ///
    /// For `TAG_STRING` and `TAG_KEY`, this excludes the surrounding quotes.
    pub fn raw_bytes(&self) -> &'data [u8] {
        let n = self.node();
        let data = self.doc.data();
        if n.start <= n.end && n.end <= data.len() {
            &data[n.start..n.end]
        } else {
            &[]
        }
    }

    /// Interpret `raw_bytes()` as UTF-8 without unescaping.
    pub fn as_str(&self) -> Result<&'data str, std::str::Utf8Error> {
        std::str::from_utf8(self.raw_bytes())
    }

    /// Decode a `TAG_STRING` or `TAG_KEY` node into an owned UTF-8 `String`,
    /// calling `ratjson_unescape` only when `FLAG_HAS_ESCAPE` is set.
    pub fn unescaped_string(&self) -> Result<String, RatJsonError> {
        let n = self.node();
        if n.tag != TAG_STRING && n.tag != TAG_KEY {
            return Err(RatJsonError::from_code(ERR_UNEXPECTED_BYTE, n.start));
        }
        let raw = self.raw_bytes();
        if (n.flags & FLAG_HAS_ESCAPE) == 0 {
            let s = std::str::from_utf8(raw)
                .map_err(|_| RatJsonError::from_code(ERR_INVALID_UTF8, n.start))?;
            return Ok(s.to_owned());
        }
        let buf = unescape_with(&self.doc.lib, raw)?;
        std::str::from_utf8(&buf)
            .map(str::to_owned)
            .map_err(|_| RatJsonError::from_code(ERR_INVALID_UTF8, n.start))
    }

    /// Format the subtree rooted at this node (`indent == 0` for compact JSON).
    pub fn format(&self, indent: u32) -> Result<OwnedBuf, RatJsonError> {
        self.doc.format(self.idx, indent)
    }

    /// Deserialize the JSON subtree rooted at this node via Serde.
    #[cfg(feature = "serde")]
    pub fn deserialize<T>(&self) -> Result<T, SerdeError>
    where
        T: serde::Deserialize<'data>,
    {
        self.doc.deserialize_node(self.idx)
    }

    /// Iterate over direct child nodes of an array or object.
    ///
    /// For objects, this yields alternating `TAG_KEY` and value nodes; prefer
    /// [`Self::entries`] for `(key, value)` pairs. Non-containers yield nothing.
    pub fn children(&self) -> NodeChildren<'doc, 'data> {
        let nodes = self.doc.nodes();
        let n = &nodes[self.idx];
        let (cur, end) = match n.tag {
            TAG_ARRAY_START | TAG_OBJECT_START => {
                let start = self.idx.saturating_add(1);
                let end = n.extra.min(nodes.len());
                (start, end)
            }
            _ => (0, 0),
        };
        NodeChildren {
            doc: self.doc,
            cur,
            end,
        }
    }

    /// Iterate over `(key, value)` pairs of an object node.
    pub fn entries(&self) -> ObjectEntries<'doc, 'data> {
        let is_obj = self.tag() == TAG_OBJECT_START;
        let inner = if is_obj {
            self.children()
        } else {
            NodeChildren {
                doc: self.doc,
                cur: 0,
                end: 0,
            }
        };
        ObjectEntries { inner }
    }
}

/// Iterator over direct child nodes of an array or object container.
pub struct NodeChildren<'doc, 'data> {
    doc: &'doc Document<'data>,
    cur: usize,
    end: usize,
}

impl<'doc, 'data> Iterator for NodeChildren<'doc, 'data> {
    type Item = NodeRef<'doc, 'data>;

    fn next(&mut self) -> Option<Self::Item> {
        let nodes = self.doc.nodes();
        if self.cur >= self.end || self.cur >= nodes.len() {
            return None;
        }
        let idx = self.cur;
        let n = &nodes[idx];
        let next_idx = match n.tag {
            TAG_ARRAY_START | TAG_OBJECT_START => {
                if n.extra >= idx {
                    n.extra.saturating_add(1)
                } else {
                    self.end
                }
            }
            _ => idx.saturating_add(1),
        };
        self.cur = next_idx.max(idx.saturating_add(1));
        Some(NodeRef { doc: self.doc, idx })
    }
}

/// Iterator over `(key, value)` node pairs of an object container.
pub struct ObjectEntries<'doc, 'data> {
    inner: NodeChildren<'doc, 'data>,
}

impl<'doc, 'data> Iterator for ObjectEntries<'doc, 'data> {
    type Item = (NodeRef<'doc, 'data>, NodeRef<'doc, 'data>);

    fn next(&mut self) -> Option<Self::Item> {
        let key = self.inner.next()?;
        let val = self.inner.next()?;
        Some((key, val))
    }
}

/// Owned byte buffer returned by `ratjson_unescape`, `ratjson_format`, or `ratjson_diff`.
pub struct OwnedBuf {
    lib: Arc<LibInner>,
    buf: NonNull<RatJsonBuf>,
    ptr: *const u8,
    len: usize,
}

// SAFETY: `OwnedBuf` uniquely owns an immutable heap buffer allocated by `libratjson.so`
// and frees it exactly once in `Drop::drop`.
unsafe impl Send for OwnedBuf {}
unsafe impl Sync for OwnedBuf {}

impl OwnedBuf {
    fn from_raw(lib: Arc<LibInner>, raw_buf: *mut RatJsonBuf) -> Result<Self, RatJsonError> {
        let Some(buf) = NonNull::new(raw_buf) else {
            return Err(RatJsonError::load(
                "libratjson returned a null output buffer with ERR_OK",
            ));
        };
        // SAFETY: `buf` is a live handle returned with `ERR_OK`.
        let (ptr, len) = unsafe { ((lib.buf_ptr)(buf.as_ptr()), (lib.buf_len)(buf.as_ptr())) };
        if len > 0 && ptr.is_null() {
            unsafe {
                (lib.buf_free)(buf.as_ptr());
            }
            return Err(RatJsonError::load(
                "libratjson returned a null buffer pointer with non-zero length",
            ));
        }
        Ok(Self { lib, buf, ptr, len })
    }

    pub fn as_bytes(&self) -> &[u8] {
        if self.len == 0 || self.ptr.is_null() {
            return &[];
        }
        // SAFETY: `self.ptr` is valid for `self.len` immutable bytes while `self` lives.
        unsafe { std::slice::from_raw_parts(self.ptr, self.len) }
    }

    pub fn as_str(&self) -> Result<&str, std::str::Utf8Error> {
        std::str::from_utf8(self.as_bytes())
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }
}

impl Deref for OwnedBuf {
    type Target = [u8];

    fn deref(&self) -> &Self::Target {
        self.as_bytes()
    }
}

impl AsRef<[u8]> for OwnedBuf {
    fn as_ref(&self) -> &[u8] {
        self.as_bytes()
    }
}

impl Drop for OwnedBuf {
    fn drop(&mut self) {
        // SAFETY: `self.buf` is uniquely owned by this `OwnedBuf` and freed once.
        unsafe {
            (self.lib.buf_free)(self.buf.as_ptr());
        }
    }
}
