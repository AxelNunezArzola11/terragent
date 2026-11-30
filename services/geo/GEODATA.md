# Geodata Sources (`services/geo`)

- Primary offline gazetteer: curated Natural Earth-aligned built-in records (`services/geo/gazetteer.py`), public domain (CC0 / Natural Earth terms), zero network dependency.
- Covers global countries, states/provinces (including Oaxaca, Mexico), municipalities, and the OB-2 10-toponym benchmark (`Mexico City`, `São Paulo`, `Nairobi`, `Reykjavik`, `Ushuaia`, `Lima`, `Victoria` [3 ties], `Springfield` [3 ties], `Wellington`, `Sucre`).
- Alternative documented: GeoNames `cities500` / `allCountries` dump (CC-BY 4.0) if sub-municipality village resolution is needed in post-MVP pilot.
- Rejected as primary: Public Nominatim API (ODbL share-alike, 1 req/s rate limit, bulk/scheduled usage prohibited).
