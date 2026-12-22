#ifndef RATJSON_H
#define RATJSON_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/** Packed library version: 0x00MMmm (major.minor). */
#define RATJSON_VERSION 0x000400u

/** Tape node tag constants. */
#define RATJSON_TAG_NULL         0u
#define RATJSON_TAG_FALSE        1u
#define RATJSON_TAG_TRUE         2u
#define RATJSON_TAG_NUMBER       3u
#define RATJSON_TAG_STRING       4u
#define RATJSON_TAG_KEY          5u
#define RATJSON_TAG_ARRAY_START  6u
#define RATJSON_TAG_ARRAY_END    7u
#define RATJSON_TAG_OBJECT_START 8u
#define RATJSON_TAG_OBJECT_END   9u

/** Tape node flag constants. */
#define RATJSON_FLAG_HAS_ESCAPE  1u /**< Set on STRING/KEY nodes containing backslash escapes. */
#define RATJSON_FLAG_IS_FLOAT    1u /**< Set on NUMBER nodes with fraction or exponent. */

/** Error code constants. */
#define RATJSON_ERR_OK                0u
#define RATJSON_ERR_UNEXPECTED_EOF    1u
#define RATJSON_ERR_UNEXPECTED_BYTE   2u
#define RATJSON_ERR_TRAILING_DATA     3u
#define RATJSON_ERR_INVALID_UTF8      4u
#define RATJSON_ERR_INVALID_ESCAPE    5u
#define RATJSON_ERR_INVALID_SURROGATE 6u
#define RATJSON_ERR_CONTROL_CHAR      7u
#define RATJSON_ERR_INVALID_NUMBER    8u
#define RATJSON_ERR_INVALID_LITERAL   9u
#define RATJSON_ERR_DEPTH_LIMIT       10u
#define RATJSON_ERR_NODE_LIMIT        11u
#define RATJSON_ERR_INVALID_POINTER   12u
#define RATJSON_ERR_NULL_POINTER      13u
#define RATJSON_ERR_NOT_FOUND         14u
#define RATJSON_ERR_DUPLICATE_KEY     15u
#define RATJSON_ERR_INVALID_JSONPATH  16u

/** Option flag constants for `ratjson_*_with_options`. */
#define RATJSON_OPT_REJECT_DUPLICATE_KEYS 1u

/** Structural diff entry kind constants. */
#define RATJSON_DIFF_ADDED   1u
#define RATJSON_DIFF_REMOVED 2u
#define RATJSON_DIFF_CHANGED 3u

/**
 * Flat JSON tape node matching `json_core::TapeNode` layout (32 bytes on 64-bit targets).
 *
 * - `tag`: One of `RATJSON_TAG_*`.
 * - `flags`: `RATJSON_FLAG_HAS_ESCAPE` for STRING/KEY; `RATJSON_FLAG_IS_FLOAT` for NUMBER.
 * - `count`: Direct element/pair count for `ARRAY_START`/`OBJECT_START`; 0 otherwise.
 * - `start`, `end`: Byte span in the original input (`start <= end <= len`).
 *   For STRING/KEY, excludes surrounding double quotes.
 * - `extra`: Matching `*_END` index for `*_START`, matching `*_START` index for `*_END`; else 0.
 */
typedef struct RatJsonNode {
    uint8_t tag;
    uint8_t flags;
    uint16_t pad;
    uint32_t count;
    size_t start;
    size_t end;
    size_t extra;
} RatJsonNode;

/** Opaque handle owning a parsed JSON tape. */
typedef struct RatJsonDoc RatJsonDoc;

/** Opaque handle owning a heap-allocated byte buffer returned by the library. */
typedef struct RatJsonBuf RatJsonBuf;

/** Returns `RATJSON_VERSION` (0x000400). */
uint32_t ratjson_version(void);

/**
 * Validates RFC 8259 JSON without allocating a tape.
 *
 * Returns `RATJSON_ERR_OK` on valid input. On error, writes the offending byte offset
 * to `*out_err_offset` if non-NULL. Passing `data == NULL && len == 0` is treated as
 * empty input (`RATJSON_ERR_UNEXPECTED_EOF`); `data == NULL && len > 0` returns
 * `RATJSON_ERR_NULL_POINTER`.
 */
uint32_t ratjson_validate(const uint8_t *data, size_t len, size_t *out_err_offset);

/**
 * Parses RFC 8259 JSON into a flat tape handle.
 *
 * The caller retains ownership of `data` and must keep it alive (unchanged) while using
 * tape spans, querying pointers, or formatting from the returned document.
 * Free the returned handle with `ratjson_doc_free`. Returns NULL on error and writes
 * error details to `out_err_code` / `out_err_offset` if non-NULL.
 */
RatJsonDoc *ratjson_parse(
    const uint8_t *data,
    size_t len,
    uint32_t *out_err_code,
    size_t *out_err_offset
);

/** Frees a document handle. Passing NULL is a safe no-op. */
void ratjson_doc_free(RatJsonDoc *doc);

/** Returns the number of nodes in `doc`, or 0 if `doc` is NULL. */
size_t ratjson_doc_node_count(const RatJsonDoc *doc);

/** Returns the maximum nesting depth recorded in `doc`, or 0 if `doc` is NULL. */
size_t ratjson_doc_max_depth(const RatJsonDoc *doc);

/**
 * Returns a read-only pointer to the contiguous array of `RatJsonNode` entries in `doc`,
 * or NULL if `doc` is NULL. Valid until `ratjson_doc_free(doc)`.
 */
const RatJsonNode *ratjson_doc_nodes_ptr(const RatJsonDoc *doc);

/**
 * Resolves an RFC 6901 JSON Pointer against `doc` and `data`.
 *
 * Empty pointer (`pointer_len == 0`) selects root node index 0. Writes the matched tape
 * index to `*out_node_idx` and returns `RATJSON_ERR_OK`, or returns `RATJSON_ERR_NOT_FOUND`,
 * `RATJSON_ERR_INVALID_POINTER`, or `RATJSON_ERR_NULL_POINTER`.
 */
uint32_t ratjson_query_pointer(
    const RatJsonDoc *doc,
    const uint8_t *data,
    size_t len,
    const uint8_t *pointer,
    size_t pointer_len,
    size_t *out_node_idx
);

/**
 * Unescapes the inner bytes of a JSON string (excluding surrounding quotes) into a new buffer.
 *
 * Always sets `*out_buf = NULL` on error (when `out_buf` is non-NULL). Free the returned
 * buffer with `ratjson_buf_free`.
 */
uint32_t ratjson_unescape(const uint8_t *raw, size_t raw_len, RatJsonBuf **out_buf);

/**
 * Formats the subtree rooted at `node_idx` into a new buffer.
 *
 * If `indent == 0`, emits compact JSON; otherwise emits pretty-printed JSON with `indent`
 * spaces per nesting level. Returns `RATJSON_ERR_NOT_FOUND` if `node_idx` is out of bounds.
 * Always sets `*out_buf = NULL` on error (when `out_buf` is non-NULL).
 */
uint32_t ratjson_format(
    const RatJsonDoc *doc,
    const uint8_t *data,
    size_t len,
    size_t node_idx,
    uint32_t indent,
    RatJsonBuf **out_buf
);

/** Returns a read-only pointer to the buffer bytes, or NULL if `buf` is NULL. */
const uint8_t *ratjson_buf_ptr(const RatJsonBuf *buf);

/** Returns the buffer byte length, or 0 if `buf` is NULL. */
size_t ratjson_buf_len(const RatJsonBuf *buf);

/** Frees a buffer handle. Passing NULL is a safe no-op. */
void ratjson_buf_free(RatJsonBuf *buf);

/**
 * Validates RFC 8259 JSON with explicit depth/node limits and option flags.
 *
 * Passing `max_depth == 0` uses the library default max depth (`1024`).
 * Passing `max_nodes == 0` uses the library default max nodes (`67108864`).
 * `flags` is a bitmask of `RATJSON_OPT_*` (unknown bits are ignored).
 * On error, writes the offending byte offset to `*out_err_offset` if non-NULL.
 */
uint32_t ratjson_validate_with_options(
    const uint8_t *data,
    size_t len,
    size_t max_depth,
    size_t max_nodes,
    uint32_t flags,
    size_t *out_err_offset
);

/**
 * Parses RFC 8259 JSON into a flat tape handle with explicit depth/node limits and option flags.
 *
 * Passing `max_depth == 0` uses the library default max depth (`1024`).
 * Passing `max_nodes == 0` uses the library default max nodes (`67108864`).
 * `flags` is a bitmask of `RATJSON_OPT_*` (unknown bits are ignored).
 * The caller retains ownership of `data` and must keep it alive (unchanged) while using the
 * returned document. Free with `ratjson_doc_free`. Returns NULL on error and writes error details
 * to `out_err_code` / `out_err_offset` if non-NULL.
 */
RatJsonDoc *ratjson_parse_with_options(
    const uint8_t *data,
    size_t len,
    size_t max_depth,
    size_t max_nodes,
    uint32_t flags,
    uint32_t *out_err_code,
    size_t *out_err_offset
);

/**
 * Resolves `count` RFC 6901 JSON Pointers against `doc` and `data` in a single call.
 *
 * If `doc` is NULL, returns `RATJSON_ERR_NULL_POINTER`.
 * If `count == 0`, returns `RATJSON_ERR_OK` without dereferencing array arguments.
 * When `count > 0`, `ptrs`, `ptr_lens`, `out_indices`, `out_codes` must all be non-NULL.
 * Per entry: `ptr_lens[i] == 0` selects root (`""`); `ptr_lens[i] > 0 && ptrs[i] == NULL`
 * records `RATJSON_ERR_NULL_POINTER` in `out_codes[i]`. Returns `RATJSON_ERR_OK` when the batch
 * itself completes; inspect `out_codes[i]` for per-pointer results.
 */
uint32_t ratjson_query_many(
    const RatJsonDoc *doc,
    const uint8_t *data,
    size_t len,
    const uint8_t *const *ptrs,
    const size_t *ptr_lens,
    size_t count,
    size_t *out_indices,
    uint32_t *out_codes
);

/**
 * Computes the structural JSON diff between `a` and `b`.
 *
 * Always initializes `*out_is_equal = 0` and `*out_json_buf = NULL` when non-NULL.
 * If either `a` or `b` fails to parse, returns that parse error code.
 * On success, sets `*out_is_equal = 1` when structurally equal (else `0`), writes the compact
 * diff JSON array (`[]` or `[{"op":"add"|"remove"|"replace","path":"..."}]`) to `*out_json_buf`,
 * and returns `RATJSON_ERR_OK`. Free `*out_json_buf` with `ratjson_buf_free`.
 */
uint32_t ratjson_diff(
    const uint8_t *a,
    size_t a_len,
    const uint8_t *b,
    size_t b_len,
    uint32_t *out_is_equal,
    RatJsonBuf **out_json_buf
);

/**
 * Parses a strict RFC 8259 signed 64-bit integer from `raw` (`-0` yields `0`).
 *
 * Always initializes `*out_val = 0` when non-NULL. Returns `RATJSON_ERR_OK`,
 * `RATJSON_ERR_NULL_POINTER`, or `RATJSON_ERR_INVALID_NUMBER`.
 */
uint32_t ratjson_parse_i64(const uint8_t *raw, size_t raw_len, int64_t *out_val);

/**
 * Parses a strict RFC 8259 finite IEEE-754 binary64 float from `raw` (preserving `-0.0`).
 *
 * Always initializes `*out_val = 0.0` when non-NULL. Returns `RATJSON_ERR_OK`,
 * `RATJSON_ERR_NULL_POINTER`, or `RATJSON_ERR_INVALID_NUMBER` (including overflow to infinity).
 */
uint32_t ratjson_parse_f64(const uint8_t *raw, size_t raw_len, double *out_val);

/**
 * Evaluates a JSONPath expression against `doc` and `data`, returning tape node indices
 * in deterministic document order.
 *
 * Always initializes `*out_count = 0` on entry when `out_count` is non-NULL.
 * Returns `RATJSON_ERR_NULL_POINTER` if `doc` or `out_count` is NULL, `len > 0 && data == NULL`,
 * `expr_len > 0 && expr == NULL`, or `out_cap > 0 && out_indices == NULL`.
 * On success, writes the total match count to `*out_count`, copies `min(total, out_cap)`
 * indices into `out_indices` when `out_cap > 0`, and returns `RATJSON_ERR_OK`. Pass
 * `out_indices == NULL && out_cap == 0` to query the exact match count in a first pass.
 * Returns `RATJSON_ERR_INVALID_JSONPATH` on malformed expressions or `RATJSON_ERR_NODE_LIMIT`
 * if intermediate/result matches exceed the node cap.
 */
uint32_t ratjson_query_jsonpath(
    const RatJsonDoc *doc,
    const uint8_t *data,
    size_t len,
    const uint8_t *expr,
    size_t expr_len,
    size_t *out_indices,
    size_t out_cap,
    size_t *out_count
);

#ifdef __cplusplus
}
#endif

#endif /* RATJSON_H */
