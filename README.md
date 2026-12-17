# RAAH offline UK data

Map, routing and search packs for the RAAH Android app. **This repository holds data only — no app code.**

The packs are published on the [`map-data-latest` release](https://github.com/786khurramq/raah-data/releases/tag/map-data-latest).
In RAAH, set **Settings › Offline UK data › Data source** to:

```
https://github.com/786khurramq/raah-data/releases/download/map-data-latest/manifest.json
```

then tap **Find data**. Large files are split into parts; RAAH downloads, checks (SHA-256) and joins them itself.

## Sources and licences

- Map and routing: © OpenStreetMap contributors, available under the [Open Database Licence (ODbL)](https://opendatacommons.org/licenses/odbl/).
- Postcodes: Contains OS data © Crown copyright and database right; Royal Mail data © Royal Mail copyright and database right; National Statistics data © Crown copyright and database right (OS Code-Point Open, [Open Government Licence](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/)).
