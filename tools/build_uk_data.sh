#!/usr/bin/env bash
# Builds every offline UK data pack RAAH downloads, plus manifest.json:
#   map      vector map tiles (Protomaps OpenStreetMap build)      -> raah-uk-map-<date>.pmtiles
#   routing  Valhalla 3.6.3 graph tiles (Geofabrik UK extract)       -> raah-uk-routing-<date>.tar (split into parts)
#   search   places/streets/POIs/addresses + GB postcodes (SQLite) -> raah-uk-search-<date>.sqlite
#
# Files larger than 1.9 GB are split into parts (GitHub release assets are limited to 2 GB);
# the app downloads the parts and joins them, checking every part and the whole file by SHA-256.
#
# Needs: pmtiles CLI, curl, jq, sha256sum, split, and venvs at $VALHALLA_VENV (pyvalhalla==3.6.3)
#        and $TOOLS_VENV (pyvalhalla>=3.9, osmium, pyproj, openpyxl).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
BASE_URL="${RAAH_RELEASE_BASE_URL:?set RAAH_RELEASE_BASE_URL to where files will be published}"
PART_BYTES=$((1900 * 1024 * 1024))
BBOX="-8.65,49.86,1.77,60.86"
mkdir -p out work

DATE=$(date -u +%Y%m%d)
# --- map ---------------------------------------------------------------------------
KEY=$(curl -fsS https://build-metadata.protomaps.dev/builds.json | jq -r '.[-1].key')
MAP="raah-uk-map-${DATE}.pmtiles"
pmtiles extract "https://build.protomaps.com/${KEY}" "work/${MAP}" --bbox="${BBOX}" --maxzoom=15
if [ "$(stat -c%s "work/${MAP}")" -gt $((6 * PART_BYTES)) ]; then
  echo "map unexpectedly large; rebuilding at maxzoom 14"
  pmtiles extract "https://build.protomaps.com/${KEY}" "work/${MAP}" --bbox="${BBOX}" --maxzoom=14
fi
pmtiles verify "work/${MAP}"

# --- routing + search (same OSM snapshot) -------------------------------------------
fetch() { curl -fsSL --retry 5 --retry-all-errors --retry-delay 30 --connect-timeout 30 -o "$1" "$2"; }
# Two independent mirrors of the same daily OpenStreetMap UK extract.
fetch work/uk.osm.pbf https://download.geofabrik.de/europe/united-kingdom-latest.osm.pbf \
  || fetch work/uk.osm.pbf https://download.openstreetmap.fr/extracts/europe/united_kingdom-latest.osm.pbf
[ "$(stat -c%s work/uk.osm.pbf)" -gt $((1000 * 1024 * 1024)) ] || { echo "UK extract looks too small"; exit 1; }
fetch work/codepo_gb.zip "https://api.os.uk/downloads/v1/products/CodePointOpen/downloads?area=GB&format=CSV&redirect"
VALHALLA_VENV="$VALHALLA_VENV" ADMIN_VENV="$TOOLS_VENV" "$HERE/routing-data/build_routing.sh" work/uk.osm.pbf work/routing
ROUTING="raah-uk-routing-${DATE}.tar"; mv work/routing/valhalla-tiles.tar "work/${ROUTING}"
SEARCH="raah-uk-search-${DATE}.sqlite"
"$TOOLS_VENV/bin/python" "$HERE/search-data/build_search_index.py" work/uk.osm.pbf work/codepo_gb.zip "work/${SEARCH}"
rm -f work/uk.osm.pbf

# --- split, checksum, manifest -------------------------------------------------------
pack_json() { # id file description
  local id=$1 file=$2 desc=$3 size sha parts="[]"
  size=$(stat -c%s "work/$file"); sha=$(sha256sum "work/$file" | cut -d' ' -f1)
  if [ "$size" -gt "$PART_BYTES" ]; then
    split -b "$PART_BYTES" -d -a 2 "work/$file" "out/${file}.part"
    rm "work/$file"
  else
    mv "work/$file" "out/${file}.part00"
  fi
  for p in out/${file}.part*; do
    local n; n=$(basename "$p")
    parts=$(jq --arg url "${BASE_URL}/${n}" --argjson s "$(stat -c%s "$p")" --arg h "$(sha256sum "$p" | cut -d' ' -f1)" \
      '. + [{url: $url, sizeBytes: $s, sha256: $h}]' <<<"$parts")
  done
  jq -n --arg id "$id" --arg v "$DATE" --arg f "$file" --arg d "$desc" --argjson size "$size" --arg sha "$sha" --argjson parts "$parts" \
    '{id: $id, version: $v, fileName: $f, description: $d, sizeBytes: $size, sha256: $sha, parts: $parts}'
}
MAP_JSON=$(pack_json map "$MAP" "Offline UK map")
ROUTING_JSON=$(pack_json routing "$ROUTING" "Offline routing (driving, walking, cycling)")
SEARCH_JSON=$(pack_json search "$SEARCH" "Offline search (places, streets, postcodes)")

# schema 1 fields (single map file) are kept for older app versions.
FIRST_MAP_PART=$(jq -r '.parts[0]' <<<"$MAP_JSON")
jq -n --arg v "$DATE" --argjson map "$MAP_JSON" --argjson routing "$ROUTING_JSON" --argjson search "$SEARCH_JSON" \
  --argjson first "$FIRST_MAP_PART" --arg src "Protomaps build ${KEY}; Geofabrik UK extract; OS Code-Point Open" \
  '{schema: 1, region: "uk", version: $v, url: $first.url, sizeBytes: $first.sizeBytes, sha256: $first.sha256,
    source: $src,
    attribution: "© OpenStreetMap contributors (ODbL). Contains OS data © Crown copyright and database right; Royal Mail data © Royal Mail copyright and database right; National Statistics data © Crown copyright and database right.",
    packs: [$map, $routing, $search]}' > out/manifest.json
cat out/manifest.json
