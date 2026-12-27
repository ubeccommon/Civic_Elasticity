# Official totals of the elections since 1990

`official_totals.csv` lists every Bundestag, European and Landtag election in Germany from 1990 to 2026: 10 + 7 + 136.
It is the register for `csre/ingestion/turnout_panel.py`, which compares every election with these totals.

| Column | Meaning |
|---|---|
| `type` | `btw` Bundestag, `eu` European Parliament, `ltw` Landtag, Bürgerschaft or Abgeordnetenhaus |
| `land` | two digits of the Land, empty for Germany |
| `min_age` | minimum age to vote |
| `eligible`, `voters` | official final result |
| `turnout_percent` | only where the two counts are not available |

**Sources**, read on 27.12.2026:

- Die Bundeswahlleiterin, "Ergebnisse früherer Landtagswahlen" (25.11.2026), "Ergebnisse früherer Europawahlen"
  (12.07.2024) and "Ergebnisse früherer Bundestagswahlen", https://www.bundeswahlleiterin.de. Reuse, also of parts, is
  allowed with credit to the source.
- Turnout of Brandenburg 1990: Landtag Brandenburg, press release 145/2020. Berlin 2021: wahlrecht.de.
- Minimum age 16: Bremen from 2011, Brandenburg from 2014, Hamburg from 2015, Schleswig-Holstein from 2017
  (Bundestag, WD 3-230/20); European election 2024; Baden-Württemberg, Berlin and Mecklenburg-Vorpommern from 2026
  (press reports). All others 18.

Two elections were repeated. Bundestag 2021 stands here with the repeat in parts of Berlin on 11.02.2024, as in the
official series. Berlin 2021 was declared invalid and repeated as a whole on 12.02.2023; both are in the list.
