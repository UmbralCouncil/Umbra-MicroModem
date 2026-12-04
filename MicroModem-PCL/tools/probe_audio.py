#!/usr/bin/env python3
"""Read-only host diagnostics; does not pair, connect, or change audio routes."""

import json
import shutil
import subprocess


def run(argv):
    if not shutil.which(argv[0]):
        return {"status": "missing", "command": argv}
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        return {"command": argv, "exit_code": result.returncode,
                "stdout": result.stdout, "stderr": result.stderr}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "command": argv}


if __name__ == "__main__":
    print(json.dumps({
        "note": "Inventory only. This does not establish working cellular audio.",
        "bluetooth": run(["bluetoothctl", "show"]),
        "audio": run(["wpctl", "status"]),
    }, indent=2))
