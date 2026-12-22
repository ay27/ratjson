/*
 * Optional CPython C-API extension for ratjson (v0.4.0 / RATJSON_VERSION 0x000400).
 *
 * Loads libratjson.so dynamically via dlopen/dlsym and builds PyObject trees
 * directly from the flat RatJsonNode tape using an explicit stack (inline for
 * depth <= 64, heap-grown for deeper documents; no C recursion).
 *
 * For zero-build usage, prefer the stdlib ctypes package in bindings/python/ratjson/.
 */

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <dlfcn.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "ratjson.h"

#define RATJSON_C_EXT_VERSION "0.4.0"
#define RATJSON_INLINE_STACK_CAP 64

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(RATJSON_VERSION == 0x000400u, "ratjson.h must expose RATJSON_VERSION 0x000400");
#endif

typedef uint32_t (*fn_version_t)(void);
typedef uint32_t (*fn_validate_t)(const uint8_t *, size_t, size_t *);
typedef RatJsonDoc *(*fn_parse_t)(const uint8_t *, size_t, uint32_t *, size_t *);
typedef void (*fn_doc_free_t)(RatJsonDoc *);
typedef size_t (*fn_doc_node_count_t)(const RatJsonDoc *);
typedef const RatJsonNode *(*fn_doc_nodes_ptr_t)(const RatJsonDoc *);
typedef uint32_t (*fn_query_pointer_t)(
    const RatJsonDoc *, const uint8_t *, size_t, const uint8_t *, size_t, size_t *);
typedef uint32_t (*fn_unescape_t)(const uint8_t *, size_t, RatJsonBuf **);
typedef uint32_t (*fn_format_t)(
    const RatJsonDoc *, const uint8_t *, size_t, size_t, uint32_t, RatJsonBuf **);
typedef const uint8_t *(*fn_buf_ptr_t)(const RatJsonBuf *);
typedef size_t (*fn_buf_len_t)(const RatJsonBuf *);
typedef void (*fn_buf_free_t)(RatJsonBuf *);

typedef struct {
    void *handle;
    fn_version_t version;
    fn_validate_t validate;
    fn_parse_t parse;
    fn_doc_free_t doc_free;
    fn_doc_node_count_t doc_node_count;
    fn_doc_nodes_ptr_t doc_nodes_ptr;
    fn_query_pointer_t query_pointer;
    fn_unescape_t unescape;
    fn_format_t format;
    fn_buf_ptr_t buf_ptr;
    fn_buf_len_t buf_len;
    fn_buf_free_t buf_free;
} RatJsonApi;

static RatJsonApi g_api;
static int g_loaded = 0;
static char *g_loaded_path = NULL;

static void *load_sym(void *handle, const char *name) {
    dlerror();
    void *sym = dlsym(handle, name);
    const char *err = dlerror();
    if (err != NULL || sym == NULL) {
        PyErr_Format(PyExc_RuntimeError, "dlsym(%s) failed: %s", name, err ? err : "null symbol");
        return NULL;
    }
    return sym;
}

static int paths_equivalent(const char *a, const char *b) {
    if (strcmp(a, b) == 0) {
        return 1;
    }
    char *ra = realpath(a, NULL);
    char *rb = realpath(b, NULL);
    int same = (ra != NULL && rb != NULL && strcmp(ra, rb) == 0);
    free(ra);
    free(rb);
    return same;
}

static int load_library_from_path(const char *path) {
    if (g_loaded) {
        if (g_loaded_path != NULL && paths_equivalent(g_loaded_path, path)) {
            return 0;
        }
        PyErr_Format(
            PyExc_RuntimeError,
            "libratjson already loaded from %s; cannot load %s",
            g_loaded_path ? g_loaded_path : "<unknown>",
            path);
        return -1;
    }
    size_t path_len = strlen(path);
    char *path_copy = (char *)malloc(path_len + 1);
    if (path_copy == NULL) {
        PyErr_NoMemory();
        return -1;
    }
    memcpy(path_copy, path, path_len + 1);

    void *h = dlopen(path, RTLD_NOW);
    if (h == NULL) {
        free(path_copy);
        PyErr_Format(PyExc_OSError, "dlopen(%s) failed: %s", path, dlerror());
        return -1;
    }
    memset(&g_api, 0, sizeof(g_api));
    g_api.handle = h;

#define LOAD(field, name, ty)                                \
    do {                                                     \
        void *s_ = load_sym(h, name);                        \
        if (s_ == NULL) {                                    \
            free(path_copy);                                 \
            dlclose(h);                                      \
            memset(&g_api, 0, sizeof(g_api));                \
            return -1;                                       \
        }                                                    \
        g_api.field = (ty)s_;                                \
    } while (0)

    LOAD(version, "ratjson_version", fn_version_t);
    LOAD(validate, "ratjson_validate", fn_validate_t);
    LOAD(parse, "ratjson_parse", fn_parse_t);
    LOAD(doc_free, "ratjson_doc_free", fn_doc_free_t);
    LOAD(doc_node_count, "ratjson_doc_node_count", fn_doc_node_count_t);
    LOAD(doc_nodes_ptr, "ratjson_doc_nodes_ptr", fn_doc_nodes_ptr_t);
    LOAD(query_pointer, "ratjson_query_pointer", fn_query_pointer_t);
    LOAD(unescape, "ratjson_unescape", fn_unescape_t);
    LOAD(format, "ratjson_format", fn_format_t);
    LOAD(buf_ptr, "ratjson_buf_ptr", fn_buf_ptr_t);
    LOAD(buf_len, "ratjson_buf_len", fn_buf_len_t);
    LOAD(buf_free, "ratjson_buf_free", fn_buf_free_t);
#undef LOAD

    g_loaded_path = path_copy;
    g_loaded = 1;
    return 0;
}

static int ensure_loaded(void) {
    if (g_loaded) {
        return 0;
    }
    const char *path = getenv("RATJSON_LIB");
    if (path == NULL || path[0] == '\0') {
        path = "libratjson.so";
    }
    return load_library_from_path(path);
}

typedef struct {
    int is_object;
    Py_ssize_t list_idx;
    Py_ssize_t list_cap;
    PyObject *container;
    PyObject *pending_key;
} Frame;

static inline PyObject *new_ref_immortal_safe(PyObject *obj) {
    Py_INCREF(obj);
    return obj;
}

static inline PyObject *new_dict_presized(uint32_t count, size_t remaining_nodes) {
#if !defined(Py_LIMITED_API) && PY_VERSION_HEX >= 0x03060000
    if (count > 0 && (size_t)count <= remaining_nodes / 2 &&
        remaining_nodes / 2 <= (size_t)PY_SSIZE_T_MAX) {
        return _PyDict_NewPresized((Py_ssize_t)count);
    }
#else
    (void)count;
    (void)remaining_nodes;
#endif
    return PyDict_New();
}

static inline PyObject *new_list_presized(
    uint32_t count, size_t remaining_nodes, Py_ssize_t *out_cap) {
    if (count > 0 && (size_t)count <= remaining_nodes &&
        remaining_nodes <= (size_t)PY_SSIZE_T_MAX) {
        Py_ssize_t cap = (Py_ssize_t)count;
        PyObject *list = PyList_New(cap);
        if (list == NULL) {
            return NULL;
        }
        *out_cap = cap;
        return list;
    }
    *out_cap = 0;
    return PyList_New(0);
}

static PyObject *decode_string_node(
    const uint8_t *data, size_t data_len, const RatJsonNode *node) {
    if (node->start > node->end || node->end > data_len) {
        PyErr_Format(
            PyExc_ValueError,
            "ratjson invalid string span [%zu, %zu) for input length %zu",
            node->start,
            node->end,
            data_len);
        return NULL;
    }
    size_t raw_len = node->end - node->start;
    if (raw_len == 0) {
        return PyUnicode_FromStringAndSize("", 0);
    }
    const uint8_t *raw = data + node->start;
    if ((node->flags & RATJSON_FLAG_HAS_ESCAPE) == 0) {
        return PyUnicode_FromStringAndSize((const char *)raw, (Py_ssize_t)raw_len);
    }
    RatJsonBuf *buf = NULL;
    uint32_t err = g_api.unescape(raw, raw_len, &buf);
    if (err != RATJSON_ERR_OK || buf == NULL) {
        if (buf != NULL) {
            g_api.buf_free(buf);
        }
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu", err, node->start);
        return NULL;
    }
    size_t out_len = g_api.buf_len(buf);
    const uint8_t *out_ptr = g_api.buf_ptr(buf);
    PyObject *obj = PyUnicode_FromStringAndSize(
        out_len ? (const char *)out_ptr : "", (Py_ssize_t)out_len);
    g_api.buf_free(buf);
    return obj;
}

static PyObject *decode_number_node(
    const uint8_t *data, size_t data_len, const RatJsonNode *node) {
    if (node->start > node->end || node->end > data_len) {
        PyErr_Format(
            PyExc_ValueError,
            "ratjson invalid number span [%zu, %zu) for input length %zu",
            node->start,
            node->end,
            data_len);
        return NULL;
    }
    size_t n = node->end - node->start;
    if (n == 0) {
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu",
                     RATJSON_ERR_INVALID_NUMBER, node->start);
        return NULL;
    }
    const uint8_t *p = data + node->start;

    if ((node->flags & RATJSON_FLAG_IS_FLOAT) == 0) {
        int neg = 0;
        size_t pos = 0;
        if (p[0] == '-') {
            neg = 1;
            pos = 1;
        }
        size_t digits = n - pos;
        if (digits >= 1 && digits <= 18 && !(digits > 1 && p[pos] == '0')) {
            int64_t acc = 0;
            int ok = 1;
            for (size_t i = pos; i < n; i++) {
                uint8_t c = p[i];
                if (c < '0' || c > '9') {
                    ok = 0;
                    break;
                }
                acc = acc * 10 + (int64_t)(c - '0');
            }
            if (ok) {
                return PyLong_FromLongLong(neg ? -acc : acc);
            }
        }
    }

    char stack_buf[64];
    char *tmp = (n < sizeof(stack_buf)) ? stack_buf : (char *)malloc(n + 1);
    if (tmp == NULL) {
        return PyErr_NoMemory();
    }
    memcpy(tmp, p, n);
    tmp[n] = '\0';

    PyObject *obj = NULL;
    if (node->flags & RATJSON_FLAG_IS_FLOAT) {
        double v = PyOS_string_to_double(tmp, NULL, NULL);
        if (v == -1.0 && PyErr_Occurred()) {
            obj = NULL;
        } else {
            obj = PyFloat_FromDouble(v);
        }
    } else {
        obj = PyLong_FromString(tmp, NULL, 10);
    }
    if (tmp != stack_buf) {
        free(tmp);
    }
    return obj;
}

static PyObject *build_subtree(
    const RatJsonNode *nodes,
    size_t node_count,
    const uint8_t *data,
    size_t data_len,
    size_t start_idx) {
    if (start_idx >= node_count) {
        PyErr_SetString(PyExc_IndexError, "node index out of range");
        return NULL;
    }

    Frame stack_inline[RATJSON_INLINE_STACK_CAP];
    Frame *stack = stack_inline;
    size_t cap = RATJSON_INLINE_STACK_CAP;
    size_t depth = 0;
    size_t idx = start_idx;
    PyObject *result = NULL;

    for (;;) {
        if (idx >= node_count) {
            PyErr_SetString(PyExc_ValueError, "ratjson truncated tape");
            goto fail;
        }
        const RatJsonNode *node = &nodes[idx];
        PyObject *val = NULL;

        switch (node->tag) {
        case RATJSON_TAG_OBJECT_START:
        case RATJSON_TAG_ARRAY_START: {
            if (depth == cap) {
                if (cap > SIZE_MAX / 2 / sizeof(Frame)) {
                    PyErr_NoMemory();
                    goto fail;
                }
                size_t new_cap = cap * 2;
                Frame *grown;
                if (stack == stack_inline) {
                    grown = (Frame *)malloc(new_cap * sizeof(Frame));
                    if (grown != NULL) {
                        memcpy(grown, stack_inline, depth * sizeof(Frame));
                    }
                } else {
                    grown = (Frame *)realloc(stack, new_cap * sizeof(Frame));
                }
                if (grown == NULL) {
                    PyErr_NoMemory();
                    goto fail;
                }
                stack = grown;
                cap = new_cap;
            }
            size_t remaining = node_count - idx - 1;
            int is_obj = (node->tag == RATJSON_TAG_OBJECT_START);
            Py_ssize_t list_cap = 0;
            PyObject *c = is_obj
                ? new_dict_presized(node->count, remaining)
                : new_list_presized(node->count, remaining, &list_cap);
            if (c == NULL) {
                goto fail;
            }
            stack[depth].is_object = is_obj;
            stack[depth].list_idx = 0;
            stack[depth].list_cap = list_cap;
            stack[depth].container = c;
            stack[depth].pending_key = NULL;
            depth++;
            idx++;
            continue;
        }
        case RATJSON_TAG_KEY:
            if (depth == 0 || !stack[depth - 1].is_object) {
                PyErr_SetString(PyExc_ValueError, "unexpected object key token");
                goto fail;
            }
            Py_XDECREF(stack[depth - 1].pending_key);
            stack[depth - 1].pending_key = NULL;
            stack[depth - 1].pending_key = decode_string_node(data, data_len, node);
            if (stack[depth - 1].pending_key == NULL) {
                goto fail;
            }
            idx++;
            continue;
        case RATJSON_TAG_OBJECT_END:
        case RATJSON_TAG_ARRAY_END: {
            int want_obj = (node->tag == RATJSON_TAG_OBJECT_END);
            if (depth == 0 || stack[depth - 1].is_object != want_obj) {
                PyErr_SetString(PyExc_ValueError, "unexpected or mismatched container end token");
                goto fail;
            }
            depth--;
            Frame *closed = &stack[depth];
            val = closed->container;
            Py_XDECREF(closed->pending_key);
            closed->container = NULL;
            closed->pending_key = NULL;
            if (!closed->is_object && closed->list_idx < closed->list_cap) {
                /* Shrink safely if an untrusted tape emitted fewer items than node->count. */
                PyObject *exact = PyList_New(closed->list_idx);
                if (exact == NULL) {
                    Py_DECREF(val);
                    goto fail;
                }
                for (Py_ssize_t k = 0; k < closed->list_idx; k++) {
                    PyObject *item = PyList_GET_ITEM(val, k);
                    PyList_SET_ITEM(exact, k, item);
                    PyList_SET_ITEM(val, k, NULL);
                }
                Py_DECREF(val);
                val = exact;
            }
            break;
        }
        case RATJSON_TAG_STRING:
            val = decode_string_node(data, data_len, node);
            break;
        case RATJSON_TAG_NUMBER:
            val = decode_number_node(data, data_len, node);
            break;
        case RATJSON_TAG_TRUE:
            val = new_ref_immortal_safe(Py_True);
            break;
        case RATJSON_TAG_FALSE:
            val = new_ref_immortal_safe(Py_False);
            break;
        case RATJSON_TAG_NULL:
            val = new_ref_immortal_safe(Py_None);
            break;
        default:
            PyErr_Format(PyExc_ValueError, "unknown tape tag %u", node->tag);
            goto fail;
        }

        if (val == NULL) {
            goto fail;
        }
        if (depth == 0) {
            result = val;
            break;
        }
        Frame *parent = &stack[depth - 1];
        if (parent->is_object) {
            if (parent->pending_key == NULL) {
                Py_DECREF(val);
                PyErr_SetString(PyExc_ValueError, "missing object key before value");
                goto fail;
            }
            int rc = PyDict_SetItem(parent->container, parent->pending_key, val);
            Py_DECREF(parent->pending_key);
            parent->pending_key = NULL;
            Py_DECREF(val);
            if (rc != 0) {
                goto fail;
            }
        } else if (parent->list_idx < parent->list_cap) {
            PyList_SET_ITEM(parent->container, parent->list_idx++, val);
        } else {
            int rc = PyList_Append(parent->container, val);
            Py_DECREF(val);
            if (rc != 0) {
                goto fail;
            }
            parent->list_idx++;
        }
        idx++;
    }

    if (stack != stack_inline) {
        free(stack);
    }
    return result;

fail:
    while (depth > 0) {
        depth--;
        Py_XDECREF(stack[depth].pending_key);
        Py_XDECREF(stack[depth].container);
    }
    if (stack != stack_inline) {
        free(stack);
    }
    return NULL;
}

static PyObject *py_load_library(PyObject *self, PyObject *arg) {
    (void)self;
    PyObject *path_bytes = NULL;
    if (!PyUnicode_FSConverter(arg, &path_bytes)) {
        return NULL;
    }
    char *cpath = NULL;
    Py_ssize_t clen = 0;
    if (PyBytes_AsStringAndSize(path_bytes, &cpath, &clen) != 0) {
        Py_DECREF(path_bytes);
        return NULL;
    }
    if (clen == 0) {
        Py_DECREF(path_bytes);
        PyErr_SetString(PyExc_ValueError, "library path must not be empty");
        return NULL;
    }
    if (memchr(cpath, '\0', (size_t)clen) != NULL) {
        Py_DECREF(path_bytes);
        PyErr_SetString(PyExc_ValueError, "library path must not contain null bytes");
        return NULL;
    }
    int rc = load_library_from_path(cpath);
    Py_DECREF(path_bytes);
    if (rc != 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}

static PyObject *py_version(PyObject *self, PyObject *args) {
    (void)self;
    (void)args;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    return PyLong_FromUnsignedLong(g_api.version());
}

static PyObject *py_validate(PyObject *self, PyObject *arg) {
    (void)self;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    size_t offset = 0;
    if (PyBytes_CheckExact(arg)) {
        Py_ssize_t len = PyBytes_GET_SIZE(arg);
        const uint8_t *ptr = len > 0 ? (const uint8_t *)PyBytes_AS_STRING(arg) : NULL;
        uint32_t err = g_api.validate(ptr, (size_t)len, &offset);
        return PyBool_FromLong(err == RATJSON_ERR_OK);
    }
    Py_buffer view;
    if (PyObject_GetBuffer(arg, &view, PyBUF_SIMPLE) != 0) {
        return NULL;
    }
    const uint8_t *ptr = view.len > 0 ? (const uint8_t *)view.buf : NULL;
    uint32_t err = g_api.validate(ptr, (size_t)view.len, &offset);
    PyBuffer_Release(&view);
    return PyBool_FromLong(err == RATJSON_ERR_OK);
}

static PyObject *py_loads(PyObject *self, PyObject *arg) {
    (void)self;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    const uint8_t *ptr = NULL;
    size_t len = 0;
    Py_buffer view;
    int has_view = 0;

    if (PyBytes_CheckExact(arg)) {
        Py_ssize_t slen = PyBytes_GET_SIZE(arg);
        len = (size_t)slen;
        ptr = len > 0 ? (const uint8_t *)PyBytes_AS_STRING(arg) : NULL;
    } else {
        if (PyObject_GetBuffer(arg, &view, PyBUF_SIMPLE) != 0) {
            return NULL;
        }
        has_view = 1;
        len = (size_t)view.len;
        ptr = len > 0 ? (const uint8_t *)view.buf : NULL;
    }

    uint32_t err = 0;
    size_t offset = 0;
    RatJsonDoc *doc = g_api.parse(ptr, len, &err, &offset);
    if (doc == NULL) {
        if (has_view) {
            PyBuffer_Release(&view);
        }
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu", err, offset);
        return NULL;
    }
    PyObject *out = build_subtree(
        g_api.doc_nodes_ptr(doc),
        g_api.doc_node_count(doc),
        ptr,
        len,
        0);
    g_api.doc_free(doc);
    if (has_view) {
        PyBuffer_Release(&view);
    }
    return out;
}

static PyObject *py_get(PyObject *self, PyObject *args) {
    Py_buffer view;
    const char *pointer = NULL;
    Py_ssize_t pointer_len = 0;
    (void)self;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    if (!PyArg_ParseTuple(args, "y*s#", &view, &pointer, &pointer_len)) {
        return NULL;
    }
    uint32_t err = 0;
    size_t offset = 0;
    size_t len = (size_t)view.len;
    const uint8_t *ptr = len > 0 ? (const uint8_t *)view.buf : NULL;
    RatJsonDoc *doc = g_api.parse(ptr, len, &err, &offset);
    if (doc == NULL) {
        PyBuffer_Release(&view);
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu", err, offset);
        return NULL;
    }
    size_t idx = 0;
    err = g_api.query_pointer(
        doc,
        ptr,
        len,
        pointer_len > 0 ? (const uint8_t *)pointer : NULL,
        (size_t)pointer_len,
        &idx);
    if (err != RATJSON_ERR_OK) {
        g_api.doc_free(doc);
        PyBuffer_Release(&view);
        PyErr_Format(PyExc_ValueError, "ratjson query error %u", err);
        return NULL;
    }
    PyObject *out = build_subtree(
        g_api.doc_nodes_ptr(doc),
        g_api.doc_node_count(doc),
        ptr,
        len,
        idx);
    g_api.doc_free(doc);
    PyBuffer_Release(&view);
    return out;
}

static PyObject *py_fmt(PyObject *self, PyObject *args) {
    Py_buffer view;
    unsigned int indent = 0;
    (void)self;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    if (!PyArg_ParseTuple(args, "y*|I", &view, &indent)) {
        return NULL;
    }
    uint32_t err = 0;
    size_t offset = 0;
    size_t len = (size_t)view.len;
    const uint8_t *ptr = len > 0 ? (const uint8_t *)view.buf : NULL;
    RatJsonDoc *doc = g_api.parse(ptr, len, &err, &offset);
    if (doc == NULL) {
        PyBuffer_Release(&view);
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu", err, offset);
        return NULL;
    }
    RatJsonBuf *buf = NULL;
    err = g_api.format(doc, ptr, len, 0, (uint32_t)indent, &buf);
    g_api.doc_free(doc);
    PyBuffer_Release(&view);
    if (err != RATJSON_ERR_OK || buf == NULL) {
        if (buf != NULL) {
            g_api.buf_free(buf);
        }
        PyErr_Format(PyExc_ValueError, "ratjson format error %u", err);
        return NULL;
    }
    size_t out_len = g_api.buf_len(buf);
    const uint8_t *out_ptr = g_api.buf_ptr(buf);
    PyObject *out = PyBytes_FromStringAndSize(
        out_len ? (const char *)out_ptr : "", (Py_ssize_t)out_len);
    g_api.buf_free(buf);
    return out;
}

static PyMethodDef RatJsonMethods[] = {
    {"load_library", py_load_library, METH_O, "Explicitly load libratjson.so from the given path."},
    {"version", py_version, METH_NOARGS, "Return libratjson ABI version."},
    {"validate", py_validate, METH_O, "Validate a UTF-8 JSON bytes-like object."},
    {"loads", py_loads, METH_O, "Parse JSON bytes directly into Python objects."},
    {"get", py_get, METH_VARARGS, "Query an RFC 6901 JSON Pointer and materialize only that subtree."},
    {"fmt", py_fmt, METH_VARARGS, "Reformat JSON bytes with optional indent."},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef ratjson_c_module = {
    PyModuleDef_HEAD_INIT,
    "_ratjson_c",
    "Optional CPython C-API extension for libratjson.so (v0.4.0).",
    -1,
    RatJsonMethods,
    NULL,
    NULL,
    NULL,
    NULL,
};

PyMODINIT_FUNC PyInit__ratjson_c(void) {
    PyObject *m = PyModule_Create(&ratjson_c_module);
    if (m == NULL) {
        return NULL;
    }
    if (PyModule_AddStringConstant(m, "__version__", RATJSON_C_EXT_VERSION) != 0) {
        Py_DECREF(m);
        return NULL;
    }
    return m;
}
