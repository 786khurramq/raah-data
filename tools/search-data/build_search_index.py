#!/usr/bin/env python3
"""
Builds RAAH's offline search index (SQLite, FTS4) from an OpenStreetMap PBF plus
OS Code-Point Open postcodes.

Contents
  places     towns, villages, suburbs, streets and points of interest (OSM, ODbL)
  places_fts full-text index over name + detail (FTS4, unicode61, diacritics removed)
  addresses  house numbers, keyed by lower-case street name (searched as "<number> <street>")
  postcodes  every GB postcode with a WGS84 position and its local authority (OS Code-Point Open, OGL)

Usage:
  build_search_index.py <input.osm.pbf> <codepo_gb.zip> <out.sqlite>
Needs: pip install osmium pyproj openpyxl
"""
import csv
import io
import math
import re
import sqlite3
import sys
import zipfile

import openpyxl
import osmium
from pyproj import Transformer

PLACE_RANK = {"city": 100, "town": 90, "village": 70, "suburb": 65, "hamlet": 50, "neighbourhood": 45, "locality": 40, "quarter": 55}
STREET_TYPES = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
                "living_street", "pedestrian", "service", "road"}
POI_KEYS = ("amenity", "shop", "tourism", "leisure", "railway", "aeroway", "public_transport", "healthcare", "office", "historic")
POI_SKIP = {"bench", "waste_basket", "parking_space", "bicycle_parking", "post_box", "telephone", "vending_machine",
            "recycling", "drinking_water", "toilets", "shelter", "grit_bin", "hunting_stand", "motorcycle_parking",
            "waste_disposal", "clock", "bbq", "picnic_table", "fountain", "platform", "stop_position", "level_crossing",
            "crossing", "switch", "buffer_stop", "signal", "milestone", "pitch", "playground", "garden", "slipway"}


class Grid:
    """Nearest named settlement lookup, used to say which town a street or shop is in."""

    def __init__(self, cell=0.05):
        self.cell, self.cells = cell, {}

    def add(self, lat, lon, name, rank):
        self.cells.setdefault((int(lat / self.cell), int(lon / self.cell)), []).append((lat, lon, name, rank))

    def nearest(self, lat, lon, max_km=8.0):
        cy, cx = int(lat / self.cell), int(lon / self.cell)
        best, best_d = None, max_km
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for plat, plon, name, rank in self.cells.get((cy + dy, cx + dx), ()):
                    d = math.hypot((plat - lat) * 111.0, (plon - lon) * 111.0 * math.cos(math.radians(lat)))
                    # Prefer real towns over tiny localities when distances are similar.
                    score = d - rank / 100.0
                    if score < best_d:
                        best, best_d = name, score
        return best


SIGNAL_CROSSING_REFS = {"pelican", "puffin", "toucan", "pegasus"}


class Collector(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.places, self.streets, self.pois, self.addresses = [], {}, [], []
        self.signals = []  # (lat, lon, kind): kind 1 junction lights, 2 signal-controlled crossing

    @staticmethod
    def centre(obj):
        if isinstance(obj, osmium.osm.Node):
            return obj.location.lat, obj.location.lon
        nodes = obj.nodes
        try:
            mid = nodes[len(nodes) // 2]
            return mid.location.lat, mid.location.lon
        except Exception:
            return None

    def handle(self, o):
        tags = o.tags
        name = tags.get("name")
        pos = self.centre(o)
        if pos is None or not (49.0 < pos[0] < 61.5 and -9.0 < pos[1] < 2.5):
            return
        lat, lon = pos
        place = tags.get("place")
        if isinstance(o, osmium.osm.Node) and place in PLACE_RANK and name:
            self.places.append((name, place, lat, lon, PLACE_RANK[place]))
            return
        hw = tags.get("highway")
        if isinstance(o, osmium.osm.Way) and hw in STREET_TYPES and name:
            # One entry per street name per ~1 km cell (a long road is still found once per area).
            key = (name, round(lat, 2), round(lon, 2))
            self.streets.setdefault(key, (lat, lon, tags.get("ref")))
            return
        hn, street = tags.get("addr:housenumber"), tags.get("addr:street")
        if hn and street:
            self.addresses.append((f"{hn} {street}", name, tags.get("addr:postcode"), lat, lon))
        if name:
            for k in POI_KEYS:
                v = tags.get(k)
                if v and v not in POI_SKIP:
                    brand = tags.get("brand")
                    label = name if not brand or brand.lower() in name.lower() else f"{name} ({brand})"
                    self.pois.append((label, f"{k}:{v}", lat, lon))
                    break

    @staticmethod
    def signal_kind(tags):
        """1 for traffic lights at a junction or on the road, 2 for a pedestrian/cycle crossing with lights.

        UK crossings are mapped either way: highway=traffic_signals (+ crossing=traffic_signals), or
        highway=crossing + crossing=traffic_signals / crossing_ref=pelican|puffin|toucan|pegasus. The
        routing graph only keeps the first, so both are kept here.
        """
        hw = tags.get("highway")
        crossing = tags.get("crossing")
        ref = tags.get("crossing_ref")
        signalled_crossing = crossing == "traffic_signals" or ref in SIGNAL_CROSSING_REFS or tags.get("crossing:signals") == "yes"
        if hw == "crossing" and signalled_crossing:
            return 2
        if hw == "traffic_signals":
            return 2 if signalled_crossing or tags.get("traffic_signals") == "crossing" else 1
        return None

    def node(self, n):
        if n.tags:
            kind = self.signal_kind(n.tags)
            if kind and n.location.valid():
                lat, lon = n.location.lat, n.location.lon
                if 49.0 < lat < 61.5 and -9.0 < lon < 2.5:
                    self.signals.append((round(lat * 1e6), round(lon * 1e6), kind))
            self.handle(n)

    def way(self, w):
        if w.tags:
            self.handle(w)


def clean_district(name):
    name = re.sub(r"\s*\((B)\)$", "", name)
    for suffix in (" London Boro", " District", " City", " (B)"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name.replace("City and County of the City of London", "City of London").strip()


def pretty_kind(kind):
    k, _, v = kind.partition(":")
    return v.replace("_", " ").capitalize() if v else k


def main(pbf, codepo_zip, out):
    c = Collector()
    c.apply_file(pbf, locations=True, idx="flex_mem")
    print(f"places {len(c.places)} streets {len(c.streets)} pois {len(c.pois)} addresses {len(c.addresses)} signals {len(c.signals)}")

    grid = Grid()
    for name, kind, lat, lon, rank in c.places:
        if rank >= 45:
            grid.add(lat, lon, name, rank)

    db = sqlite3.connect(out)
    db.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE places(id INTEGER PRIMARY KEY, name TEXT NOT NULL, detail TEXT, kind TEXT NOT NULL,
                            lat REAL NOT NULL, lon REAL NOT NULL, rank INTEGER NOT NULL);
        CREATE TABLE addresses(street TEXT NOT NULL, num TEXT NOT NULL, lat INTEGER NOT NULL, lon INTEGER NOT NULL,
                               PRIMARY KEY(street, num, lat, lon)) WITHOUT ROWID;
        CREATE TABLE districts(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        -- pc: upper case, no space (display form inserts a space before the last 3 characters);
        -- lat/lon: degrees x 1e5 (about 1 m).
        CREATE TABLE postcodes(pc TEXT PRIMARY KEY, lat INTEGER NOT NULL, lon INTEGER NOT NULL,
                               district INTEGER) WITHOUT ROWID;
        -- Traffic lights from OpenStreetMap: lat/lon degrees x 1e6; kind 1 junction/road lights,
        -- 2 signal-controlled pedestrian or cycle crossing (pelican, puffin, toucan, pegasus).
        CREATE TABLE signals(lat INTEGER NOT NULL, lon INTEGER NOT NULL, kind INTEGER NOT NULL,
                             PRIMARY KEY(lat, lon)) WITHOUT ROWID;
    """)
    db.executemany("INSERT OR REPLACE INTO signals VALUES (?,?,?)", c.signals)
    rows = []
    for name, kind, lat, lon, rank in c.places:
        rows.append((name, kind.capitalize(), f"place:{kind}", lat, lon, rank))
    for (name, _, _), (lat, lon, ref) in c.streets.items():
        town = grid.nearest(lat, lon)
        detail = ", ".join(x for x in (ref, town) if x)
        rows.append((name, detail or "Street", "street", lat, lon, 30))
    for label, kind, lat, lon in c.pois:
        town = grid.nearest(lat, lon)
        rows.append((label, ", ".join(x for x in (pretty_kind(kind), town) if x), kind, lat, lon, 35))
    db.executemany("INSERT INTO places(name, detail, kind, lat, lon, rank) VALUES (?,?,?,?,?,?)", rows)
    # House numbers are stored compactly (no full-text index): a search for "10 Downing Street"
    # finds the street through places_fts, then the number here, nearest to that street.
    addr_rows = []
    for addr, _name, _pc, lat, lon in c.addresses:
        num, _, street = addr.partition(" ")
        addr_rows.append((street.lower(), num.upper(), round(lat * 1e6), round(lon * 1e6)))
    db.executemany("INSERT OR IGNORE INTO addresses VALUES (?,?,?,?)", addr_rows)

    # Postcodes: OSGB36 eastings/northings -> WGS84.
    to_wgs84 = Transformer.from_crs("EPSG:27700", "EPSG:4326", always_xy=True)
    with zipfile.ZipFile(codepo_zip) as z:
        wb = openpyxl.load_workbook(io.BytesIO(z.read("Doc/Codelist.xlsx")), read_only=True)
        districts = {}
        for sheet in ("DIS", "LBO", "MTD", "UTA"):
            for row in wb[sheet].iter_rows(values_only=True):
                if row and row[0] and row[1]:
                    districts[row[1]] = clean_district(row[0])
        pcs, district_ids = [], {}
        for f in z.namelist():
            if not f.startswith("Data/CSV/") or not f.endswith(".csv"):
                continue
            for r in csv.reader(io.TextIOWrapper(z.open(f), encoding="utf-8")):
                pc, quality, e, n = r[0], int(r[1]), int(r[2]), int(r[3])
                if quality >= 90 or (e == 0 and n == 0):
                    continue  # no usable position
                lon, lat = to_wgs84.transform(e, n)
                dname = districts.get(r[8])
                did = district_ids.setdefault(dname, len(district_ids) + 1) if dname else None
                pcs.append((pc.replace(" ", "").upper(), round(lat * 1e5), round(lon * 1e5), did))
    db.executemany("INSERT OR REPLACE INTO postcodes VALUES (?,?,?,?)", pcs)
    db.executemany("INSERT INTO districts VALUES (?,?)", [(i, n) for n, i in district_ids.items()])

    db.executescript("""
        CREATE VIRTUAL TABLE places_fts USING fts4(content="places", name, detail, tokenize=unicode61 "remove_diacritics=1");
        INSERT INTO places_fts(places_fts) VALUES('rebuild');
        INSERT INTO places_fts(places_fts) VALUES('optimize');
        CREATE INDEX places_rank ON places(rank);

    """)
    db.executemany("INSERT INTO meta VALUES (?,?)", [
        ("schema", "1"),
        ("signals", "1"),
        ("attribution", "© OpenStreetMap contributors (ODbL). Contains OS data © Crown copyright and database right; Royal Mail data © Royal Mail copyright and database right; National Statistics data © Crown copyright and database right."),
    ])
    db.commit()
    db.execute("VACUUM")
    db.close()
    print(f"rows {len(rows)} postcodes {len(pcs)}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
