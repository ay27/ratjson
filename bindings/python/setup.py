"""Build script for ratjson (pure ctypes by default; bundles C ext + .so when RATJSON_BUNDLE_LIB is set)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from setuptools import Extension, setup
from setuptools.command.build_py import build_py

HERE = Path(__file__).resolve().parent
C_HEADER_DIR = HERE.parent / "c"
BUNDLE_LIB_ENV = os.environ.get("RATJSON_BUNDLE_LIB", "").strip()

ext_modules: list[Extension] = []
cmdclass: dict[str, type] = {}

if BUNDLE_LIB_ENV:
    bundle_lib_path = Path(BUNDLE_LIB_ENV).resolve()
    if not bundle_lib_path.is_file():
        raise FileNotFoundError(
            f"RATJSON_BUNDLE_LIB does not point to an existing file: {bundle_lib_path}"
        )
    if not (C_HEADER_DIR / "ratjson.h").is_file():
        raise FileNotFoundError(f"Expected C header at {C_HEADER_DIR / 'ratjson.h'}")

    class _BundleBuildPy(build_py):
        def run(self) -> None:
            super().run()
            dest_dir = Path(self.build_lib) / "ratjson"
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / "libratjson.so"
            shutil.copy2(bundle_lib_path, dest)
            dest.chmod(0o755)

    ext_modules.append(
        Extension(
            name="ratjson._ratjson_c",
            sources=["c_ext/_ratjson_c.c"],
            include_dirs=[str(C_HEADER_DIR)],
            libraries=["dl"],
            extra_compile_args=["-O3", "-Wall", "-Wextra"],
        )
    )
    cmdclass["build_py"] = _BundleBuildPy

setup(
    ext_modules=ext_modules,
    cmdclass=cmdclass,
)
