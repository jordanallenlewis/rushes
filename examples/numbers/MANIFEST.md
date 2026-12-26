# Example numbers: provenance and licence

Small tables for [data pictures](../../docs/stages/data-pictures.md). All are works of the United States government, which are in
the public domain. Fetched on 2026-12-25; columns were chosen and renamed, and no value was changed except as said here.

| File | What | Source |
|---|---|---|
| `temperature.csv` | Global mean surface temperature per year, 1880 to 2025, against the 1951 to 1980 average, in °C (column `J-D`) | NASA GISS, GISTEMP v4, https://data.giss.nasa.gov/gistemp/ |
| `carbon-dioxide.csv` | Carbon dioxide in the air at Mauna Loa per year, 1959 to 2025, in parts per million | NOAA Global Monitoring Laboratory, https://gml.noaa.gov/ccgg/trends/data.html (1959 to April 1974: Scripps Institution of Oceanography, as published there) |
| `earthquakes.csv` | Earthquakes of magnitude 8.2 and more, all from 1900 to the day they were fetched (the first is from 1905, the last from 2025): year, place, magnitude. Coordinates to two decimals, magnitude to one | USGS earthquake catalogue, https://earthquake.usgs.gov/fdsnws/event/1/ |
| `hurricane.csv` | Hurricane Sandy, October 2012, every six hours: place, wind, and how far from its middle the wind was at least 34 knots (the widest of the four quarters, nautical miles made kilometres) | NOAA National Hurricane Center, HURDAT2, https://www.nhc.noaa.gov/data/#hurdat |

```
ff861f260821b2b8a0d7bc0daf452fd5c9a1cb51d59057040be771bab11d7594  carbon-dioxide.csv
d7bd4cba9e6407883ed5aa466ec6911cb40017f060c2b1a66fd4aacb43934859  earthquakes.csv
d3a8a4eb23548c4a67bcf389f915e1e78069166bcd786a548593188d71f344e2  hurricane.csv
ad9562467dd1bba3ce388d1f7350d7dc1ac0c836d6607ec5ca4f15425c410dd7  temperature.csv
```
