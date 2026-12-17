# RAAH offline UK data

Map, routing and search packs for the RAAH Android app. **This repository holds the data and the scripts that build it — no app code.**

The packs are published on the [`map-data-latest` release](https://github.com/786khurramq/raah-data/releases/tag/map-data-latest).
In RAAH, set **Settings › Offline UK data › Data source** to:

```
https://github.com/786khurramq/raah-data/releases/download/map-data-latest/manifest.json
```

then tap **Find data**. Large files are split into parts; RAAH downloads, checks (SHA-256) and joins them itself.

## How it's built

`.github/workflows/uk-map-data.yml` runs on the 2nd of every month (or by hand from the Actions tab: *UK map data › Run workflow*).
It runs `tools/build_uk_data.sh`, which downloads the latest public sources, builds the three packs and publishes them, with `manifest.json`, to the release above.

## Sources and licences

- Map and routing: © OpenStreetMap contributors, available under the [Open Database Licence (ODbL)](https://opendatacommons.org/licenses/odbl/).
- Postcodes: Contains OS data © Crown copyright and database right; Royal Mail data © Royal Mail copyright and database right; National Statistics data © Crown copyright and database right (OS Code-Point Open, [Open Government Licence](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/)).
