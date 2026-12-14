"""Zero-dependency test runner (pytest also works)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import test_sentinel as t
fns = [v for k, v in sorted(vars(t).items()) if k.startswith("test_")]
for f in fns:
    f(); print("ok", f.__name__)
print(f"{len(fns)} passed")
