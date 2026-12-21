/*
 * Optional CPython C-API extension template for ratjson.
 *
 * Loads libratjson.so dynamically via dlopen/dlsym and builds PyObject trees
 * directly from the flat RatJsonNode tape using an explicit heap stack (no C
 * recursion, avoiding stack overflow on deeply nested JSON).
 *
 * NOTE: Not built inside minimal containers without Python.h. For zero-build
 * usage, prefer the stdlib ctypes package in bindings/python/ratjson/.
 */

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "ratjson.h"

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

static int ensure_loaded(void) {
    if (g_loaded) {
        return 0;
    }
    const char *path = getenv("RATJSON_LIB");
    if (path == NULL || path[0] == '\0') {
        path = "libratjson.so";
    }
    void *h = dlopen(path, RTLD_NOW);
    if (h == NULL) {
        PyErr_Format(PyExc_OSError, "dlopen(%s) failed: %s", path, dlerror());
        return -1;
    }
    memset(&g_api, 0, sizeof(g_api));
    g_api.handle = h;

#define LOAD(field, name, ty)                                \
    do {                                                     \
        void *s_ = load_sym(h, name);                        \
        if (s_ == NULL) {                                    \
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

    g_loaded = 1;
    return 0;
}

typedef struct {
    int is_object;
    PyObject *container;
    PyObject *pending_key;
} Frame;

static PyObject *decode_string_node(const uint8_t *data, const RatJsonNode *node) {
    const uint8_t *raw = data + node->start;
    size_t raw_len = node->end - node->start;
    if ((node->flags & RATJSON_FLAG_HAS_ESCAPE) == 0) {
        return PyUnicode_FromStringAndSize((const char *)raw, (Py_ssize_t)raw_len);
    }
    RatJsonBuf *buf = NULL;
    uint32_t err = g_api.unescape(raw_len ? raw : NULL, raw_len, &buf);
    if (err != RATJSON_ERR_OK || buf == NULL) {
        if (buf != NULL) {
            g_api.buf_free(buf);
        }
        PyErr_Format(PyExc_ValueError, "ratjson unescape error %u at offset %zu", err, node->start);
        return NULL;
    }
    PyObject *obj = PyUnicode_FromStringAndSize(
        (const char *)g_api.buf_ptr(buf), (Py_ssize_t)g_api.buf_len(buf));
    g_api.buf_free(buf);
    return obj;
}

static PyObject *decode_number_node(const uint8_t *data, const RatJsonNode *node) {
    size_t n = node->end - node->start;
    char stack_buf[64];
    char *tmp = (n < sizeof(stack_buf)) ? stack_buf : (char *)malloc(n + 1);
    if (tmp == NULL) {
        return PyErr_NoMemory();
    }
    memcpy(tmp, data + node->start, n);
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
    size_t start_idx) {
    if (start_idx >= node_count) {
        PyErr_SetString(PyExc_IndexError, "node index out of range");
        return NULL;
    }

    size_t cap = 64;
    size_t depth = 0;
    Frame *stack = (Frame *)malloc(cap * sizeof(Frame));
    if (stack == NULL) {
        return PyErr_NoMemory();
    }

    size_t idx = start_idx;
    PyObject *result = NULL;

    for (;;) {
        const RatJsonNode *node = &nodes[idx];
        PyObject *val = NULL;

        switch (node->tag) {
        case RATJSON_TAG_OBJECT_START:
        case RATJSON_TAG_ARRAY_START: {
            if (depth == cap) {
                size_t new_cap = cap * 2;
                Frame *grown = (Frame *)realloc(stack, new_cap * sizeof(Frame));
                if (grown == NULL) {
                    PyErr_NoMemory();
                    goto fail;
                }
                stack = grown;
                cap = new_cap;
            }
            PyObject *c = (node->tag == RATJSON_TAG_OBJECT_START)
                ? PyDict_New()
                : PyList_New(0);
            if (c == NULL) {
                goto fail;
            }
            stack[depth].is_object = (node->tag == RATJSON_TAG_OBJECT_START);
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
            stack[depth - 1].pending_key = decode_string_node(data, node);
            if (stack[depth - 1].pending_key == NULL) {
                goto fail;
            }
            idx++;
            continue;
        case RATJSON_TAG_OBJECT_END:
        case RATJSON_TAG_ARRAY_END:
            if (depth == 0) {
                PyErr_SetString(PyExc_ValueError, "unexpected container end token");
                goto fail;
            }
            depth--;
            val = stack[depth].container;
            Py_XDECREF(stack[depth].pending_key);
            stack[depth].container = NULL;
            stack[depth].pending_key = NULL;
            break;
        case RATJSON_TAG_STRING:
            val = decode_string_node(data, node);
            break;
        case RATJSON_TAG_NUMBER:
            val = decode_number_node(data, node);
            break;
        case RATJSON_TAG_TRUE:
            val = Py_NewRef(Py_True);
            break;
        case RATJSON_TAG_FALSE:
            val = Py_NewRef(Py_False);
            break;
        case RATJSON_TAG_NULL:
            val = Py_NewRef(Py_None);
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
        } else {
            int rc = PyList_Append(parent->container, val);
            Py_DECREF(val);
            if (rc != 0) {
                goto fail;
            }
        }
        idx++;
    }

    free(stack);
    return result;

fail:
    while (depth > 0) {
        depth--;
        Py_XDECREF(stack[depth].pending_key);
        Py_XDECREF(stack[depth].container);
    }
    free(stack);
    return NULL;
}

static PyObject *py_version(PyObject *self, PyObject *args) {
    (void)self;
    (void)args;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    return PyLong_FromUnsignedLong(g_api.version());
}

static PyObject *py_validate(PyObject *self, PyObject *args) {
    Py_buffer view;
    (void)self;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    if (!PyArg_ParseTuple(args, "y*", &view)) {
        return NULL;
    }
    size_t offset = 0;
    uint32_t err = g_api.validate(
        view.len ? (const uint8_t *)view.buf : NULL, (size_t)view.len, &offset);
    PyBuffer_Release(&view);
    return PyBool_FromLong(err == RATJSON_ERR_OK);
}

static PyObject *py_loads(PyObject *self, PyObject *args) {
    Py_buffer view;
    (void)self;
    if (ensure_loaded() != 0) {
        return NULL;
    }
    if (!PyArg_ParseTuple(args, "y*", &view)) {
        return NULL;
    }
    uint32_t err = 0;
    size_t offset = 0;
    const uint8_t *ptr = view.len ? (const uint8_t *)view.buf : NULL;
    RatJsonDoc *doc = g_api.parse(ptr, (size_t)view.len, &err, &offset);
    if (doc == NULL) {
        PyBuffer_Release(&view);
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu", err, offset);
        return NULL;
    }
    PyObject *out = build_subtree(
        g_api.doc_nodes_ptr(doc),
        g_api.doc_node_count(doc),
        (const uint8_t *)view.buf,
        0);
    g_api.doc_free(doc);
    PyBuffer_Release(&view);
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
    const uint8_t *ptr = view.len ? (const uint8_t *)view.buf : NULL;
    RatJsonDoc *doc = g_api.parse(ptr, (size_t)view.len, &err, &offset);
    if (doc == NULL) {
        PyBuffer_Release(&view);
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu", err, offset);
        return NULL;
    }
    size_t idx = 0;
    err = g_api.query_pointer(
        doc,
        ptr,
        (size_t)view.len,
        pointer_len ? (const uint8_t *)pointer : NULL,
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
        (const uint8_t *)view.buf,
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
    const uint8_t *ptr = view.len ? (const uint8_t *)view.buf : NULL;
    RatJsonDoc *doc = g_api.parse(ptr, (size_t)view.len, &err, &offset);
    if (doc == NULL) {
        PyBuffer_Release(&view);
        PyErr_Format(PyExc_ValueError, "ratjson error %u at byte offset %zu", err, offset);
        return NULL;
    }
    RatJsonBuf *buf = NULL;
    err = g_api.format(doc, ptr, (size_t)view.len, 0, (uint32_t)indent, &buf);
    g_api.doc_free(doc);
    PyBuffer_Release(&view);
    if (err != RATJSON_ERR_OK || buf == NULL) {
        if (buf != NULL) {
            g_api.buf_free(buf);
        }
        PyErr_Format(PyExc_ValueError, "ratjson format error %u", err);
        return NULL;
    }
    PyObject *out = PyBytes_FromStringAndSize(
        (const char *)g_api.buf_ptr(buf), (Py_ssize_t)g_api.buf_len(buf));
    g_api.buf_free(buf);
    return out;
}

static PyMethodDef RatJsonMethods[] = {
    {"version", py_version, METH_NOARGS, "Return libratjson ABI version."},
    {"validate", py_validate, METH_VARARGS, "Validate a UTF-8 JSON bytes-like object."},
    {"loads", py_loads, METH_VARARGS, "Parse JSON bytes directly into Python objects."},
    {"get", py_get, METH_VARARGS, "Query an RFC 6901 JSON Pointer and materialize only that subtree."},
    {"fmt", py_fmt, METH_VARARGS, "Reformat JSON bytes with optional indent."},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef ratjson_c_module = {
    PyModuleDef_HEAD_INIT,
    "_ratjson_c",
    "Optional CPython C-API binding template for libratjson.so.",
    -1,
    RatJsonMethods,
};

PyMODINIT_FUNC PyInit__ratjson_c(void) {
    return PyModule_Create(&ratjson_c_module);
}
