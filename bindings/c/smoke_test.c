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

    /* 1. Version & NULL handle guards */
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

    p_doc_free(doc);
    CHECK(dlclose(handle) == 0);
    printf("c smoke test passed\n");
    return 0;
}
