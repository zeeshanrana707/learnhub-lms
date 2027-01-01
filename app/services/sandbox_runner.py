"""Deprecated server-side sandbox runner.

In-process / subprocess Python execution of untrusted student code has been
removed to eliminate sandbox-escape RCE and resource-exhaustion risks on
Vercel serverless deployments.

All student Python challenges now run client-side inside an isolated
Pyodide (WebAssembly) Web Worker:
    app/static/js/pyodide_worker.js
    app/static/js/code_lab_runner.js
"""

import sys


def run():
    raise RuntimeError(
        "Server-side sandbox_runner is disabled. "
        "Execute Python challenges client-side via app/static/js/pyodide_worker.js."
    )


if __name__ == '__main__':
    print(
        "Server-side sandbox_runner is disabled. Use client-side Pyodide worker.",
        file=sys.stderr,
    )
    sys.exit(1)
