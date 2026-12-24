import subprocess, time, sys
from pathlib import Path

def collect_running():
    try:
        out = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"name='python.exe'\" | Select-Object -ExpandProperty CommandLine"],
            text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return True
    return "collect_mt5_h1.py" in (out or "")

print("waiting for collection to finish...", flush=True)
while collect_running():
    time.sleep(60)
print("collection finished; building dataset...", flush=True)
ROOT = Path(__file__).resolve().parents[1]
import subprocess as sp
r = sp.run([sys.executable, str(ROOT/"scratchpad/build_multiaset_dataset.py")], cwd=str(ROOT))
print("build exit", r.returncode, flush=True)
if r.returncode != 0:
    sys.exit(r.returncode)
print("training...", flush=True)
r = sp.run([sys.executable, str(ROOT/"scratchpad/train_signal_multiaset.py")], cwd=str(ROOT))
print("train exit", r.returncode, flush=True)
sys.exit(r.returncode)
