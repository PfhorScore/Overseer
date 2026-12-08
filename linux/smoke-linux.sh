#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== Python compile =="
python3 -m py_compile overseer_core/*.py overseer_core/agents/*.py linux/*.py

echo "== Unit tests =="
python3 -m pytest -q

echo "== CLI smoke =="
PYTHONPATH=. python3 -m overseer_core.cli --json --approvals > /tmp/overseer-smoke.json
python3 - <<'PY'
import json
d=json.load(open('/tmp/overseer-smoke.json'))
assert 'rows' in d and 'counts' in d
print('rows=',len(d.get('rows') or []),'approvals=',len(d.get('approvals') or []),'counts=',d.get('counts'))
PY

echo "== Focus safety check =="
PYTHONPATH=. python3 - <<'PY'
from overseer_core.platform import focus_command
assert focus_command({'kind':'url','value':'file:///etc/passwd'}) == []
assert focus_command({'kind':'url','value':'https://example.com'})[0] in ('xdg-open','open')
print('ok')
PY

echo "All Linux-side preflight checks passed."
echo "Next on CachyOS: run ./linux/install-linux.sh then overseer-panel"
