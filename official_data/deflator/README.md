# GDP deflator, Germany

Price index of the gross domestic product (implicit deflator), 2020 = 100, **national currency**. `p` = provisional.

| | |
|---|---|
| Source | Eurostat, dataset `nama_10_gdp`, `geo=DE`, `na_item=B1GQ`, `unit=PD20_NAC` |
| Data updated | 23.12.2026, 11:00 |
| Read | 26.12.2026, values copied into `gdp_deflator_de.csv` (not an original file of Eurostat) |
| Address | <https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nama_10_gdp?format=JSON&geo=DE&unit=PD20_NAC&na_item=B1GQ> |
| Credit | Source: Eurostat. Reuse with credit; the MIT licence of the code does not apply |

**Use `PD20_NAC`, not `PD20_EUR`.** Before 1999 the EUR series is converted from D-Mark at the yearly exchange rate and
moves with it (1995: 77.4 instead of 74.2). From 1999 both are the same.

**Checked** on 26.12.2026: the yearly change agrees with the deflator of the International Monetary Fund (FRED series
`NGDPDIXDEA`) within 0.001 percentage points in every year from 1996 to 2025.

**Limit.** One index for all of Germany. There is no official deflator per Kreis, so differences in price changes between
regions stay in the real values.

Read by `csre/models/panel.py`.
