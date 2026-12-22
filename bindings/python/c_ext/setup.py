"""Optional build script for the _ratjson_c CPython C-API extension."""

from pathlib import Path
from setuptools import Extension, setup

HERE = Path(__file__).resolve().parent
C_HEADER_DIR = HERE.parents[1] / "c"

ext = Extension(
    name="_ratjson_c",
    sources=[str(HERE / "_ratjson_c.c")],
    include_dirs=[str(C_HEADER_DIR)],
    libraries=["dl"],
    extra_compile_args=["-O3", "-Wall", "-Wextra"],
)

setup(
    name="ratjson-c-ext",
    version="0.4.0",
    description="Optional CPython C-API extension for libratjson.so (RATJSON_VERSION 0x000400)",
    ext_modules=[ext],
)
