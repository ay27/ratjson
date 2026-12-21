#!/usr/bin/env python3
"""Benchmark ratjson (CLI, Rust FFI, Python ctypes) vs Python stdlib json.

Stdlib-only; compatible with Python 3.9+.
Does not record hostnames, IPs, or store corpora/results inside the git repo.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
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
DEFAULT_LIB = "bazel-bin/crates/json_ffi/libratjson.so"
DEFAULT_OUT = "/workspace/bench_json/bench_results.json"

CANDIDATE_POINTERS: Dict[str, List[str]] = {
    "twitter.json": ["/statuses/0/user/screen_name", "/statuses/0/id", "/search_metadata/count"],
    "canada.json": ["/features/0/properties/name", "/features/0/type", "/type"],
    "citm_catalog.json": ["/performances/0/eventId", "/areaNames/205705993", "/topicNames/3242"],
}


def collect_env_info() -> Dict[str, Any]:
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
    if tp is None:
        tp = throughput_mb_s(out_bytes, median_ms)
    else:
        tp = float(tp)

    res: Dict[str, Any] = {
        "bytes": out_bytes,
        "iters": int(raw.get("iters", iters)),
        "total_ms": round(float(raw.get("total_ms", 0.0)), 4),
        "median_ms": round(median_ms, 4),
        "throughput_mb_s": round(tp, 2),
    }
    if "node_count" in raw:
        res["node_count"] = raw["node_count"]
    if "checksum" in raw:
        res["checksum"] = raw["checksum"]
    return res


def run_cli_bench(cli_path: str, file_path: Path, mode: str, iters: int, n_bytes: int) -> Dict[str, Any]:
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
    raw = parse_json_line_stdout(proc.stdout, "cli %s" % mode)
    return normalize_binary_result(raw, n_bytes, iters)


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
    raw = parse_json_line_stdout(proc.stdout, "rust %s" % mode)
    return normalize_binary_result(raw, n_bytes, iters)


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


def print_markdown_tables(data: Dict[str, Any]) -> None:
    env = data["env"]
    print("## Environment")
    print(
        "- CPU: `%s` (%s cores, `%s`)"
        % (env["cpu_model"], env["cpu_count"], env["machine"])
    )
    print("- OS/Kernel: `%s %s`" % (env["system"], env["release"]))
    print("- Python: `%s`" % env["python_version"])
    print(
        "- Warmup: %d | Measured iterations: %d (median ms, MB/s = bytes / 1e6 / s)"
        % (data["warmup"], data["iters"])
    )

    for corpus in data["corpora"]:
        name = corpus["name"]
        n_bytes = corpus["bytes"]
        mb = n_bytes / 1e6
        print("\n### %s (%d bytes, %.3f MB)" % (name, n_bytes, mb))
        if corpus.get("pointer"):
            print("Lazy pointer: `%s`" % corpus["pointer"])
        print("")
        print("| Target | Mode | Median (ms) | Throughput (MB/s) |")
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


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark ratjson on real JSON corpora.")
    parser.add_argument("--corpora-dir", default=DEFAULT_CORPORA_DIR)
    parser.add_argument("--files", nargs="*", default=list(DEFAULT_FILES))
    parser.add_argument("--cli", default=DEFAULT_CLI)
    parser.add_argument("--rust-bench", default=DEFAULT_RUST_BENCH)
    parser.add_argument("--python-path", default=DEFAULT_PYTHON_PATH)
    parser.add_argument("--lib", default=DEFAULT_LIB)
    parser.add_argument("--iters", type=int, default=50)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--skip-cli", action="store_true")
    parser.add_argument("--skip-rust", action="store_true")
    parser.add_argument("--skip-python", action="store_true")
    args = parser.parse_args(argv)

    corpora_dir = Path(args.corpora_dir)
    cli_path = str(Path(args.cli).resolve())
    rust_bench_path = str(Path(args.rust_bench).resolve())
    python_path = str(Path(args.python_path).resolve())
    lib_path = str(Path(args.lib).resolve())

    ratjson_mod: Any = None
    if not args.skip_python:
        if not Path(lib_path).is_file():
            print("Error: shared library not found: %s" % lib_path, file=sys.stderr)
            return 2
        sys.path.insert(0, python_path)
        os.environ["RATJSON_LIB"] = lib_path
        import ratjson as _rj  # type: ignore

        ratjson_mod = _rj

    report: Dict[str, Any] = {
        "env": collect_env_info(),
        "iters": args.iters,
        "warmup": args.warmup,
        "corpora": [],
    }

    for fname in args.files:
        fpath = corpora_dir / fname
        if not fpath.is_file():
            print("Error: corpus file not found: %s" % fpath, file=sys.stderr)
            return 2
        raw = fpath.read_bytes()
        n_bytes = len(raw)
        stdlib_obj = json.loads(raw)
        pointer = pick_pointer(fname, stdlib_obj)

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

            r = bench_python_fn(lambda: ratjson_mod.fmt(raw), n_bytes, args.warmup, args.iters)
            r["target"] = "Python ratjson (ctypes)"
            r["mode"] = "fmt (parse+compact)"
            results["py_ratjson_fmt"] = r

            r = bench_python_fn(lambda: ratjson_mod.loads(raw), n_bytes, args.warmup, args.iters)
            r["target"] = "Python ratjson (ctypes)"
            r["mode"] = "loads"
            results["py_ratjson_loads"] = r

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
