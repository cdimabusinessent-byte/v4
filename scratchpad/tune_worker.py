import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

def evaluate_combo(name, patches, params, end):
    # patches: dict module_path -> dict global overrides
    for modpath, overrides in (patches or {}).items():
        mod = sys.modules.get(modpath)
        if mod is None:
            import importlib
            mod = importlib.import_module(modpath)
        for k,v in overrides.items():
            setattr(mod, k, v)
    # params passed to engine
    import tune_one as T
    n, wr, exp = T.run_one(name, params=params, end=end)
    return {"name":name, "n":n, "wr":wr, "exp":exp, "patches":patches, "params":params}
