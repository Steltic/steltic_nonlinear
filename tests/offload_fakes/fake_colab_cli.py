"""A stand-in `colab` executable for the ColabCLI wrapper tests: logs argv, answers a few commands, never networks.
FAKE_COLAB_LOG = file to append argv (JSON lines); FAKE_COLAB_MODE = sessions|empty|prompt|fail."""
import json
import os
import sys

argv = sys.argv[1:]
with open(os.environ["FAKE_COLAB_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\n")
mode = os.environ.get("FAKE_COLAB_MODE", "sessions")
cmd = next((a for a in argv if not a.startswith("-") and not a.endswith(".json")), "")
if mode == "prompt":
    try:
        input("Enter the authorization code: ")
    except EOFError:
        print("no terminal input", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)
if mode == "fail":
    print("boom", file=sys.stderr)
    sys.exit(1)
if cmd == "sessions":
    if mode == "empty":
        print("[colab] No active sessions found on server.")
    else:
        print("[snl-job-a-1234] ep-abc | Hardware: CPU | Shape: High-RAM | Variant: DEFAULT")
        print("[?] ep-foreign | Hardware: CPU | Shape: Standard | Variant: DEFAULT")
elif cmd == "usage":
    print("Current balance: 99.50 compute units\nUsage rate: 0.26 / hr")
else:
    print("ok", cmd)
