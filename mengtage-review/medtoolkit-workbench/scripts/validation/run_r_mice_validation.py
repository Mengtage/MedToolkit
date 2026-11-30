"""Run the isolated R smoke and independent Python numerical check.

No patient data is read. Output must be a new directory to preserve prior runs.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from check_r_mice_smoke import check


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rscript", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    executable = Path(args.rscript).resolve(strict=True)
    source = Path(__file__).with_name("r_mice_smoke.R").resolve()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    environment = os.environ.copy()
    # --vanilla excludes user profiles; exclude user R library overrides too.
    for key in ("R_HOME", "R_LIBS", "R_LIBS_USER", "R_LIBS_SITE", "R_ENVIRON", "R_PROFILE"):
        environment.pop(key, None)
    environment["R_LIBS_USER"] = str(output / "unused-user-library")
    started = time.monotonic()
    result = {"status": "failed", "formal_validation": False}
    try:
        process = subprocess.run(
            [str(executable), "--vanilla", str(source), str(output)],
            cwd=output, env=environment, text=True, capture_output=True,
            timeout=180, check=False,
        )
        (output / "stdout.log").write_text(process.stdout)
        (output / "stderr.log").write_text(process.stderr)
        if process.returncode:
            raise RuntimeError(f"R exited with {process.returncode}; see stderr.log")
        result["numerical_check"] = check(output / "result.json")
        result["status"] = "passed"
    except Exception as exc:
        result["error"] = str(exc)
        raise
    finally:
        result["elapsed_seconds"] = time.monotonic() - started
        result["source_sha256"] = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (source, Path(__file__), source.with_name("check_r_mice_smoke.py"))
        }
        result["artifacts_sha256"] = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in output.iterdir() if path.is_file()
        }
        (output / "validation.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
