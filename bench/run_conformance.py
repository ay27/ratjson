#!/usr/bin/env python3
"""Run nst/JSONTestSuite conformance tests against ratjson CLI and Python binding.

Stdlib-only; compatible with Python 3.9+.
Does not store test corpora or results inside the repository by default.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_SUITE_DIR = "/workspace/bench_json/JSONTestSuite/test_parsing"
DEFAULT_CLI = "bazel-bin/crates/json_cli/ratjson_o3"
DEFAULT_PYTHON_PATH = "bindings/python"
DEFAULT_LIB = "bazel-bin/crates/json_ffi/libratjson.so"
DEFAULT_OUT = "/workspace/bench_json/conformance_results.json"


def classify_case(filename: str) -> str:
    if filename.startswith("y_"):
        return "y"
    if filename.startswith("n_"):
        return "n"
    if filename.startswith("i_"):
        return "i"
    return "other"


def run_cli_case(
    cli_path: str, file_path: Path, timeout: float, check_fmt: bool
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "validate": "unknown",
        "exit_code": None,
        "stderr": "",
        "crash": False,
        "timeout": False,
    }
    try:
        proc = subprocess.run(
            [cli_path, "validate", str(file_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        result["timeout"] = True
        result["validate"] = "timeout"
        return result

    result["exit_code"] = proc.returncode
    result["stderr"] = proc.stderr.decode("utf-8", errors="replace").strip()[:300]
    if proc.returncode == 0:
        result["validate"] = "accept"
    elif proc.returncode == 1:
        result["validate"] = "reject"
    else:
        result["crash"] = True
        result["validate"] = "crash"
        return result

    if check_fmt and proc.returncode == 0:
        try:
            fmt_proc = subprocess.run(
                [cli_path, "fmt", str(file_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            result["fmt_ok"] = False
            result["fmt_error"] = "timeout"
            result["timeout"] = True
            return result

        if fmt_proc.returncode != 0:
            result["fmt_ok"] = False
            result["fmt_error"] = (
                "fmt exit %d: %s"
                % (
                    fmt_proc.returncode,
                    fmt_proc.stderr.decode("utf-8", errors="replace").strip()[:200],
                )
            )
            if fmt_proc.returncode < 0 or fmt_proc.returncode not in (0, 1):
                result["crash"] = True
            return result

        try:
            reval = subprocess.run(
                [cli_path, "validate", "-"],
                input=fmt_proc.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            result["fmt_ok"] = False
            result["fmt_error"] = "revalidate timeout"
            result["timeout"] = True
            return result

        if reval.returncode == 0:
            result["fmt_ok"] = True
            result["fmt_bytes"] = len(fmt_proc.stdout)
        else:
            result["fmt_ok"] = False
            result["fmt_error"] = (
                "revalidate exit %d: %s"
                % (
                    reval.returncode,
                    reval.stderr.decode("utf-8", errors="replace").strip()[:200],
                )
            )
            if reval.returncode < 0 or reval.returncode not in (0, 1):
                result["crash"] = True

    return result


def python_worker_main(python_path: str, lib_path: str) -> int:
    """Persistent worker reading JSON-encoded file requests from stdin."""
    sys.path.insert(0, python_path)
    os.environ["RATJSON_LIB"] = lib_path
    import ratjson  # type: ignore

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        file_path = Path(req["path"])
        run_loads = bool(req.get("run_loads", True))
        raw = file_path.read_bytes()

        out: Dict[str, Any] = {
            "validate": "unknown",
            "parse": "unknown",
            "loads": "skipped",
            "error": None,
            "parse_error": None,
            "loads_error": None,
            "node_count": None,
        }

        try:
            valid = bool(ratjson.validate(raw))
            out["validate"] = "accept" if valid else "reject"
        except Exception as exc:  # noqa: BLE001
            out["validate"] = "exception"
            out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:240])

        doc = None
        try:
            doc = ratjson.parse(raw)
            out["parse"] = "accept"
            out["node_count"] = int(doc.node_count)
        except ratjson.RatJsonError as exc:
            out["parse"] = "reject"
            out["parse_error"] = "code=%s offset=%s msg=%s" % (
                getattr(exc, "code", "?"),
                getattr(exc, "offset", "?"),
                str(exc)[:200],
            )
        except Exception as exc:  # noqa: BLE001
            out["parse"] = "exception"
            out["parse_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:240])
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:  # noqa: BLE001
                    pass

        if run_loads and out["parse"] == "accept":
            try:
                _ = ratjson.loads(raw)
                out["loads"] = "accept"
            except ratjson.RatJsonError as exc:
                out["loads"] = "reject"
                out["loads_error"] = "code=%s offset=%s msg=%s" % (
                    getattr(exc, "code", "?"),
                    getattr(exc, "offset", "?"),
                    str(exc)[:200],
                )
            except Exception as exc:  # noqa: BLE001
                out["loads"] = "exception"
                out["loads_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:240])
        elif out["parse"] == "reject":
            out["loads"] = "skipped_parse_reject"

        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
    return 0


def cext_worker_main(cext_path: str, lib_path: str) -> int:
    """Persistent worker running _ratjson_c C-extension against JSON files."""
    sys.path.insert(0, cext_path)
    os.environ["RATJSON_LIB"] = lib_path
    import _ratjson_c  # type: ignore

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        file_path = Path(req["path"])
        run_loads = bool(req.get("run_loads", True))
        raw = file_path.read_bytes()

        out: Dict[str, Any] = {
            "validate": "unknown",
            "loads": "skipped",
            "error": None,
            "loads_error": None,
        }

        try:
            valid = bool(_ratjson_c.validate(raw))
            out["validate"] = "accept" if valid else "reject"
        except Exception as exc:  # noqa: BLE001
            out["validate"] = "exception"
            out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:240])

        if run_loads:
            try:
                _ = _ratjson_c.loads(raw)
                out["loads"] = "accept"
            except ValueError as exc:
                out["loads"] = "reject"
                out["loads_error"] = str(exc)[:240]
            except Exception as exc:  # noqa: BLE001
                out["loads"] = "exception"
                out["loads_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:240])

        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
    return 0


class PythonWorkerClient:
    """Manages a crash-isolated Python binding worker subprocess."""

    def __init__(
        self,
        script_path: str,
        python_path: str,
        lib_path: str,
        timeout: float,
        worker_flag: str = "--_py-worker",
        path_flag: str = "--python-path",
    ):
        self.script_path = script_path
        self.python_path = python_path
        self.lib_path = lib_path
        self.timeout = timeout
        self.worker_flag = worker_flag
        self.path_flag = path_flag
        self.proc: Optional[subprocess.Popen[bytes]] = None

    def _start(self) -> None:
        self.close()
        self.proc = subprocess.Popen(
            [
                sys.executable,
                self.script_path,
                self.worker_flag,
                self.path_flag,
                self.python_path,
                "--lib",
                self.lib_path,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

    def run_case(self, file_path: Path, run_loads: bool = True) -> Dict[str, Any]:
        if self.proc is None or self.proc.poll() is not None:
            self._start()
        assert self.proc is not None
        assert self.proc.stdin is not None
        assert self.proc.stdout is not None

        payload = (json.dumps({"path": str(file_path), "run_loads": run_loads}) + "\n").encode("utf-8")
        try:
            self.proc.stdin.write(payload)
            self.proc.stdin.flush()
        except BrokenPipeError:
            self._start()
            assert self.proc is not None and self.proc.stdin is not None
            self.proc.stdin.write(payload)
            self.proc.stdin.flush()

        # Read one response line with timeout using select (POSIX)
        import select

        deadline = time.monotonic() + self.timeout
        fd = self.proc.stdout.fileno()
        buf = b""
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                return {
                    "validate": "timeout",
                    "parse": "timeout",
                    "loads": "timeout",
                    "crash": False,
                    "timeout": True,
                    "error": "timeout after %.1fs" % self.timeout,
                }
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                rc = self.proc.wait(timeout=2.0)
                stderr_text = ""
                if self.proc.stderr is not None:
                    try:
                        stderr_text = self.proc.stderr.read().decode("utf-8", errors="replace").strip()[:300]
                    except Exception:  # noqa: BLE001
                        pass
                self.close()
                return {
                    "validate": "crash",
                    "parse": "crash",
                    "loads": "crash",
                    "crash": True,
                    "timeout": False,
                    "exit_code": rc,
                    "error": "worker exited with code %s: %s" % (rc, stderr_text),
                }
            buf += chunk
            if b"\n" in buf:
                line = buf.split(b"\n", 1)[0].decode("utf-8", errors="replace")
                res = json.loads(line)
                res["crash"] = False
                res["timeout"] = False
                return res

    def close(self) -> None:
        if self.proc is not None:
            proc = self.proc
            self.proc = None
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except Exception:  # noqa: BLE001
                    pass


def summarize_results(
    cases: List[Dict[str, Any]],
    check_cli: bool,
    check_py: bool,
    check_fmt: bool,
    check_cext: bool = False,
) -> Dict[str, Any]:
    counts: Dict[str, int] = {"y": 0, "n": 0, "i": 0, "other": 0}
    for c in cases:
        counts[c["category"]] = counts.get(c["category"], 0) + 1

    summary: Dict[str, Any] = {
        "total": len(cases),
        "categories": counts,
    }

    if check_cli:
        cli_y_pass = 0
        cli_y_fail: List[str] = []
        cli_n_reject = 0
        cli_n_fail: List[str] = []
        cli_i_accept: List[str] = []
        cli_i_reject: List[str] = []
        cli_crashes: List[str] = []
        cli_timeouts: List[str] = []
        cli_fmt_pass = 0
        cli_fmt_fail: List[str] = []

        for c in cases:
            name = c["name"]
            cat = c["category"]
            r = c["cli"]
            if r.get("crash"):
                cli_crashes.append(name)
            if r.get("timeout"):
                cli_timeouts.append(name)
            if cat == "y":
                if r["validate"] == "accept":
                    cli_y_pass += 1
                    if check_fmt:
                        if r.get("fmt_ok"):
                            cli_fmt_pass += 1
                        else:
                            cli_fmt_fail.append(name)
                else:
                    cli_y_fail.append(name)
            elif cat == "n":
                if r["validate"] == "reject":
                    cli_n_reject += 1
                else:
                    cli_n_fail.append(name)
            elif cat == "i":
                if r["validate"] == "accept":
                    cli_i_accept.append(name)
                elif r["validate"] == "reject":
                    cli_i_reject.append(name)

        summary["cli"] = {
            "y_pass": cli_y_pass,
            "y_total": counts["y"],
            "y_fail": cli_y_fail,
            "n_reject": cli_n_reject,
            "n_total": counts["n"],
            "n_fail": cli_n_fail,
            "i_accept": len(cli_i_accept),
            "i_reject": len(cli_i_reject),
            "i_total": counts["i"],
            "i_accept_files": cli_i_accept,
            "i_reject_files": cli_i_reject,
            "crashes": cli_crashes,
            "timeouts": cli_timeouts,
        }
        if check_fmt:
            summary["cli"]["fmt_y_pass"] = cli_fmt_pass
            summary["cli"]["fmt_y_total"] = counts["y"]
            summary["cli"]["fmt_y_fail"] = cli_fmt_fail

    if check_py:
        py_y_val_pass = 0
        py_y_val_fail: List[str] = []
        py_y_parse_pass = 0
        py_y_parse_fail: List[str] = []
        py_y_loads_pass = 0
        py_y_loads_fail: List[str] = []
        py_n_val_reject = 0
        py_n_val_fail: List[str] = []
        py_n_parse_reject = 0
        py_n_parse_fail: List[str] = []
        py_i_accept: List[str] = []
        py_i_reject: List[str] = []
        py_i_loads_reject: List[str] = []
        py_val_parse_mismatch: List[str] = []
        py_crashes: List[str] = []
        py_timeouts: List[str] = []

        for c in cases:
            name = c["name"]
            cat = c["category"]
            r = c["python"]
            if r.get("crash"):
                py_crashes.append(name)
            if r.get("timeout"):
                py_timeouts.append(name)
            if r["validate"] in ("accept", "reject") and r["parse"] in ("accept", "reject"):
                if r["validate"] != r["parse"]:
                    py_val_parse_mismatch.append(name)

            if cat == "y":
                if r["validate"] == "accept":
                    py_y_val_pass += 1
                else:
                    py_y_val_fail.append(name)
                if r["parse"] == "accept":
                    py_y_parse_pass += 1
                else:
                    py_y_parse_fail.append(name)
                if r["loads"] == "accept":
                    py_y_loads_pass += 1
                else:
                    py_y_loads_fail.append(name)
            elif cat == "n":
                if r["validate"] == "reject":
                    py_n_val_reject += 1
                else:
                    py_n_val_fail.append(name)
                if r["parse"] == "reject":
                    py_n_parse_reject += 1
                else:
                    py_n_parse_fail.append(name)
            elif cat == "i":
                if r["validate"] == "accept":
                    py_i_accept.append(name)
                    if r["loads"] != "accept":
                        py_i_loads_reject.append(name)
                elif r["validate"] == "reject":
                    py_i_reject.append(name)

        summary["python"] = {
            "y_validate_pass": py_y_val_pass,
            "y_validate_fail": py_y_val_fail,
            "y_parse_pass": py_y_parse_pass,
            "y_parse_fail": py_y_parse_fail,
            "y_loads_pass": py_y_loads_pass,
            "y_loads_fail": py_y_loads_fail,
            "y_total": counts["y"],
            "n_validate_reject": py_n_val_reject,
            "n_validate_fail": py_n_val_fail,
            "n_parse_reject": py_n_parse_reject,
            "n_parse_fail": py_n_parse_fail,
            "n_total": counts["n"],
            "i_accept": len(py_i_accept),
            "i_reject": len(py_i_reject),
            "i_total": counts["i"],
            "i_accept_files": py_i_accept,
            "i_reject_files": py_i_reject,
            "i_accept_but_loads_fail": py_i_loads_reject,
            "validate_parse_mismatch": py_val_parse_mismatch,
            "crashes": py_crashes,
            "timeouts": py_timeouts,
        }

    if check_cext:
        ce_y_val_pass = 0
        ce_y_val_fail: List[str] = []
        ce_y_loads_pass = 0
        ce_y_loads_fail: List[str] = []
        ce_n_val_reject = 0
        ce_n_val_fail: List[str] = []
        ce_n_loads_reject = 0
        ce_n_loads_fail: List[str] = []
        ce_i_accept: List[str] = []
        ce_i_reject: List[str] = []
        ce_i_loads_reject: List[str] = []
        ce_val_loads_mismatch: List[str] = []
        ce_crashes: List[str] = []
        ce_timeouts: List[str] = []

        for c in cases:
            name = c["name"]
            cat = c["category"]
            r = c["cext"]
            if r.get("crash"):
                ce_crashes.append(name)
            if r.get("timeout"):
                ce_timeouts.append(name)
            if r["validate"] in ("accept", "reject") and r["loads"] in ("accept", "reject"):
                if r["validate"] != r["loads"]:
                    ce_val_loads_mismatch.append(name)

            if cat == "y":
                if r["validate"] == "accept":
                    ce_y_val_pass += 1
                else:
                    ce_y_val_fail.append(name)
                if r["loads"] == "accept":
                    ce_y_loads_pass += 1
                else:
                    ce_y_loads_fail.append(name)
            elif cat == "n":
                if r["validate"] == "reject":
                    ce_n_val_reject += 1
                else:
                    ce_n_val_fail.append(name)
                if r["loads"] == "reject":
                    ce_n_loads_reject += 1
                else:
                    ce_n_loads_fail.append(name)
            elif cat == "i":
                if r["validate"] == "accept":
                    ce_i_accept.append(name)
                    if r["loads"] != "accept":
                        ce_i_loads_reject.append(name)
                elif r["validate"] == "reject":
                    ce_i_reject.append(name)

        summary["cext"] = {
            "y_validate_pass": ce_y_val_pass,
            "y_validate_fail": ce_y_val_fail,
            "y_loads_pass": ce_y_loads_pass,
            "y_loads_fail": ce_y_loads_fail,
            "y_total": counts["y"],
            "n_validate_reject": ce_n_val_reject,
            "n_validate_fail": ce_n_val_fail,
            "n_loads_reject": ce_n_loads_reject,
            "n_loads_fail": ce_n_loads_fail,
            "n_total": counts["n"],
            "i_accept": len(ce_i_accept),
            "i_reject": len(ce_i_reject),
            "i_total": counts["i"],
            "i_accept_files": ce_i_accept,
            "i_reject_files": ce_i_reject,
            "i_accept_but_loads_fail": ce_i_loads_reject,
            "validate_loads_mismatch": ce_val_loads_mismatch,
            "crashes": ce_crashes,
            "timeouts": ce_timeouts,
        }

    return summary


def print_scorecard(summary: Dict[str, Any], check_fmt: bool) -> None:
    print("JSONTestSuite Conformance Scorecard")
    print("=" * 40)
    cats = summary["categories"]
    print(
        "Total cases: %d (y=%d, n=%d, i=%d)"
        % (summary["total"], cats["y"], cats["n"], cats["i"])
    )

    if "cli" in summary:
        c = summary["cli"]
        print("\n[CLI ratjson_o3]")
        print("  y_* validate accepted : %d / %d" % (c["y_pass"], c["y_total"]))
        print("  n_* validate rejected : %d / %d" % (c["n_reject"], c["n_total"]))
        print(
            "  i_* accepted/rejected : %d / %d (total %d)"
            % (c["i_accept"], c["i_reject"], c["i_total"])
        )
        if check_fmt:
            print("  y_* fmt round-check   : %d / %d" % (c["fmt_y_pass"], c["fmt_y_total"]))
        print("  crashes / timeouts    : %d / %d" % (len(c["crashes"]), len(c["timeouts"])))
        for key in ("y_fail", "n_fail", "fmt_y_fail", "crashes", "timeouts"):
            items = c.get(key, [])
            if items:
                print("  FAIL %s: %s" % (key, ", ".join(items)))

    if "python" in summary:
        p = summary["python"]
        print("\n[Python ctypes binding]")
        print("  y_* validate accepted : %d / %d" % (p["y_validate_pass"], p["y_total"]))
        print("  y_* parse accepted    : %d / %d" % (p["y_parse_pass"], p["y_total"]))
        print("  y_* loads succeeded   : %d / %d" % (p["y_loads_pass"], p["y_total"]))
        print("  n_* validate rejected : %d / %d" % (p["n_validate_reject"], p["n_total"]))
        print("  n_* parse rejected    : %d / %d" % (p["n_parse_reject"], p["n_total"]))
        print(
            "  i_* accepted/rejected : %d / %d (total %d)"
            % (p["i_accept"], p["i_reject"], p["i_total"])
        )
        print("  validate/parse diffs  : %d" % len(p["validate_parse_mismatch"]))
        print("  crashes / timeouts    : %d / %d" % (len(p["crashes"]), len(p["timeouts"])))
        for key in (
            "y_validate_fail",
            "y_parse_fail",
            "y_loads_fail",
            "n_validate_fail",
            "n_parse_fail",
            "validate_parse_mismatch",
            "i_accept_but_loads_fail",
            "crashes",
            "timeouts",
        ):
            items = p.get(key, [])
            if items:
                print("  NOTE %s: %s" % (key, ", ".join(items)))


    if "cext" in summary:
        ce = summary["cext"]
        print("\n[Python _ratjson_c C-extension]")
        print("  y_* validate accepted : %d / %d" % (ce["y_validate_pass"], ce["y_total"]))
        print("  y_* loads succeeded   : %d / %d" % (ce["y_loads_pass"], ce["y_total"]))
        print("  n_* validate rejected : %d / %d" % (ce["n_validate_reject"], ce["n_total"]))
        print("  n_* loads rejected    : %d / %d" % (ce["n_loads_reject"], ce["n_total"]))
        print(
            "  i_* accepted/rejected : %d / %d (total %d)"
            % (ce["i_accept"], ce["i_reject"], ce["i_total"])
        )
        print("  validate/loads diffs  : %d" % len(ce["validate_loads_mismatch"]))
        print("  crashes / timeouts    : %d / %d" % (len(ce["crashes"]), len(ce["timeouts"])))
        for key in (
            "y_validate_fail",
            "y_loads_fail",
            "n_validate_fail",
            "n_loads_fail",
            "validate_loads_mismatch",
            "i_accept_but_loads_fail",
            "crashes",
            "timeouts",
        ):
            items = ce.get(key, [])
            if items:
                print("  NOTE %s: %s" % (key, ", ".join(items)))


def is_all_ok(summary: Dict[str, Any]) -> bool:
    if "cli" in summary:
        c = summary["cli"]
        if (
            c["y_fail"]
            or c["n_fail"]
            or c.get("fmt_y_fail")
            or c["crashes"]
            or c["timeouts"]
        ):
            return False
    if "python" in summary:
        p = summary["python"]
        if (
            p["y_validate_fail"]
            or p["y_parse_fail"]
            or p["y_loads_fail"]
            or p["n_validate_fail"]
            or p["n_parse_fail"]
            or p["validate_parse_mismatch"]
            or p["crashes"]
            or p["timeouts"]
        ):
            return False
    if "cext" in summary:
        ce = summary["cext"]
        if (
            ce["y_validate_fail"]
            or ce["y_loads_fail"]
            or ce["n_validate_fail"]
            or ce["n_loads_fail"]
            or ce["validate_loads_mismatch"]
            or ce["crashes"]
            or ce["timeouts"]
        ):
            return False
    return True


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run JSONTestSuite against ratjson.")
    parser.add_argument("--suite-dir", default=DEFAULT_SUITE_DIR)
    parser.add_argument("--cli", default=DEFAULT_CLI)
    parser.add_argument("--python-path", default=DEFAULT_PYTHON_PATH)
    parser.add_argument("--cext-path", default=None)
    parser.add_argument("--lib", default=DEFAULT_LIB)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--skip-cli", action="store_true")
    parser.add_argument("--skip-python", action="store_true")
    parser.add_argument("--skip-fmt", action="store_true")
    parser.add_argument("--_py-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_cext-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args._py_worker:
        return python_worker_main(
            str(Path(args.python_path).resolve()),
            str(Path(args.lib).resolve()),
        )
    if args._cext_worker:
        return cext_worker_main(
            str(Path(args.cext_path).resolve()),
            str(Path(args.lib).resolve()),
        )

    suite_dir = Path(args.suite_dir)
    if not suite_dir.is_dir():
        print("Error: suite dir not found: %s" % suite_dir, file=sys.stderr)
        return 2

    files = sorted(suite_dir.glob("*.json"))
    if not files:
        print("Error: no .json files found in %s" % suite_dir, file=sys.stderr)
        return 2

    check_cli = not args.skip_cli
    check_py = not args.skip_python
    check_cext = bool(args.cext_path)
    check_fmt = check_cli and not args.skip_fmt

    cli_path = str(Path(args.cli).resolve())
    python_path = str(Path(args.python_path).resolve())
    cext_path = str(Path(args.cext_path).resolve()) if check_cext else ""
    lib_path = str(Path(args.lib).resolve())

    if check_cli and not Path(cli_path).is_file():
        print("Error: CLI binary not found: %s" % cli_path, file=sys.stderr)
        return 2
    if (check_py or check_cext) and not Path(lib_path).is_file():
        print("Error: shared library not found: %s" % lib_path, file=sys.stderr)
        return 2

    py_worker: Optional[PythonWorkerClient] = None
    if check_py:
        py_worker = PythonWorkerClient(
            str(Path(__file__).resolve()), python_path, lib_path, args.timeout
        )

    cext_worker: Optional[PythonWorkerClient] = None
    if check_cext:
        cext_worker = PythonWorkerClient(
            str(Path(__file__).resolve()),
            cext_path,
            lib_path,
            args.timeout,
            worker_flag="--_cext-worker",
            path_flag="--cext-path",
        )

    cases: List[Dict[str, Any]] = []
    started = time.monotonic()
    try:
        for file_path in files:
            name = file_path.name
            cat = classify_case(name)
            entry: Dict[str, Any] = {
                "name": name,
                "category": cat,
                "bytes": file_path.stat().st_size,
            }
            if check_cli:
                entry["cli"] = run_cli_case(
                    cli_path, file_path, args.timeout, check_fmt=(check_fmt and cat == "y")
                )
            if py_worker is not None:
                entry["python"] = py_worker.run_case(
                    file_path, run_loads=(cat in ("y", "i"))
                )
            if cext_worker is not None:
                entry["cext"] = cext_worker.run_case(file_path, run_loads=True)
            cases.append(entry)
    finally:
        if py_worker is not None:
            py_worker.close()
        if cext_worker is not None:
            cext_worker.close()

    elapsed_s = time.monotonic() - started
    summary = summarize_results(cases, check_cli, check_py, check_fmt, check_cext)
    summary["elapsed_s"] = round(elapsed_s, 3)

    print_scorecard(summary, check_fmt)
    print("\nElapsed: %.2fs" % elapsed_s)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "summary": summary,
            "cases": cases,
        }
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("Report written to: %s" % out_path)

    return 0 if is_all_ok(summary) else 1


if __name__ == "__main__":
    raise SystemExit(main())
