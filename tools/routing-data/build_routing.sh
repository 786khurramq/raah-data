#!/usr/bin/env bash
# Builds RAAH's on-device routing data (Valhalla graph tiles in one tar) from an OSM PBF.
#
# The phone runs valhalla-mobile, which embeds Valhalla 3.6.3, so the graph tiles are built
# with exactly that version. The 3.6.3 wheel has no admin builder, so admin boundaries
# (which give Valhalla UK rules: drive on the left, roundabout direction, access defaults)
# are built with a newer pyvalhalla; that SQLite format is stable across versions.
#
# Usage: VALHALLA_VENV=<venv with pyvalhalla==3.6.3> ADMIN_VENV=<venv with pyvalhalla>=3.9> \
#        build_routing.sh <input.osm.pbf> <out-dir>
# Output: <out-dir>/valhalla-tiles.tar
set -euo pipefail
PBF=$(realpath "$1"); OUT=$(realpath -m "$2")
VALHALLA_VENV=${VALHALLA_VENV:?}; ADMIN_VENV=${ADMIN_VENV:?}
bin_dir() { "$1/bin/python" -c "from valhalla._scripts import PYVALHALLA_BIN_DIR; print(PYVALHALLA_BIN_DIR)"; }
TILES_BIN=$(bin_dir "$VALHALLA_VENV"); ADMIN_BIN=$(bin_dir "$ADMIN_VENV")
WORK=$(mktemp -d); mkdir -p "$OUT" "$WORK/tiles"
cd "$WORK"

"$VALHALLA_VENV/bin/python" - "$WORK" <<'PY'
import json, sys
from valhalla.config import get_config
w = sys.argv[1]
open(f"{w}/valhalla-tiles.tar", "w").close()
c = get_config(tile_dir=f"{w}/tiles", tile_extract=f"{w}/valhalla-tiles.tar")
c["mjolnir"]["admin"] = f"{w}/admins.sqlite"
c["mjolnir"]["concurrency"] = 4
c["mjolnir"]["data_processing"]["use_admin_db"] = True
json.dump(c, open(f"{w}/valhalla.json", "w"), indent=1)
PY
rm valhalla-tiles.tar

"$ADMIN_BIN/valhalla_build_admins" -c valhalla.json "$PBF"
"$TILES_BIN/valhalla_build_tiles" -c valhalla.json "$PBF"
# One uncompressed tar of the tile hierarchy (paths relative to tile_dir), read in place on the phone.
(cd tiles && find . -name '*.gph' | sort | tar -cf "$OUT/valhalla-tiles.tar" --format=gnu -T -)
ls -la "$OUT"
rm -rf "$WORK"
