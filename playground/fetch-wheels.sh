#!/bin/sh
# Download the pinned playground wheels (hash-checked) into playground/wheels. Run from the repo root.
set -e
rm -f playground/wheels/*.whl
python3 -m pip download --no-deps --only-binary=:all: --require-hashes \
  -r playground/wheels-requirements.txt -d playground/wheels
python3 -c "import json,os;print(json.dumps(sorted(f for f in os.listdir('playground/wheels') if f.endswith('.whl'))))" > playground/wheels/manifest.json
