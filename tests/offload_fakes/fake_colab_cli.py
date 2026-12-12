"""A stand-in `colab` executable for the ColabCLI wrapper tests: logs argv, answers a few commands, never networks.
FAKE_COLAB_LOG = file to append argv (JSON lines); FAKE_COLAB_MODE = sessions|empty|prompt|fail, or for `exec` / `stop`
(RF-26(c) watchdog): lost | hang | hang_child | beat, each optionally `_once` (only the first such call misbehaves; the
count is kept in FAKE_COLAB_LOG + ".n"). lost = print the CLI's "Connection was lost" traceback, then hang with no I/O;
hang = print nothing and hang; hang_child = also start a child process that holds the output pipe (pid in FAKE_COLAB_LOG +
".child"); beat = print a line every 0.2 s for 2 s, then succeed."""
import json
import os
import subprocess
import sys
import time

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
base = mode[:-5] if mode.endswith("_once") else mode
if cmd in ("exec", "stop") and base in ("lost", "hang", "hang_child", "beat"):
    misbehave = True
    if mode.endswith("_once"):
        cnt = os.environ["FAKE_COLAB_LOG"] + ".n"
        n = int(open(cnt).read()) if os.path.exists(cnt) else 0
        open(cnt, "w").write(str(n + 1))
        misbehave = n == 0
    if misbehave:
        with open(os.environ["FAKE_COLAB_LOG"] + ".pid", "a") as f:
            f.write("%d\n" % os.getpid())
        if base == "beat":
            for i in range(10):
                print("[vm alive] %d" % i, flush=True); time.sleep(0.2)
        else:
            if base == "lost":
                print("| > 305 |   raise e", flush=True)
                print("RuntimeError: Connection was lost.", flush=True)
            if base == "hang_child":
                c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
                open(os.environ["FAKE_COLAB_LOG"] + ".child", "w").write(str(c.pid))
            time.sleep(600)
            sys.exit(0)
if cmd == "exec":
    print("ok exec")
    print('POLL_STATUS:{"alive": false, "returncode": 0}', flush=True)
elif cmd == "sessions":
    if mode == "empty":
        print("[colab] No active sessions found on server.")
    else:
        print("[snl-job-a-1234] ep-abc | Hardware: CPU | Shape: High-RAM | Variant: DEFAULT")
        print("[?] ep-foreign | Hardware: CPU | Shape: Standard | Variant: DEFAULT")
elif cmd == "usage":
    print("Current balance: 99.50 compute units\nUsage rate: 0.26 / hr")
else:
    print("ok", cmd)
