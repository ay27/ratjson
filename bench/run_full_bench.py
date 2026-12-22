#!/usr/bin/env python3
"""Full multi-engine JSON benchmark harness for ratjson v0.3.0.

Stdlib-only; compatible with Python 3.9+.
Compares ratjson (CLI, Rust FFI, Python ctypes, optional Python _ratjson_c)
against Python stdlib json, optional orjson/msgspec, simdjson, optional Rust
competitors (serde_json / sonic-rs), and jq CLI.

All third-party binaries, venvs, and JSON outputs stay outside the git repo
(default: /workspace/bench_json/). Does not record hostnames or IPs.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_CORPORA_DIR = "/workspace/bench_json/corpora"
DEFAULT_FILES = ("twitter.json", "canada.json", "citm_catalog.json")
DEFAULT_CLI = "bazel-bin/crates/json_cli/ratjson_o3"
DEFAULT_RUST_BENCH = "bazel-bin/bindings/rust/ratjson_bench"
DEFAULT_PYTHON_PATH = "bindings/python"
DEFAULT_CEXT_PATH = "/workspace/bench_json/cext_build"
DEFAULT_LIB = "bazel-bin/crates/json_ffi/libratjson.so"
DEFAULT_SIMDJSON_DIR = "/workspace/bench_json/simdjson"
DEFAULT_SIMDJSON_SRC = "bench/simdjson_bench.cpp"
DEFAULT_SIMDJSON_BIN = "/workspace/bench_json/simdjson_bench"
DEFAULT_RUST_COMPETITORS_BIN = "/workspace/bench_json/rust_competitors/target/release/rust_competitors"
DEFAULT_OUT = "/workspace/bench_json/full_bench_results.json"

CANDIDATE_POINTERS: Dict[str, List[str]] = {
    "twitter.json": ["/statuses/0/user/screen_name", "/statuses/0/id", "/search_metadata/count"],
    "canada.json": ["/features/0/properties/name", "/features/0/type", "/type"],
    "citm_catalog.json": ["/performances/0/eventId", "/areaNames/205705993", "/topicNames/3242"],
}


def run_version_cmd(cmd: List[str]) -> str:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0]
    except OSError:
        pass
    return "unavailable"


def collect_env_info(cxx: str, cc: str, jq_bin: str) -> Dict[str, Any]:
    cpu_model = "unknown"
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name") and ":" in line:
                cpu_model = line.split(":", 1)[1].strip()
                break
    return {
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count(),
        "machine": platform.machine(),
        "system": platform.system(),
        "release": platform.release(),
        "python_version": platform.python_version(),
        "gcc_version": run_version_cmd([cc, "--version"]),
        "gxx_version": run_version_cmd([cxx, "--version"]),
        "jq_version": run_version_cmd([jq_bin, "--version"]) if jq_bin else "unavailable",
        "rustc_version": run_version_cmd(["rustc", "--version"]),
        "cargo_version": run_version_cmd(["cargo", "--version"]),
    }


def throughput_mb_s(n_bytes: int, median_ms: float) -> float:
    if median_ms <= 0.0:
        return 0.0
    return (n_bytes / 1e6) / (median_ms / 1e3)


def bench_python_fn(
    fn: Callable[[], Any], n_bytes: int, warmup: int, iters: int
) -> Dict[str, Any]:
    last: Any = None
    for _ in range(warmup):
        last = fn()
    samples_ms: List[float] = []
    t0_total = time.perf_counter_ns()
    for _ in range(iters):
        t0 = time.perf_counter_ns()
        last = fn()
        t1 = time.perf_counter_ns()
        samples_ms.append((t1 - t0) / 1e6)
    total_ms = (time.perf_counter_ns() - t0_total) / 1e6
    samples_ms.sort()
    median_ms = statistics.median(samples_ms)
    return {
        "bytes": n_bytes,
        "iters": iters,
        "warmup": warmup,
        "total_ms": round(total_ms, 4),
        "median_ms": round(median_ms, 4),
        "min_ms": round(samples_ms[0], 4),
        "max_ms": round(samples_ms[-1], 4),
        "throughput_mb_s": round(throughput_mb_s(n_bytes, median_ms), 2),
        "sink_type": type(last).__name__,
    }


def bench_subprocess_cmd(
    cmd: List[str], n_bytes: int, warmup: int, iters: int
) -> Dict[str, Any]:
    out_bytes = 0
    for _ in range(warmup):
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
        )
        if proc.returncode != 0:
            raise RuntimeError(
                "Command failed (%s, rc=%d): %s"
                % (" ".join(cmd), proc.returncode, proc.stderr.decode("utf-8", "replace").strip())
            )
        out_bytes = len(proc.stdout)
    samples_ms: List[float] = []
    t0_total = time.perf_counter_ns()
    for _ in range(iters):
        t0 = time.perf_counter_ns()
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
        )
        t1 = time.perf_counter_ns()
        if proc.returncode != 0:
            raise RuntimeError(
                "Command failed (%s, rc=%d): %s"
                % (" ".join(cmd), proc.returncode, proc.stderr.decode("utf-8", "replace").strip())
            )
        out_bytes = len(proc.stdout)
        samples_ms.append((t1 - t0) / 1e6)
    total_ms = (time.perf_counter_ns() - t0_total) / 1e6
    samples_ms.sort()
    median_ms = statistics.median(samples_ms)
    return {
        "bytes": n_bytes,
        "output_bytes": out_bytes,
        "iters": iters,
        "warmup": warmup,
        "total_ms": round(total_ms, 4),
        "median_ms": round(median_ms, 4),
        "min_ms": round(samples_ms[0], 4),
        "max_ms": round(samples_ms[-1], 4),
        "throughput_mb_s": round(throughput_mb_s(n_bytes, median_ms), 2),
    }


def parse_json_line_stdout(stdout: str, label: str) -> Dict[str, Any]:
    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError("%s produced empty stdout" % label)
    return json.loads(lines[-1])


def normalize_binary_result(raw: Dict[str, Any], n_bytes: int, iters: int) -> Dict[str, Any]:
    median_ms = raw.get("median_ms")
    if median_ms is None and raw.get("avg_ms") is not None:
        median_ms = float(raw["avg_ms"])
    elif median_ms is None and raw.get("total_ms") is not None and raw.get("iters"):
        median_ms = float(raw["total_ms"]) / float(raw["iters"])
    else:
        median_ms = float(median_ms)

    out_bytes = int(raw.get("bytes", n_bytes))
    tp = raw.get("throughput_mb_s")
    tp = throughput_mb_s(out_bytes, median_ms) if tp is None else float(tp)

    res: Dict[str, Any] = {
        "bytes": out_bytes,
        "iters": int(raw.get("iters", iters)),
        "total_ms": round(float(raw.get("total_ms", 0.0)), 4),
        "median_ms": round(median_ms, 4),
        "throughput_mb_s": round(tp, 2),
    }
    for opt_k in ("node_count", "checksum", "min_ms", "max_ms", "warmup"):
        if opt_k in raw:
            res[opt_k] = raw[opt_k]
    return res


def run_cli_bench(
    cli_path: str, file_path: Path, mode: str, iters: int, n_bytes: int
) -> Dict[str, Any]:
    proc = subprocess.run(
        [cli_path, "bench", "--iters", str(iters), "--mode", mode, str(file_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "CLI bench failed (%s, mode=%s, rc=%d): %s"
            % (file_path.name, mode, proc.returncode, proc.stderr.strip())
        )
    return normalize_binary_result(parse_json_line_stdout(proc.stdout, "cli " + mode), n_bytes, iters)


def run_rust_bench(
    rust_bench_path: str, lib_path: str, file_path: Path, mode: str, iters: int, n_bytes: int
) -> Dict[str, Any]:
    env = os.environ.copy()
    env["RATJSON_LIB"] = lib_path
    proc = subprocess.run(
        [rust_bench_path, str(file_path), "--iters", str(iters), "--mode", mode],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "Rust bench failed (%s, mode=%s, rc=%d): %s"
            % (file_path.name, mode, proc.returncode, proc.stderr.strip())
        )
    return normalize_binary_result(parse_json_line_stdout(proc.stdout, "rust " + mode), n_bytes, iters)


def compile_simdjson_bench(
    cxx: str, src_path: Path, simdjson_dir: Path, out_bin: Path, force_rebuild: bool
) -> Dict[str, Any]:
    simdjson_h = simdjson_dir / "simdjson.h"
    simdjson_cpp = simdjson_dir / "simdjson.cpp"
    if not src_path.is_file():
        raise RuntimeError("simdjson bench source not found: %s" % src_path)
    if not simdjson_h.is_file() or not simdjson_cpp.is_file():
        raise RuntimeError("simdjson singleheader files not found in: %s" % simdjson_dir)

    out_bin.parent.mkdir(parents=True, exist_ok=True)
    need_build = force_rebuild or not out_bin.is_file()
    if not need_build:
        bin_mtime = out_bin.stat().st_mtime
        if (
            src_path.stat().st_mtime > bin_mtime
            or simdjson_h.stat().st_mtime > bin_mtime
            or simdjson_cpp.stat().st_mtime > bin_mtime
        ):
            need_build = True

    flags = ["-O3", "-march=native", "-std=c++17"]
    compile_s = 0.0
    if need_build:
        cmd = [
            cxx,
            *flags,
            "-I",
            str(simdjson_dir),
            str(src_path),
            str(simdjson_cpp),
            "-o",
            str(out_bin),
        ]
        t0 = time.perf_counter()
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
        compile_s = time.perf_counter() - t0
        if proc.returncode != 0:
            raise RuntimeError(
                "simdjson compile failed (rc=%d):\n%s" % (proc.returncode, proc.stderr.strip())
            )
    return {
        "compiled": need_build,
        "compile_seconds": round(compile_s, 2),
        "flags": " ".join(flags),
        "binary": str(out_bin),
    }


def run_simdjson_bench(
    simdjson_bin: Path, file_path: Path, pointer: str, warmup: int, iters: int
) -> Dict[str, Any]:
    proc = subprocess.run(
        [
            str(simdjson_bin),
            str(file_path),
            "--pointer",
            pointer,
            "--warmup",
            str(warmup),
            "--iters",
            str(iters),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "simdjson bench failed (%s, rc=%d): %s"
            % (file_path.name, proc.returncode, proc.stderr.strip())
        )
    return parse_json_line_stdout(proc.stdout, "simdjson " + file_path.name)


def run_rust_competitors_bench(
    comp_bin: Path, file_path: Path, pointer: str, warmup: int, iters: int
) -> Dict[str, Any]:
    proc = subprocess.run(
        [
            str(comp_bin),
            str(file_path),
            "--pointer",
            pointer,
            "--warmup",
            str(warmup),
            "--iters",
            str(iters),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "rust_competitors failed (%s, rc=%d): %s"
            % (file_path.name, proc.returncode, proc.stderr.strip())
        )
    return parse_json_line_stdout(proc.stdout, "rust_competitors " + file_path.name)


def resolve_pointer(obj: Any, pointer: str) -> Tuple[bool, Any]:
    if pointer == "":
        return True, obj
    if not pointer.startswith("/"):
        return False, None
    cur = obj
    for raw_tok in pointer[1:].split("/"):
        tok = raw_tok.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict):
            if tok not in cur:
                return False, None
            cur = cur[tok]
        elif isinstance(cur, list):
            if not tok.isdigit():
                return False, None
            idx = int(tok)
            if idx >= len(cur):
                return False, None
            cur = cur[idx]
        else:
            return False, None
    return True, cur


def pick_pointer(filename: str, stdlib_obj: Any) -> Optional[str]:
    for ptr in CANDIDATE_POINTERS.get(filename, []):
        ok, _ = resolve_pointer(stdlib_obj, ptr)
        if ok:
            return ptr
    if isinstance(stdlib_obj, dict) and stdlib_obj:
        first_key = next(iter(stdlib_obj.keys()))
        escaped = str(first_key).replace("~", "~0").replace("/", "~1")
        return "/" + escaped
    if isinstance(stdlib_obj, list) and stdlib_obj:
        return "/0"
    return None


def try_import_optional(name: str) -> Tuple[Any, Optional[str]]:
    try:
        mod = __import__(name)
        return mod, None
    except Exception as exc:  # noqa: BLE001
        return None, "%s: %s" % (type(exc).__name__, exc)


def print_markdown_tables(data: Dict[str, Any]) -> None:
    env = data["env"]
    print("## Environment")
    print("- CPU: `%s` (%s cores, `%s`)" % (env["cpu_model"], env["cpu_count"], env["machine"]))
    print("- OS/Kernel: `%s %s`" % (env["system"], env["release"]))
    print("- Python: `%s`" % env["python_version"])
    print("- C compiler: `%s`" % env["gcc_version"])
    print("- C++ compiler: `%s`" % env["gxx_version"])
    print("- jq: `%s`" % env["jq_version"])
    if env.get("ratjson_abi_version"):
        print("- ratjson ABI: `%s`" % env["ratjson_abi_version"])
    if env.get("ratjson_c_ext_version"):
        print("- _ratjson_c: `%s`" % env["ratjson_c_ext_version"])
    for pkg in ("orjson", "msgspec"):
        v = data["engines"].get(pkg, {})
        if v.get("available"):
            print("- %s: `%s`" % (pkg, v.get("version", "unknown")))
        else:
            print("- %s: unavailable (%s)" % (pkg, v.get("reason", "not installed")))
    sj = data.get("simdjson")
    if sj and sj.get("available", True):
        print(
            "- simdjson: `v%s` | active ISA: `%s` (%s) | flags: `%s`"
            % (
                sj.get("version", "unknown"),
                sj.get("implementation", "unknown"),
                sj.get("implementation_description", "unknown"),
                sj.get("flags", ""),
            )
        )
        if sj.get("ondemand_validate_scope"):
            print("- `ondemand_validate` scope: `%s`" % sj["ondemand_validate_scope"])
    rc = data.get("rust_competitors", {})
    if rc.get("available"):
        print(
            "- rust_competitors: `serde_json %s`, `sonic-rs %s`"
            % (rc.get("serde_json_version", "?"), rc.get("sonic_rs_version") or "unavailable")
        )
    else:
        print("- rust_competitors: unavailable (%s)" % rc.get("reason", "not built"))
    print(
        "- Warmup: %d | Measured iterations: %d (median ms, MB/s = bytes / 1e6 / s)"
        % (data["warmup"], data["iters"])
    )
    jq_info = data.get("engines", {}).get("jq", {})
    if jq_info.get("available"):
        print(
            "- jq CLI: warmup=%d, iters=%d (%s)"
            % (jq_info["warmup"], jq_info["iters"], jq_info["note"])
        )

    for corpus in data["corpora"]:
        name = corpus["name"]
        n_bytes = corpus["bytes"]
        print("\n### %s (%d bytes, %.3f MB)" % (name, n_bytes, n_bytes / 1e6))
        if corpus.get("pointer"):
            print("Pointer: `%s`" % corpus["pointer"])
        print("")
        print("| Engine | Mode | Median (ms) | Throughput (MB/s) |")
        print("|---|---|---:|---:|")
        for row_name, row in corpus["results"].items():
            if row is None or "error" in row:
                msg = row["error"] if row else "skipped"
                print("| %s | - | error: %s | - |" % (row_name, msg))
            else:
                print(
                    "| %s | %s | %.3f | %.1f |"
                    % (row["target"], row["mode"], row["median_ms"], row["throughput_mb_s"])
                )

    summary_rows = [
        ("ratjson_o3 CLI", "validate", "cli_validate"),
        ("ratjson_o3 CLI", "parse", "cli_parse"),
        ("ratjson_o3 CLI", "fmt (tape->compact)", "cli_fmt"),
        ("Rust FFI", "validate", "rust_validate"),
        ("Rust FFI", "parse", "rust_parse"),
        ("Rust FFI", "fmt (tape->compact)", "rust_fmt"),
        ("Py ratjson (ctypes)", "validate", "py_ratjson_validate"),
        ("Py ratjson (ctypes)", "parse", "py_ratjson_parse"),
        ("Py ratjson (ctypes)", "parse + get", "py_ratjson_parse_get"),
        ("Py ratjson (ctypes)", "fmt (tape->compact)", "py_ratjson_doc_fmt"),
        ("Py ratjson (ctypes)", "loads", "py_ratjson_loads"),
        ("Py _ratjson_c", "validate", "cext_validate"),
        ("Py _ratjson_c", "loads", "cext_loads"),
        ("Py _ratjson_c", "get (parse+ptr+mat)", "cext_get"),
        ("Py _ratjson_c", "fmt (parse+compact)", "cext_fmt"),
        ("Py stdlib json", "json.loads(bytes)", "py_json_loads"),
        ("Py stdlib json", "json.dumps(compact)", "py_json_dumps"),
        ("orjson", "orjson.loads(bytes)", "orjson_loads"),
        ("orjson", "orjson.dumps", "orjson_dumps"),
        ("msgspec", "msgspec.json.decode", "msgspec_decode"),
        ("msgspec", "msgspec.json.encode", "msgspec_encode"),
        ("simdjson", "ondemand_validate", "simdjson_ondemand_validate"),
        ("simdjson", "ondemand_get", "simdjson_ondemand_get"),
        ("simdjson", "dom_parse", "simdjson_dom_parse"),
        ("simdjson", "dom_get", "simdjson_dom_get"),
        ("Rust serde_json", "from_slice (DOM)", "serde_json_parse"),
        ("Rust serde_json", "from_slice + pointer", "serde_json_get"),
        ("Rust sonic-rs", "from_slice (DOM)", "sonic_rs_parse"),
        ("Rust sonic-rs", "get_from_slice (lazy)", "sonic_rs_get"),
        ("jq CLI (spawn)", "jq empty", "jq_validate"),
        ("jq CLI (spawn)", "jq -c .", "jq_compact"),
    ]
    corpora_list = data["corpora"]
    present_rows = [
        (t, m, k)
        for (t, m, k) in summary_rows
        if any(k in c["results"] for c in corpora_list)
    ]
    if present_rows and corpora_list:
        print("\n### Throughput Summary (MB/s)")
        print("")
        header_cols = ["Engine", "Mode"] + [c["name"] for c in corpora_list]
        print("| " + " | ".join(header_cols) + " |")
        print("|---|---|" + "---:|" * len(corpora_list))
        for target, mode, key in present_rows:
            vals = []
            for c in corpora_list:
                row = c["results"].get(key)
                if row and "throughput_mb_s" in row:
                    vals.append("%.1f" % row["throughput_mb_s"])
                else:
                    vals.append("-")
            print("| %s | %s | %s |" % (target, mode, " | ".join(vals)))

    cmp_loads = data.get("cext_vs_stdlib_loads", {})
    if cmp_loads:
        print("\n### _ratjson_c.loads vs stdlib json.loads(bytes)")
        print("")
        print("| Corpus | _ratjson_c (ms) | stdlib json (ms) | Speedup (stdlib / cext) | Beats stdlib? |")
        print("|---|---:|---:|---:|---|")
        for fname, info in cmp_loads.items():
            print(
                "| %s | %.3f | %.3f | %.2fx | %s |"
                % (
                    fname,
                    info["cext_median_ms"],
                    info["stdlib_median_ms"],
                    info["speedup_vs_stdlib"],
                    "YES" if info["beats_stdlib"] else "NO",
                )
            )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Full multi-engine JSON benchmark for ratjson v0.3.0."
    )
    parser.add_argument("--corpora-dir", default=DEFAULT_CORPORA_DIR)
    parser.add_argument("--files", nargs="*", default=list(DEFAULT_FILES))
    parser.add_argument("--cli", default=DEFAULT_CLI)
    parser.add_argument("--rust-bench", default=DEFAULT_RUST_BENCH)
    parser.add_argument("--python-path", default=DEFAULT_PYTHON_PATH)
    parser.add_argument("--cext-path", default=DEFAULT_CEXT_PATH)
    parser.add_argument("--lib", default=DEFAULT_LIB)
    parser.add_argument("--cc", default="gcc")
    parser.add_argument("--cxx", default="g++")
    parser.add_argument("--jq", default="jq")
    parser.add_argument("--jq-warmup", type=int, default=2)
    parser.add_argument("--jq-iters", type=int, default=10)
    parser.add_argument("--simdjson-dir", default=DEFAULT_SIMDJSON_DIR)
    parser.add_argument("--simdjson-src", default=DEFAULT_SIMDJSON_SRC)
    parser.add_argument("--simdjson-bin", default=DEFAULT_SIMDJSON_BIN)
    parser.add_argument("--rebuild-simdjson", action="store_true")
    parser.add_argument("--rust-competitors-bin", default=DEFAULT_RUST_COMPETITORS_BIN)
    parser.add_argument("--cext-test-json", default=None)
    parser.add_argument("--conformance-json", default=None)
    parser.add_argument("--iters", type=int, default=50)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--skip-cli", action="store_true")
    parser.add_argument("--skip-rust", action="store_true")
    parser.add_argument("--skip-python", action="store_true")
    parser.add_argument("--skip-cext", action="store_true")
    parser.add_argument("--skip-simdjson", action="store_true")
    parser.add_argument("--skip-rust-competitors", action="store_true")
    parser.add_argument("--skip-jq", action="store_true")
    args = parser.parse_args(argv)

    corpora_dir = Path(args.corpora_dir)
    cli_path = str(Path(args.cli).resolve())
    rust_bench_path = str(Path(args.rust_bench).resolve())
    python_path = str(Path(args.python_path).resolve())
    cext_path = str(Path(args.cext_path).resolve())
    lib_path = str(Path(args.lib).resolve())
    simdjson_dir = Path(args.simdjson_dir).resolve()
    simdjson_src = Path(args.simdjson_src).resolve()
    simdjson_bin = Path(args.simdjson_bin).resolve()
    rust_comp_bin = Path(args.rust_competitors_bin).resolve()
    jq_bin = shutil.which(args.jq) or ""

    env_info = collect_env_info(args.cxx, args.cc, jq_bin)
    engines: Dict[str, Any] = {}

    ratjson_mod: Any = None
    if not args.skip_python:
        if not Path(lib_path).is_file():
            print("Error: shared library not found: %s" % lib_path, file=sys.stderr)
            return 2
        sys.path.insert(0, python_path)
        os.environ["RATJSON_LIB"] = lib_path
        import ratjson as _rj  # type: ignore

        ratjson_mod = _rj
        env_info["ratjson_abi_version"] = "0x%06x" % int(ratjson_mod.version())
        engines["ctypes"] = {"available": True}
    else:
        engines["ctypes"] = {"available": False, "reason": "skipped"}

    cext_mod: Any = None
    if not args.skip_cext:
        if not Path(lib_path).is_file():
            engines["cext"] = {"available": False, "reason": "libratjson.so missing"}
        elif not Path(cext_path).is_dir():
            engines["cext"] = {"available": False, "reason": "cext build dir missing: %s" % cext_path}
        else:
            sys.path.insert(0, cext_path)
            os.environ["RATJSON_LIB"] = lib_path
            cext_mod, err = try_import_optional("_ratjson_c")
            if cext_mod is not None:
                ver = getattr(cext_mod, "__version__", "unknown")
                env_info["ratjson_c_ext_version"] = ver
                if "ratjson_abi_version" not in env_info:
                    env_info["ratjson_abi_version"] = "0x%06x" % int(cext_mod.version())
                engines["cext"] = {"available": True, "version": ver}
            else:
                engines["cext"] = {"available": False, "reason": err}
    else:
        engines["cext"] = {"available": False, "reason": "skipped"}

    orjson_mod, orjson_err = try_import_optional("orjson")
    if orjson_mod is not None:
        engines["orjson"] = {"available": True, "version": getattr(orjson_mod, "__version__", "unknown")}
    else:
        engines["orjson"] = {"available": False, "reason": orjson_err}

    msgspec_mod, msgspec_err = try_import_optional("msgspec")
    if msgspec_mod is not None:
        engines["msgspec"] = {"available": True, "version": getattr(msgspec_mod, "__version__", "unknown")}
    else:
        engines["msgspec"] = {"available": False, "reason": msgspec_err}

    if not args.skip_jq and jq_bin:
        engines["jq"] = {
            "available": True,
            "version": env_info["jq_version"],
            "warmup": args.jq_warmup,
            "iters": args.jq_iters,
            "note": (
                "Includes subprocess spawn, file I/O, and full parse/format overhead "
                "(reduced warmup/iters to limit wall time)."
            ),
        }
    else:
        engines["jq"] = {
            "available": False,
            "reason": "skipped" if args.skip_jq else "jq not found in PATH",
        }

    simdjson_meta: Dict[str, Any]
    if not args.skip_simdjson:
        try:
            simdjson_meta = compile_simdjson_bench(
                args.cxx, simdjson_src, simdjson_dir, simdjson_bin, args.rebuild_simdjson
            )
            simdjson_meta["available"] = True
        except Exception as exc:  # noqa: BLE001
            simdjson_meta = {"available": False, "reason": str(exc)}
    else:
        simdjson_meta = {"available": False, "reason": "skipped"}

    rust_comp_meta: Dict[str, Any]
    if not args.skip_rust_competitors and rust_comp_bin.is_file():
        rust_comp_meta = {"available": True, "binary": str(rust_comp_bin)}
    else:
        reason = "skipped" if args.skip_rust_competitors else "binary not built: %s" % rust_comp_bin
        rust_comp_meta = {"available": False, "reason": reason}

    report: Dict[str, Any] = {
        "env": env_info,
        "iters": args.iters,
        "warmup": args.warmup,
        "engines": engines,
        "simdjson": simdjson_meta,
        "rust_competitors": rust_comp_meta,
        "cext_vs_stdlib_loads": {},
        "corpora": [],
    }

    if args.cext_test_json and Path(args.cext_test_json).is_file():
        report["cext_tests"] = json.loads(Path(args.cext_test_json).read_text(encoding="utf-8"))
    if args.conformance_json and Path(args.conformance_json).is_file():
        conf = json.loads(Path(args.conformance_json).read_text(encoding="utf-8"))
        report["conformance_summary"] = conf.get("summary", conf)

    for fname in args.files:
        fpath = corpora_dir / fname
        if not fpath.is_file():
            print("Error: corpus file not found: %s" % fpath, file=sys.stderr)
            return 2
        raw = fpath.read_bytes()
        n_bytes = len(raw)
        stdlib_obj = json.loads(raw)
        pointer = pick_pointer(fname, stdlib_obj)
        ptr_str = pointer if pointer is not None else ""

        results: Dict[str, Dict[str, Any]] = {}

        if not args.skip_cli:
            if not Path(cli_path).is_file():
                print("Error: CLI binary not found: %s" % cli_path, file=sys.stderr)
                return 2
            for mode in ("validate", "parse", "fmt"):
                key = "cli_" + mode
                r = run_cli_bench(cli_path, fpath, mode, args.iters, n_bytes)
                r["target"] = "ratjson_o3 CLI"
                r["mode"] = "fmt (tape->compact)" if mode == "fmt" else mode
                results[key] = r

        if not args.skip_rust:
            if not Path(rust_bench_path).is_file():
                print("Error: Rust bench binary not found: %s" % rust_bench_path, file=sys.stderr)
                return 2
            for mode in ("validate", "parse", "fmt"):
                key = "rust_" + mode
                r = run_rust_bench(rust_bench_path, lib_path, fpath, mode, args.iters, n_bytes)
                r["target"] = "Rust FFI (libratjson.so)"
                r["mode"] = "fmt (tape->compact)" if mode == "fmt" else mode
                results[key] = r

        if ratjson_mod is not None:
            r = bench_python_fn(lambda: ratjson_mod.validate(raw), n_bytes, args.warmup, args.iters)
            r["target"] = "Python ratjson (ctypes)"
            r["mode"] = "validate"
            results["py_ratjson_validate"] = r

            def _parse_only() -> int:
                doc = ratjson_mod.parse(raw)
                cnt = doc.node_count
                doc.close()
                return cnt

            r = bench_python_fn(_parse_only, n_bytes, args.warmup, args.iters)
            r["target"] = "Python ratjson (ctypes)"
            r["mode"] = "parse"
            results["py_ratjson_parse"] = r

            if pointer is not None:
                def _parse_and_get() -> Any:
                    doc = ratjson_mod.parse(raw)
                    val = doc.get(pointer)
                    doc.close()
                    return val

                r = bench_python_fn(_parse_and_get, n_bytes, args.warmup, args.iters)
                r["target"] = "Python ratjson (ctypes)"
                r["mode"] = "parse + get(%s)" % pointer
                results["py_ratjson_parse_get"] = r

            fmt_doc = ratjson_mod.parse(raw)
            try:
                r = bench_python_fn(lambda: fmt_doc.fmt(), n_bytes, args.warmup, args.iters)
                r["target"] = "Python ratjson (ctypes)"
                r["mode"] = "fmt (tape->compact)"
                results["py_ratjson_doc_fmt"] = r
            finally:
                fmt_doc.close()

            r = bench_python_fn(lambda: ratjson_mod.loads(raw), n_bytes, args.warmup, args.iters)
            r["target"] = "Python ratjson (ctypes)"
            r["mode"] = "loads"
            results["py_ratjson_loads"] = r

        if cext_mod is not None:
            r = bench_python_fn(lambda: cext_mod.validate(raw), n_bytes, args.warmup, args.iters)
            r["target"] = "Python _ratjson_c"
            r["mode"] = "validate"
            results["cext_validate"] = r

            r = bench_python_fn(lambda: cext_mod.loads(raw), n_bytes, args.warmup, args.iters)
            r["target"] = "Python _ratjson_c"
            r["mode"] = "loads"
            results["cext_loads"] = r

            if pointer is not None:
                r = bench_python_fn(
                    lambda: cext_mod.get(raw, pointer), n_bytes, args.warmup, args.iters
                )
                r["target"] = "Python _ratjson_c"
                r["mode"] = "get(%s)" % pointer
                results["cext_get"] = r

            r = bench_python_fn(lambda: cext_mod.fmt(raw, 0), n_bytes, args.warmup, args.iters)
            r["target"] = "Python _ratjson_c"
            r["mode"] = "fmt (parse+compact)"
            results["cext_fmt"] = r

        r = bench_python_fn(lambda: json.loads(raw), n_bytes, args.warmup, args.iters)
        r["target"] = "Python stdlib json"
        r["mode"] = "json.loads(bytes)"
        results["py_json_loads"] = r

        r = bench_python_fn(
            lambda: json.dumps(stdlib_obj, separators=(",", ":")),
            n_bytes,
            args.warmup,
            args.iters,
        )
        r["target"] = "Python stdlib json"
        r["mode"] = "json.dumps(compact)"
        results["py_json_dumps"] = r

        if "cext_loads" in results and "py_json_loads" in results:
            c_ms = results["cext_loads"]["median_ms"]
            s_ms = results["py_json_loads"]["median_ms"]
            report["cext_vs_stdlib_loads"][fname] = {
                "cext_median_ms": c_ms,
                "stdlib_median_ms": s_ms,
                "speedup_vs_stdlib": round(s_ms / c_ms, 3) if c_ms > 0 else 0.0,
                "beats_stdlib": c_ms < s_ms,
            }

        if orjson_mod is not None:
            r = bench_python_fn(lambda: orjson_mod.loads(raw), n_bytes, args.warmup, args.iters)
            r["target"] = "orjson v%s" % engines["orjson"]["version"]
            r["mode"] = "orjson.loads(bytes)"
            results["orjson_loads"] = r

            r = bench_python_fn(lambda: orjson_mod.dumps(stdlib_obj), n_bytes, args.warmup, args.iters)
            r["target"] = "orjson v%s" % engines["orjson"]["version"]
            r["mode"] = "orjson.dumps"
            results["orjson_dumps"] = r

        if msgspec_mod is not None:
            r = bench_python_fn(
                lambda: msgspec_mod.json.decode(raw), n_bytes, args.warmup, args.iters
            )
            r["target"] = "msgspec v%s" % engines["msgspec"]["version"]
            r["mode"] = "msgspec.json.decode"
            results["msgspec_decode"] = r

            r = bench_python_fn(
                lambda: msgspec_mod.json.encode(stdlib_obj), n_bytes, args.warmup, args.iters
            )
            r["target"] = "msgspec v%s" % engines["msgspec"]["version"]
            r["mode"] = "msgspec.json.encode"
            results["msgspec_encode"] = r

        if simdjson_meta.get("available"):
            sj_raw = run_simdjson_bench(simdjson_bin, fpath, ptr_str, args.warmup, args.iters)
            sj_version = sj_raw.get("version", "unknown")
            sj_impl = sj_raw.get("implementation", "unknown")
            simdjson_meta["version"] = sj_version
            simdjson_meta["implementation"] = sj_impl
            simdjson_meta["implementation_description"] = sj_raw.get(
                "implementation_description", "unknown"
            )
            simdjson_meta["ondemand_validate_scope"] = sj_raw.get(
                "ondemand_validate_scope", ""
            )
            sj_label = "simdjson v%s (%s)" % (sj_version, sj_impl)
            for sj_key, mode_label in (
                ("ondemand_validate", "ondemand_validate"),
                ("ondemand_get", "ondemand_get(%s)" % ptr_str if ptr_str else "ondemand_get"),
                ("dom_parse", "dom_parse"),
                ("dom_get", "dom_get(%s)" % ptr_str if ptr_str else "dom_get"),
            ):
                row = dict(sj_raw["results"][sj_key])
                row["bytes"] = int(sj_raw.get("bytes", n_bytes))
                row["warmup"] = int(sj_raw.get("warmup", args.warmup))
                row["iters"] = int(sj_raw.get("iters", args.iters))
                row["target"] = sj_label
                row["mode"] = mode_label
                results["simdjson_" + sj_key] = row

        if rust_comp_meta.get("available"):
            rc_raw = run_rust_competitors_bench(
                rust_comp_bin, fpath, ptr_str, args.warmup, args.iters
            )
            rust_comp_meta["serde_json_version"] = rc_raw.get("serde_json_version")
            rust_comp_meta["sonic_rs_version"] = rc_raw.get("sonic_rs_version")
            rc_results = rc_raw.get("results", {})
            for rkey, target, mode in (
                ("serde_json_parse", "Rust serde_json", "from_slice (DOM)"),
                (
                    "serde_json_get",
                    "Rust serde_json",
                    "from_slice + pointer(%s)" % ptr_str if ptr_str else "from_slice + pointer",
                ),
                ("sonic_rs_parse", "Rust sonic-rs", "from_slice (DOM)"),
                (
                    "sonic_rs_get",
                    "Rust sonic-rs",
                    "get_from_slice(%s)" % ptr_str if ptr_str else "get_from_slice",
                ),
            ):
                if rkey in rc_results:
                    row = dict(rc_results[rkey])
                    row["bytes"] = int(rc_raw.get("bytes", n_bytes))
                    row["warmup"] = int(rc_raw.get("warmup", args.warmup))
                    row["iters"] = int(rc_raw.get("iters", args.iters))
                    row["target"] = target
                    row["mode"] = mode
                    results[rkey] = row

        if engines["jq"]["available"]:
            r = bench_subprocess_cmd(
                [jq_bin, "empty", str(fpath)], n_bytes, args.jq_warmup, args.jq_iters
            )
            r["target"] = "jq CLI (spawn)"
            r["mode"] = "jq empty"
            r["note"] = "subprocess spawn + file I/O + full parse"
            results["jq_validate"] = r

            r = bench_subprocess_cmd(
                [jq_bin, "-c", ".", str(fpath)], n_bytes, args.jq_warmup, args.jq_iters
            )
            r["target"] = "jq CLI (spawn)"
            r["mode"] = "jq -c ."
            r["note"] = "subprocess spawn + file I/O + full parse/format"
            results["jq_compact"] = r

        report["corpora"].append(
            {
                "name": fname,
                "bytes": n_bytes,
                "pointer": pointer,
                "results": results,
            }
        )

    print_markdown_tables(report)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("\nReport written to: %s" % out_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
