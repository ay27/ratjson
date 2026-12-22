#include "ratjson.h"

#include <dlfcn.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

_Static_assert(sizeof(RatJsonNode) == 32, "RatJsonNode must be 32 bytes");
_Static_assert(offsetof(RatJsonNode, tag) == 0, "tag offset");
_Static_assert(offsetof(RatJsonNode, flags) == 1, "flags offset");
_Static_assert(offsetof(RatJsonNode, pad) == 2, "pad offset");
_Static_assert(offsetof(RatJsonNode, count) == 4, "count offset");
_Static_assert(offsetof(RatJsonNode, start) == 8, "start offset");
_Static_assert(offsetof(RatJsonNode, end) == 16, "end offset");
_Static_assert(offsetof(RatJsonNode, extra) == 24, "extra offset");

typedef uint32_t (*fn_version_t)(void);
typedef uint32_t (*fn_validate_t)(const uint8_t *, size_t, size_t *);
typedef RatJsonDoc *(*fn_parse_t)(const uint8_t *, size_t, uint32_t *, size_t *);
typedef void (*fn_doc_free_t)(RatJsonDoc *);
typedef size_t (*fn_doc_node_count_t)(const RatJsonDoc *);
typedef size_t (*fn_doc_max_depth_t)(const RatJsonDoc *);
typedef const RatJsonNode *(*fn_doc_nodes_ptr_t)(const RatJsonDoc *);
typedef uint32_t (*fn_query_pointer_t)(
    const RatJsonDoc *, const uint8_t *, size_t, const uint8_t *, size_t, size_t *);
typedef uint32_t (*fn_unescape_t)(const uint8_t *, size_t, RatJsonBuf **);
typedef uint32_t (*fn_format_t)(
    const RatJsonDoc *, const uint8_t *, size_t, size_t, uint32_t, RatJsonBuf **);
typedef const uint8_t *(*fn_buf_ptr_t)(const RatJsonBuf *);
typedef size_t (*fn_buf_len_t)(const RatJsonBuf *);
typedef void (*fn_buf_free_t)(RatJsonBuf *);
typedef uint32_t (*fn_validate_with_options_t)(
    const uint8_t *, size_t, size_t, size_t, uint32_t, size_t *);
typedef RatJsonDoc *(*fn_parse_with_options_t)(
    const uint8_t *, size_t, size_t, size_t, uint32_t, uint32_t *, size_t *);
typedef uint32_t (*fn_query_many_t)(
    const RatJsonDoc *,
    const uint8_t *,
    size_t,
    const uint8_t *const *,
    const size_t *,
    size_t,
    size_t *,
    uint32_t *);
typedef uint32_t (*fn_diff_t)(
    const uint8_t *, size_t, const uint8_t *, size_t, uint32_t *, RatJsonBuf **);
typedef uint32_t (*fn_parse_i64_t)(const uint8_t *, size_t, int64_t *);
typedef uint32_t (*fn_parse_f64_t)(const uint8_t *, size_t, double *);
typedef uint32_t (*fn_query_jsonpath_t)(
    const RatJsonDoc *,
    const uint8_t *,
    size_t,
    const uint8_t *,
    size_t,
    size_t *,
    size_t,
    size_t *);

static int buf_contains(const uint8_t *ptr, size_t len, const char *needle) {
    size_t nlen = strlen(needle);
    if (nlen == 0 || nlen > len) {
        return 0;
    }
    for (size_t i = 0; i + nlen <= len; i++) {
        if (memcmp(ptr + i, needle, nlen) == 0) {
            return 1;
        }
    }
    return 0;
}

static void check_cond(int cond, const char *msg, int line) {
    if (!cond) {
        fprintf(stderr, "FAIL line %d: %s\n", line, msg);
        exit(1);
    }
}

#define CHECK(cond) check_cond((cond) != 0, #cond, __LINE__)

static void *load_sym(void *handle, const char *name) {
    dlerror();
    void *sym = dlsym(handle, name);
    const char *err = dlerror();
    if (err != NULL || sym == NULL) {
        fprintf(stderr, "dlsym(%s) failed: %s\n", name, err ? err : "NULL");
        exit(1);
    }
    return sym;
}

#define BIND_SYM(handle, var, name)                \
    do {                                           \
        void *raw_sym_ = load_sym((handle), name); \
        memcpy(&(var), &raw_sym_, sizeof(var));    \
    } while (0)

int main(int argc, char **argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: %s <path-to-libratjson.so>\n", argv[0]);
        return 2;
    }

    void *handle = dlopen(argv[1], RTLD_NOW);
    if (!handle) {
        fprintf(stderr, "dlopen(%s) failed: %s\n", argv[1], dlerror());
        return 1;
    }

    fn_version_t p_version;
    fn_validate_t p_validate;
    fn_parse_t p_parse;
    fn_doc_free_t p_doc_free;
    fn_doc_node_count_t p_node_count;
    fn_doc_max_depth_t p_max_depth;
    fn_doc_nodes_ptr_t p_nodes_ptr;
    fn_query_pointer_t p_query_pointer;
    fn_unescape_t p_unescape;
    fn_format_t p_format;
    fn_buf_ptr_t p_buf_ptr;
    fn_buf_len_t p_buf_len;
    fn_buf_free_t p_buf_free;
    fn_validate_with_options_t p_validate_opts;
    fn_parse_with_options_t p_parse_opts;
    fn_query_many_t p_query_many;
    fn_diff_t p_diff;
    fn_parse_i64_t p_parse_i64;
    fn_parse_f64_t p_parse_f64;
    fn_query_jsonpath_t p_query_jsonpath;

    BIND_SYM(handle, p_version, "ratjson_version");
    BIND_SYM(handle, p_validate, "ratjson_validate");
    BIND_SYM(handle, p_parse, "ratjson_parse");
    BIND_SYM(handle, p_doc_free, "ratjson_doc_free");
    BIND_SYM(handle, p_node_count, "ratjson_doc_node_count");
    BIND_SYM(handle, p_max_depth, "ratjson_doc_max_depth");
    BIND_SYM(handle, p_nodes_ptr, "ratjson_doc_nodes_ptr");
    BIND_SYM(handle, p_query_pointer, "ratjson_query_pointer");
    BIND_SYM(handle, p_unescape, "ratjson_unescape");
    BIND_SYM(handle, p_format, "ratjson_format");
    BIND_SYM(handle, p_buf_ptr, "ratjson_buf_ptr");
    BIND_SYM(handle, p_buf_len, "ratjson_buf_len");
    BIND_SYM(handle, p_buf_free, "ratjson_buf_free");
    BIND_SYM(handle, p_validate_opts, "ratjson_validate_with_options");
    BIND_SYM(handle, p_parse_opts, "ratjson_parse_with_options");
    BIND_SYM(handle, p_query_many, "ratjson_query_many");
    BIND_SYM(handle, p_diff, "ratjson_diff");
    BIND_SYM(handle, p_parse_i64, "ratjson_parse_i64");
    BIND_SYM(handle, p_parse_f64, "ratjson_parse_f64");
    BIND_SYM(handle, p_query_jsonpath, "ratjson_query_jsonpath");

    /* 1. Version & NULL handle guards */
    CHECK(RATJSON_VERSION == 0x000400u);
    CHECK(p_version() == RATJSON_VERSION);
    CHECK(p_node_count(NULL) == 0);
    CHECK(p_max_depth(NULL) == 0);
    CHECK(p_nodes_ptr(NULL) == NULL);
    CHECK(p_buf_ptr(NULL) == NULL);
    CHECK(p_buf_len(NULL) == 0);
    p_doc_free(NULL);
    p_buf_free(NULL);

    /* 2. Validate valid/invalid/empty/null */
    const char *sample =
        "{\"a/b\":\"hi\\n\",\"c~d\":[1,2.5,true,false,null],\"msg\":\"ok\"}";
    const uint8_t *sample_bytes = (const uint8_t *)sample;
    size_t sample_len = strlen(sample);
    size_t err_off = 999;

    CHECK(p_validate(sample_bytes, sample_len, &err_off) == RATJSON_ERR_OK);
    CHECK(err_off == 0);

    const char *bad_json = "{\"x\":}";
    CHECK(p_validate((const uint8_t *)bad_json, strlen(bad_json), &err_off) != RATJSON_ERR_OK);
    CHECK(err_off == 5);

    CHECK(p_validate(NULL, 0, &err_off) == RATJSON_ERR_UNEXPECTED_EOF);
    CHECK(p_validate(NULL, 4, &err_off) == RATJSON_ERR_NULL_POINTER);

    /* 3. Parse invalid/null */
    uint32_t err_code = 0;
    err_off = 0;
    CHECK(p_parse(NULL, 4, &err_code, &err_off) == NULL);
    CHECK(err_code == RATJSON_ERR_NULL_POINTER);

    CHECK(p_parse(NULL, 0, &err_code, &err_off) == NULL);
    CHECK(err_code == RATJSON_ERR_UNEXPECTED_EOF);

    CHECK(p_parse((const uint8_t *)bad_json, strlen(bad_json), &err_code, &err_off) == NULL);
    CHECK(err_code != RATJSON_ERR_OK);
    CHECK(err_off == 5);

    /* 4. Parse valid & inspect tape */
    err_code = 99;
    err_off = 99;
    RatJsonDoc *doc = p_parse(sample_bytes, sample_len, &err_code, &err_off);
    CHECK(doc != NULL);
    CHECK(err_code == RATJSON_ERR_OK);
    CHECK(err_off == 0);

    size_t count = p_node_count(doc);
    size_t depth = p_max_depth(doc);
    const RatJsonNode *nodes = p_nodes_ptr(doc);
    CHECK(count > 5);
    CHECK(depth == 2);
    CHECK(nodes != NULL);
    CHECK(nodes[0].tag == RATJSON_TAG_OBJECT_START);
    CHECK(nodes[0].count == 3);
    CHECK(nodes[0].extra == count - 1);
    CHECK(nodes[count - 1].tag == RATJSON_TAG_OBJECT_END);
    CHECK(nodes[count - 1].extra == 0);

    /* 5. Query JSON Pointer (empty/NULL, ~1, ~0, array index, missing, invalid, NULL guards) */
    size_t idx = 999;
    CHECK(p_query_pointer(doc, sample_bytes, sample_len, NULL, 0, &idx) == RATJSON_ERR_OK);
    CHECK(idx == 0);

    const char *p_slash = "/a~1b";
    CHECK(p_query_pointer(
              doc, sample_bytes, sample_len, (const uint8_t *)p_slash, strlen(p_slash), &idx) ==
          RATJSON_ERR_OK);
    CHECK(nodes[idx].tag == RATJSON_TAG_STRING);
    CHECK((nodes[idx].flags & RATJSON_FLAG_HAS_ESCAPE) != 0);
    CHECK(nodes[idx].end - nodes[idx].start == 4);
    CHECK(memcmp(sample + nodes[idx].start, "hi\\n", 4) == 0);

    const char *p_tilde_num = "/c~0d/1";
    CHECK(p_query_pointer(
              doc,
              sample_bytes,
              sample_len,
              (const uint8_t *)p_tilde_num,
              strlen(p_tilde_num),
              &idx) == RATJSON_ERR_OK);
    CHECK(nodes[idx].tag == RATJSON_TAG_NUMBER);
    CHECK((nodes[idx].flags & RATJSON_FLAG_IS_FLOAT) != 0);
    CHECK(nodes[idx].end - nodes[idx].start == 3);
    CHECK(memcmp(sample + nodes[idx].start, "2.5", 3) == 0);

    const char *p_missing = "/nope";
    CHECK(p_query_pointer(
              doc, sample_bytes, sample_len, (const uint8_t *)p_missing, strlen(p_missing), &idx) ==
          RATJSON_ERR_NOT_FOUND);

    const char *p_invalid = "noslash";
    CHECK(p_query_pointer(
              doc, sample_bytes, sample_len, (const uint8_t *)p_invalid, strlen(p_invalid), &idx) ==
          RATJSON_ERR_INVALID_POINTER);

    CHECK(p_query_pointer(NULL, sample_bytes, sample_len, NULL, 0, &idx) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_pointer(doc, sample_bytes, sample_len, NULL, 0, NULL) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_pointer(doc, sample_bytes, sample_len, (const uint8_t *)p_slash, 5, &idx) ==
          RATJSON_ERR_OK);
    CHECK(p_query_pointer(doc, NULL, 3, NULL, 0, &idx) == RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_pointer(doc, sample_bytes, sample_len, NULL, 2, &idx) ==
          RATJSON_ERR_NULL_POINTER);

    /* 6. Unescape (plain, escapes, surrogate pair, invalid surrogate, NULL guards) */
    RatJsonBuf *buf = NULL;
    const char *esc = "a\\nb\\u0041\\uD83D\\uDE00";
    CHECK(p_unescape((const uint8_t *)esc, strlen(esc), &buf) == RATJSON_ERR_OK);
    CHECK(buf != NULL);
    const uint8_t expected_utf8[] = {
        'a', '\n', 'b', 'A', 0xF0, 0x9F, 0x98, 0x80
    };
    CHECK(p_buf_len(buf) == sizeof(expected_utf8));
    CHECK(memcmp(p_buf_ptr(buf), expected_utf8, sizeof(expected_utf8)) == 0);
    p_buf_free(buf);
    buf = NULL;

    const char *lone_high = "\\uD800";
    buf = (RatJsonBuf *)1;
    CHECK(p_unescape((const uint8_t *)lone_high, strlen(lone_high), &buf) ==
          RATJSON_ERR_INVALID_SURROGATE);
    CHECK(buf == NULL);

    CHECK(p_unescape(NULL, 0, &buf) == RATJSON_ERR_OK);
    CHECK(buf != NULL);
    CHECK(p_buf_len(buf) == 0);
    p_buf_free(buf);
    buf = NULL;

    CHECK(p_unescape(NULL, 2, &buf) == RATJSON_ERR_NULL_POINTER);
    CHECK(buf == NULL);
    CHECK(p_unescape((const uint8_t *)esc, strlen(esc), NULL) == RATJSON_ERR_NULL_POINTER);

    /* 7. Format (compact root, pretty root, child node, OOB, NULL guards) */
    CHECK(p_format(doc, sample_bytes, sample_len, 0, 0, &buf) == RATJSON_ERR_OK);
    CHECK(buf != NULL);
    CHECK(p_buf_len(buf) == sample_len);
    CHECK(memcmp(p_buf_ptr(buf), sample, sample_len) == 0);
    p_buf_free(buf);
    buf = NULL;

    CHECK(p_format(doc, sample_bytes, sample_len, 0, 2, &buf) == RATJSON_ERR_OK);
    CHECK(buf != NULL);
    CHECK(p_buf_len(buf) > sample_len);
    CHECK(memchr(p_buf_ptr(buf), '\n', p_buf_len(buf)) != NULL);
    p_buf_free(buf);
    buf = NULL;

    const char *p_arr = "/c~0d";
    CHECK(p_query_pointer(
              doc, sample_bytes, sample_len, (const uint8_t *)p_arr, strlen(p_arr), &idx) ==
          RATJSON_ERR_OK);
    CHECK(p_format(doc, sample_bytes, sample_len, idx, 0, &buf) == RATJSON_ERR_OK);
    CHECK(buf != NULL);
    const char *arr_expected = "[1,2.5,true,false,null]";
    CHECK(p_buf_len(buf) == strlen(arr_expected));
    CHECK(memcmp(p_buf_ptr(buf), arr_expected, strlen(arr_expected)) == 0);
    p_buf_free(buf);
    buf = NULL;

    buf = (RatJsonBuf *)1;
    CHECK(p_format(doc, sample_bytes, sample_len, count, 0, &buf) == RATJSON_ERR_NOT_FOUND);
    CHECK(buf == NULL);
    CHECK(p_format(NULL, sample_bytes, sample_len, 0, 0, &buf) == RATJSON_ERR_NULL_POINTER);
    CHECK(p_format(doc, sample_bytes, sample_len, 0, 0, NULL) == RATJSON_ERR_NULL_POINTER);
    CHECK(p_format(doc, NULL, 4, 0, 0, &buf) == RATJSON_ERR_NULL_POINTER);

    /* 8. Validate/parse with options (defaults, depth/node limits, duplicate keys, NULL guards) */
    const char *dup_esc = "{\"a\":1,\"\\u0061\":2}";
    const uint8_t *dup_esc_bytes = (const uint8_t *)dup_esc;
    size_t dup_esc_len = strlen(dup_esc);
    err_off = 999;
    CHECK(p_validate_opts(dup_esc_bytes, dup_esc_len, 0, 0, 0, &err_off) == RATJSON_ERR_OK);
    CHECK(err_off == 0);
    CHECK(p_validate_opts(
              dup_esc_bytes, dup_esc_len, 0, 0, RATJSON_OPT_REJECT_DUPLICATE_KEYS, &err_off) ==
          RATJSON_ERR_DUPLICATE_KEY);
    CHECK(err_off > 0 && err_off < dup_esc_len);

    const char *deep_arr = "[[1]]";
    CHECK(p_validate_opts((const uint8_t *)deep_arr, strlen(deep_arr), 1, 0, 0, &err_off) ==
          RATJSON_ERR_DEPTH_LIMIT);
    const char *three_nodes = "[1,2]";
    CHECK(p_validate_opts((const uint8_t *)three_nodes, strlen(three_nodes), 0, 2, 0, &err_off) ==
          RATJSON_ERR_NODE_LIMIT);
    CHECK(p_validate_opts(NULL, 4, 0, 0, 0, &err_off) == RATJSON_ERR_NULL_POINTER);
    CHECK(p_validate_opts(NULL, 0, 0, 0, 0, &err_off) == RATJSON_ERR_UNEXPECTED_EOF);

    err_code = 0;
    err_off = 0;
    CHECK(p_parse_opts(
              dup_esc_bytes,
              dup_esc_len,
              0,
              0,
              RATJSON_OPT_REJECT_DUPLICATE_KEYS,
              &err_code,
              &err_off) == NULL);
    CHECK(err_code == RATJSON_ERR_DUPLICATE_KEY);
    CHECK(err_off > 0 && err_off < dup_esc_len);

    RatJsonDoc *dup_ok = p_parse_opts(dup_esc_bytes, dup_esc_len, 0, 0, 0, &err_code, &err_off);
    CHECK(dup_ok != NULL);
    CHECK(err_code == RATJSON_ERR_OK);
    p_doc_free(dup_ok);

    CHECK(p_parse_opts(
              (const uint8_t *)deep_arr, strlen(deep_arr), 1, 0, 0, &err_code, &err_off) == NULL);
    CHECK(err_code == RATJSON_ERR_DEPTH_LIMIT);
    CHECK(p_parse_opts(
              (const uint8_t *)three_nodes, strlen(three_nodes), 0, 2, 0, &err_code, &err_off) ==
          NULL);
    CHECK(err_code == RATJSON_ERR_NODE_LIMIT);
    CHECK(p_parse_opts(NULL, 4, 0, 0, 0, &err_code, &err_off) == NULL);
    CHECK(err_code == RATJSON_ERR_NULL_POINTER);

    RatJsonDoc *opt_doc = p_parse_opts(
        sample_bytes, sample_len, 0, 0, RATJSON_OPT_REJECT_DUPLICATE_KEYS, &err_code, &err_off);
    CHECK(opt_doc != NULL);
    CHECK(err_code == RATJSON_ERR_OK);
    p_doc_free(opt_doc);

    /* 9. query_many (empty, hit/miss/invalid/null entry, NULL guards) */
    CHECK(p_query_many(doc, sample_bytes, sample_len, NULL, NULL, 0, NULL, NULL) == RATJSON_ERR_OK);
    const uint8_t *ptrs[6];
    size_t ptr_lens[6];
    size_t out_indices[6];
    uint32_t out_codes[6];
    ptrs[0] = NULL;
    ptr_lens[0] = 0;
    ptrs[1] = (const uint8_t *)p_slash;
    ptr_lens[1] = strlen(p_slash);
    ptrs[2] = (const uint8_t *)p_tilde_num;
    ptr_lens[2] = strlen(p_tilde_num);
    ptrs[3] = (const uint8_t *)p_missing;
    ptr_lens[3] = strlen(p_missing);
    ptrs[4] = (const uint8_t *)p_invalid;
    ptr_lens[4] = strlen(p_invalid);
    ptrs[5] = NULL;
    ptr_lens[5] = 2;

    CHECK(p_query_many(doc, sample_bytes, sample_len, ptrs, ptr_lens, 6, out_indices, out_codes) ==
          RATJSON_ERR_OK);
    CHECK(out_codes[0] == RATJSON_ERR_OK && out_indices[0] == 0);
    CHECK(out_codes[1] == RATJSON_ERR_OK && nodes[out_indices[1]].tag == RATJSON_TAG_STRING);
    CHECK(out_codes[2] == RATJSON_ERR_OK && nodes[out_indices[2]].tag == RATJSON_TAG_NUMBER);
    CHECK(out_codes[3] == RATJSON_ERR_NOT_FOUND);
    CHECK(out_codes[4] == RATJSON_ERR_INVALID_POINTER);
    CHECK(out_codes[5] == RATJSON_ERR_NULL_POINTER);

    CHECK(p_query_many(NULL, sample_bytes, sample_len, ptrs, ptr_lens, 0, out_indices, out_codes) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_many(doc, sample_bytes, sample_len, NULL, ptr_lens, 1, out_indices, out_codes) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_many(doc, sample_bytes, sample_len, ptrs, NULL, 1, out_indices, out_codes) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_many(doc, sample_bytes, sample_len, ptrs, ptr_lens, 1, NULL, out_codes) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_many(doc, sample_bytes, sample_len, ptrs, ptr_lens, 1, out_indices, NULL) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_query_many(doc, NULL, 4, ptrs, ptr_lens, 1, out_indices, out_codes) ==
          RATJSON_ERR_NULL_POINTER);

    /* 10. diff (equal, differences, parse error, NULL guards) */
    uint32_t is_eq = 99;
    const char *eq_a = "{\"b\":1,\"a\":2}";
    const char *eq_b = "{ \"a\": 2, \"b\": 1 }";
    buf = NULL;
    CHECK(p_diff(
              (const uint8_t *)eq_a,
              strlen(eq_a),
              (const uint8_t *)eq_b,
              strlen(eq_b),
              &is_eq,
              &buf) == RATJSON_ERR_OK);
    CHECK(is_eq == 1);
    CHECK(buf != NULL);
    CHECK(p_buf_len(buf) == 2 && memcmp(p_buf_ptr(buf), "[]", 2) == 0);
    p_buf_free(buf);
    buf = NULL;

    const char *diff_a = "{\"a\":1,\"b\":2,\"c\":3}";
    const char *diff_b = "{\"a\":1,\"b\":9,\"d\":4}";
    CHECK(p_diff(
              (const uint8_t *)diff_a,
              strlen(diff_a),
              (const uint8_t *)diff_b,
              strlen(diff_b),
              &is_eq,
              &buf) == RATJSON_ERR_OK);
    CHECK(is_eq == 0);
    CHECK(buf != NULL);
    CHECK(buf_contains(p_buf_ptr(buf), p_buf_len(buf), "\"op\":\"add\""));
    CHECK(buf_contains(p_buf_ptr(buf), p_buf_len(buf), "\"op\":\"remove\""));
    CHECK(buf_contains(p_buf_ptr(buf), p_buf_len(buf), "\"op\":\"replace\""));
    p_buf_free(buf);
    buf = NULL;

    is_eq = 1;
    buf = (RatJsonBuf *)1;
    CHECK(p_diff(
              (const uint8_t *)bad_json,
              strlen(bad_json),
              (const uint8_t *)eq_b,
              strlen(eq_b),
              &is_eq,
              &buf) != RATJSON_ERR_OK);
    CHECK(is_eq == 0 && buf == NULL);
    CHECK(p_diff((const uint8_t *)eq_a, strlen(eq_a), (const uint8_t *)eq_b, strlen(eq_b), NULL, &buf) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_diff((const uint8_t *)eq_a, strlen(eq_a), (const uint8_t *)eq_b, strlen(eq_b), &is_eq, NULL) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_diff(NULL, 3, (const uint8_t *)eq_b, strlen(eq_b), &is_eq, &buf) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(p_diff((const uint8_t *)eq_a, strlen(eq_a), NULL, 3, &is_eq, &buf) ==
          RATJSON_ERR_NULL_POINTER);

    /* 11. parse_i64 & parse_f64 */
    int64_t iv = 42;
    CHECK(p_parse_i64((const uint8_t *)"0", 1, &iv) == RATJSON_ERR_OK && iv == 0);
    CHECK(p_parse_i64((const uint8_t *)"-0", 2, &iv) == RATJSON_ERR_OK && iv == 0);
    const char *i64_max_s = "9223372036854775807";
    const char *i64_min_s = "-9223372036854775808";
    const char *i64_ovf_s = "9223372036854775808";
    CHECK(p_parse_i64((const uint8_t *)i64_max_s, strlen(i64_max_s), &iv) == RATJSON_ERR_OK &&
          iv == INT64_MAX);
    CHECK(p_parse_i64((const uint8_t *)i64_min_s, strlen(i64_min_s), &iv) == RATJSON_ERR_OK &&
          iv == INT64_MIN);
    iv = 99;
    CHECK(p_parse_i64((const uint8_t *)i64_ovf_s, strlen(i64_ovf_s), &iv) ==
          RATJSON_ERR_INVALID_NUMBER);
    CHECK(iv == 0);
    CHECK(p_parse_i64((const uint8_t *)"1.5", 3, &iv) == RATJSON_ERR_INVALID_NUMBER);
    CHECK(p_parse_i64((const uint8_t *)"01", 2, &iv) == RATJSON_ERR_INVALID_NUMBER);
    CHECK(p_parse_i64(NULL, 0, &iv) == RATJSON_ERR_INVALID_NUMBER);
    CHECK(p_parse_i64(NULL, 2, &iv) == RATJSON_ERR_NULL_POINTER);
    CHECK(p_parse_i64((const uint8_t *)"1", 1, NULL) == RATJSON_ERR_NULL_POINTER);

    double fv = 42.0;
    uint64_t fbits = 0;
    CHECK(p_parse_f64((const uint8_t *)"2.5", 3, &fv) == RATJSON_ERR_OK && fv == 2.5);
    CHECK(p_parse_f64((const uint8_t *)"-0.0", 4, &fv) == RATJSON_ERR_OK);
    memcpy(&fbits, &fv, sizeof(fbits));
    CHECK(fbits == 0x8000000000000000ULL);
    CHECK(p_parse_f64((const uint8_t *)"1e3", 3, &fv) == RATJSON_ERR_OK && fv == 1000.0);
    const char *min_sub = "5e-324";
    CHECK(p_parse_f64((const uint8_t *)min_sub, strlen(min_sub), &fv) == RATJSON_ERR_OK);
    memcpy(&fbits, &fv, sizeof(fbits));
    CHECK(fbits == 1ULL);
    fv = 99.0;
    CHECK(p_parse_f64((const uint8_t *)"1e309", 5, &fv) == RATJSON_ERR_INVALID_NUMBER);
    CHECK(fv == 0.0);
    CHECK(p_parse_f64((const uint8_t *)"NaN", 3, &fv) == RATJSON_ERR_INVALID_NUMBER);
    CHECK(p_parse_f64((const uint8_t *)".5", 2, &fv) == RATJSON_ERR_INVALID_NUMBER);
    CHECK(p_parse_f64(NULL, 0, &fv) == RATJSON_ERR_INVALID_NUMBER);
    CHECK(p_parse_f64(NULL, 2, &fv) == RATJSON_ERR_NULL_POINTER);
    CHECK(p_parse_f64((const uint8_t *)"1.0", 3, NULL) == RATJSON_ERR_NULL_POINTER);

    /* 12. query_jsonpath (2-pass, 1-pass, partial cap, recursive descent, negative/slice, errors, NULL guards) */
    const char *jp_doc_src =
        "{\"items\":[{\"id\":1,\"name\":\"alpha\"},{\"id\":2,\"name\":\"beta\"},{\"id\":3,\"name\":\"gamma\"},{\"id\":4,\"name\":\"delta\"}],\"extra\":{\"name\":\"omega\"}}";
    const uint8_t *jp_doc_bytes = (const uint8_t *)jp_doc_src;
    size_t jp_doc_len = strlen(jp_doc_src);
    RatJsonDoc *jp_doc = p_parse(jp_doc_bytes, jp_doc_len, &err_code, &err_off);
    CHECK(jp_doc != NULL && err_code == RATJSON_ERR_OK);
    const RatJsonNode *jp_nodes = p_nodes_ptr(jp_doc);
    CHECK(jp_nodes != NULL);

    const char *q_ids = "$.items[*].id";
    size_t jp_count = 99;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_ids, strlen(q_ids), NULL, 0, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 4);

    size_t jp_buf[8];
    memset(jp_buf, 0xAA, sizeof(jp_buf));
    size_t sentinel = jp_buf[7];
    jp_count = 0;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_ids, strlen(q_ids), jp_buf, 4, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 4);
    const char *exp_ids[4] = {"1", "2", "3", "4"};
    for (size_t k = 0; k < 4; k++) {
        const RatJsonNode *nd = &jp_nodes[jp_buf[k]];
        CHECK(nd->tag == RATJSON_TAG_NUMBER);
        CHECK(nd->end - nd->start == 1);
        CHECK(memcmp(jp_doc_src + nd->start, exp_ids[k], 1) == 0);
    }

    /* Partial output buffer still reports total match count and leaves tail untouched. */
    jp_buf[2] = sentinel;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_ids, strlen(q_ids), jp_buf, 2, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 4);
    CHECK(jp_buf[2] == sentinel);
    CHECK(memcmp(jp_doc_src + jp_nodes[jp_buf[0]].start, "1", 1) == 0);
    CHECK(memcmp(jp_doc_src + jp_nodes[jp_buf[1]].start, "2", 1) == 0);

    const char *q_names = "..name";
    /* Note: JSONPath requires leading '$', verify invalid without '$' first. */
    jp_count = 99;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_names, strlen(q_names), jp_buf, 8, &jp_count) ==
          RATJSON_ERR_INVALID_JSONPATH);
    CHECK(jp_count == 0);

    const char *q_desc_names = "$..name";
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_desc_names, strlen(q_desc_names), jp_buf, 8, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 5);
    const char *exp_names[5] = {"alpha", "beta", "gamma", "delta", "omega"};
    for (size_t k = 0; k < 5; k++) {
        const RatJsonNode *nd = &jp_nodes[jp_buf[k]];
        CHECK(nd->tag == RATJSON_TAG_STRING);
        CHECK(nd->end - nd->start == strlen(exp_names[k]));
        CHECK(memcmp(jp_doc_src + nd->start, exp_names[k], strlen(exp_names[k])) == 0);
    }

    const char *arr_src = "[10,20,30,40]";
    const uint8_t *arr_bytes = (const uint8_t *)arr_src;
    size_t arr_len = strlen(arr_src);
    RatJsonDoc *arr_doc = p_parse(arr_bytes, arr_len, &err_code, &err_off);
    CHECK(arr_doc != NULL && err_code == RATJSON_ERR_OK);
    const RatJsonNode *arr_nodes = p_nodes_ptr(arr_doc);
    CHECK(arr_nodes != NULL);

    const char *q_neg = "$[-1]";
    CHECK(p_query_jsonpath(
              arr_doc, arr_bytes, arr_len, (const uint8_t *)q_neg, strlen(q_neg), jp_buf, 4, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 1);
    CHECK(arr_nodes[jp_buf[0]].tag == RATJSON_TAG_NUMBER);
    CHECK(arr_nodes[jp_buf[0]].end - arr_nodes[jp_buf[0]].start == 2);
    CHECK(memcmp(arr_src + arr_nodes[jp_buf[0]].start, "40", 2) == 0);

    const char *q_slice = "$[1:3]";
    CHECK(p_query_jsonpath(
              arr_doc, arr_bytes, arr_len, (const uint8_t *)q_slice, strlen(q_slice), jp_buf, 4, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 2);
    CHECK(arr_nodes[jp_buf[0]].end - arr_nodes[jp_buf[0]].start == 2);
    CHECK(memcmp(arr_src + arr_nodes[jp_buf[0]].start, "20", 2) == 0);
    CHECK(arr_nodes[jp_buf[1]].end - arr_nodes[jp_buf[1]].start == 2);
    CHECK(memcmp(arr_src + arr_nodes[jp_buf[1]].start, "30", 2) == 0);

    const char *q_miss = "$.missing";
    jp_buf[0] = sentinel;
    jp_count = 99;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_miss, strlen(q_miss), jp_buf, 4, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 0);
    CHECK(jp_buf[0] == sentinel);

    /* Invalid JSONPath expressions */
    jp_count = 99;
    CHECK(p_query_jsonpath(jp_doc, jp_doc_bytes, jp_doc_len, NULL, 0, jp_buf, 4, &jp_count) ==
          RATJSON_ERR_INVALID_JSONPATH);
    CHECK(jp_count == 0);

    const char *q_bad = "$[?(@.id)]";
    jp_count = 99;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_bad, strlen(q_bad), jp_buf, 4, &jp_count) ==
          RATJSON_ERR_INVALID_JSONPATH);
    CHECK(jp_count == 0);

    /* NULL guards */
    jp_count = 99;
    CHECK(p_query_jsonpath(
              NULL, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_ids, strlen(q_ids), jp_buf, 4, &jp_count) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(jp_count == 0);
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_ids, strlen(q_ids), jp_buf, 4, NULL) ==
          RATJSON_ERR_NULL_POINTER);
    jp_count = 99;
    CHECK(p_query_jsonpath(
              jp_doc, NULL, 4, (const uint8_t *)q_ids, strlen(q_ids), jp_buf, 4, &jp_count) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(jp_count == 0);
    jp_count = 99;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, NULL, 3, jp_buf, 4, &jp_count) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(jp_count == 0);
    jp_count = 99;
    CHECK(p_query_jsonpath(
              jp_doc, jp_doc_bytes, jp_doc_len, (const uint8_t *)q_ids, strlen(q_ids), NULL, 2, &jp_count) ==
          RATJSON_ERR_NULL_POINTER);
    CHECK(jp_count == 0);

    /* Empty data slice with root selector '$' */
    CHECK(p_query_jsonpath(arr_doc, NULL, 0, (const uint8_t *)"$", 1, jp_buf, 1, &jp_count) ==
          RATJSON_ERR_OK);
    CHECK(jp_count == 1 && jp_buf[0] == 0);

    p_doc_free(arr_doc);
    p_doc_free(jp_doc);

    p_doc_free(doc);
    CHECK(dlclose(handle) == 0);
    printf("c smoke test passed\n");
    return 0;
}
