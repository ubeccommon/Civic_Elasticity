"""
Registergericht → Kreis AGS mapping for OffeneRegister VR entries.

Provides three tiers of geographic resolution:
  1. Gemeinde-level city → Kreis AGS (from PLZ concordance CSV)
  2. Registergericht (court) → Kreis AGS (hardcoded, ~150 courts)
  3. XJustiz court code → Kreis AGS (from company_number prefix)

Usage:
    mapping = build_comprehensive_mapping(plz_csv_path)
    ags = resolve_kreis(record, mapping)
"""
import csv
import io
import json
import re
from pathlib import Path

import requests


# ── PLZ CSV download ──────────────────────────────────────────────

PLZ_CSV_URLS = [
    # SDD-Aggregator (GitHub, reliable)
    "https://raw.githubusercontent.com/socialdistancingdashboard/"
    "SDD-Aggregator/master/zuordnung_plz_ort_landkreis.csv",
    # suche-postleitzahl.org (sometimes offline)
    "https://downloads.suche-postleitzahl.org/v2/public/zuordnung_plz_ort.csv",
]


def ensure_plz_csv(data_dir: Path) -> Path | None:
    """Download PLZ concordance CSV if not already cached.

    We need the raw CSV (not just the JSON cache) because
    the `ort` column provides Gemeinde→Kreis mapping.
    """
    # Check multiple possible filenames
    for name in ["zuordnung_plz_ort.csv", "zuordnung_plz_ort_landkreis.csv",
                 "plz_ort_kreis.csv"]:
        path = data_dir / name
        if path.exists():
            return path

    # Download
    for url in PLZ_CSV_URLS:
        try:
            print(f"  Downloading PLZ Gemeinde concordance...")
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()
            path = data_dir / "zuordnung_plz_ort.csv"
            with open(path, "wb") as f:
                f.write(resp.content)
            print(f"  ✓ Saved PLZ concordance CSV ({len(resp.content) // 1024} KB)")
            return path
        except Exception as e:
            print(f"  ⚠ Failed to download from {url[:60]}...: {e}")
            continue

    print("  ⚠ Could not download PLZ concordance CSV")
    return None


# ── Tier 1: Gemeinde→Kreis from PLZ concordance ──────────────────

def load_gemeinde_to_kreis(plz_csv_path: Path) -> dict:
    """Build {city_lower: ags_5digit} from PLZ concordance CSV.

    The suche-postleitzahl.org CSV has columns: plz, ort, bundesland, landkreis, ags
    The 'ort' column contains Gemeinde/Stadt names.
    The 'ags' column is 8-digit Gemeinde code; first 5 digits = Kreis AGS.

    This gives us ~11K Ort→Kreis entries (vs 644 from just Kreis names).
    """
    mapping = {}
    if not plz_csv_path.exists():
        return mapping

    with open(plz_csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ort = row.get("ort", "").strip()
            ags = row.get("ags", "").strip()
            landkreis = row.get("landkreis", "").strip()

            if not ags or len(ags) < 5:
                continue
            kreis_ags = ags[:5]

            # Map the Ort (city/town) name
            if ort:
                key = ort.lower()
                mapping[key] = kreis_ags

                # Also add without parenthetical suffixes:
                # "Frankfurt am Main" → "frankfurt am main"
                # "Freiburg im Breisgau" → "freiburg im breisgau" + "freiburg"
                if " im " in key or " am " in key or " an " in key:
                    short = re.split(r' (?:im|am|an) ', key)[0]
                    if short not in mapping:
                        mapping[short] = kreis_ags

                # Strip common suffixes: "/Oder", "/Saale", etc.
                if "/" in key:
                    base = key.split("/")[0].strip()
                    if base and base not in mapping:
                        mapping[base] = kreis_ags

            # Also map the Landkreis name itself
            if landkreis:
                lk_key = landkreis.lower().strip()
                mapping[lk_key] = kreis_ags
                # Strip "Landkreis " prefix
                for prefix in ["landkreis ", "kreis "]:
                    if lk_key.startswith(prefix):
                        mapping[lk_key[len(prefix):]] = kreis_ags

    return mapping


# ── Tier 2: Registergericht → Kreis AGS ──────────────────────────
#
# German Registergerichte (district courts) that handle the Vereinsregister.
# Mapped to their PRIMARY Kreis AGS. For courts covering multiple Kreise,
# we map to the Kreis where the court itself is located.
#
# Note: Some Bundesländer centralize VR at Landgericht-seat Amtsgerichte.
# The registered_office field disambiguates within court districts.
#
# Sources: handelsregister.de, XJustiz Gerichtsverzeichnis, Justizportale
#          der Länder

REGISTERGERICHT_KREIS = {
    # ── Schleswig-Holstein (01) ──
    "flensburg":       "01001",
    "kiel":            "01002",
    "lübeck":          "01003",
    "neumünster":      "01004",
    "pinneberg":       "01056",
    "ahrensburg":      "01062",  # Stormarn
    "husum":           "01054",  # Nordfriesland
    "itzehoe":         "01061",  # Steinburg
    "bad segeberg":    "01060",  # Segeberg
    "reinbek":         "01053",  # Herzogtum Lauenburg
    "niebüll":         "01054",  # Nordfriesland
    "norderstedt":     "01060",  # Segeberg
    "elmshorn":        "01056",  # Pinneberg
    "eutin":           "01055",  # Ostholstein
    "rendsburg":       "01058",  # Rendsburg-Eckernförde
    "schleswig":       "01059",  # Schleswig-Flensburg
    "meldorf":         "01051",  # Dithmarschen
    "plön":            "01057",  # Plön
    "ratzeburg":       "01053",  # Herzogtum Lauenburg
    "schwarzenbek":    "01053",  # Herzogtum Lauenburg

    # ── Hamburg (02) ──
    "hamburg":         "02000",

    # ── Niedersachsen (03) ──
    "braunschweig":    "03101",
    "salzgitter":      "03102",
    "wolfsburg":       "03103",
    "göttingen":       "03159",
    "hannover":        "03241",
    "hildesheim":      "03254",
    "lüneburg":        "03355",
    "oldenburg":       "03403",
    "osnabrück":       "03404",
    "aurich":          "03452",
    "tostedt":         "03353",  # Harburg
    "walsrode":        "03358",  # Heidekreis
    "celle":           "03351",
    "cloppenburg":     "03453",
    "cuxhaven":        "03352",
    "delmenhorst":     "03401",
    "emden":           "03402",
    "gifhorn":         "03151",
    "goslar":          "03153",
    "hameln":          "03252",  # Hameln-Pyrmont
    "helmstedt":       "03154",
    "holzminden":      "03255",
    "nienburg":        "03256",  # Nienburg (Weser)
    "northeim":        "03155",
    "meppen":          "03454",  # Emsland
    "nordenham":       "03461",  # Wesermarsch
    "nordhorn":        "03456",  # Grafschaft Bentheim
    "osterholz-scharmbeck": "03356",  # Osterholz
    "osterode":        "03159",  # Göttingen (merged)
    "peine":           "03157",
    "rinteln":         "03257",  # Schaumburg
    "rotenburg":       "03357",  # Rotenburg (Wümme)
    "stade":           "03359",
    "stadthagen":      "03257",  # Schaumburg
    "uelzen":          "03360",
    "verden":          "03361",
    "wilhelmshaven":   "03405",
    "wolfenbüttel":    "03158",
    "wittmund":        "03462",
    "leer":            "03457",
    "vechta":          "03460",
    "diepholz":        "03251",
    "bersenbrück":     "03459",  # Osnabrück Land
    "papenburg":       "03454",  # Emsland

    # ── Bremen (04) ──
    "bremen":          "04011",
    "bremerhaven":     "04012",

    # ── Nordrhein-Westfalen (05) ──
    "düsseldorf":      "05111",
    "duisburg":        "05112",
    "essen":           "05113",
    "krefeld":         "05114",
    "mönchengladbach": "05116",
    "mülheim":         "05117",  # Mülheim an der Ruhr
    "mülheim an der ruhr": "05117",
    "oberhausen":      "05119",
    "remscheid":       "05120",
    "solingen":        "05122",
    "wuppertal":       "05124",
    "kleve":           "05154",
    "mettmann":        "05158",
    "neuss":           "05162",  # Rhein-Kreis Neuss
    "viersen":         "05166",
    "wesel":           "05170",
    "bonn":            "05314",
    "köln":            "05315",
    "leverkusen":      "05316",
    "aachen":          "05334",  # Städteregion Aachen
    "düren":           "05358",
    "bergheim":        "05362",  # Rhein-Erft-Kreis
    "euskirchen":      "05366",
    "gummersbach":     "05374",  # Oberbergischer Kreis
    "siegburg":        "05382",  # Rhein-Sieg-Kreis
    "bottrop":         "05512",
    "gelsenkirchen":   "05513",
    "münster":         "05515",
    "borken":          "05554",
    "coesfeld":        "05558",
    "recklinghausen":  "05562",
    "steinfurt":       "05566",
    "warendorf":       "05570",
    "bielefeld":       "05711",
    "gütersloh":       "05754",
    "herford":         "05758",
    "höxter":          "05762",
    "lemgo":           "05766",  # Lippe
    "detmold":         "05766",  # Lippe
    "minden":          "05770",  # Minden-Lübbecke
    "paderborn":       "05774",
    "bochum":          "05911",
    "dortmund":        "05913",
    "hagen":           "05914",
    "hamm":            "05915",
    "herne":           "05916",
    "arnsberg":        "05958",  # Hochsauerlandkreis
    "iserlohn":        "05962",  # Märkischer Kreis
    "olpe":            "05966",
    "lüdenscheid":     "05962",  # Märkischer Kreis
    "siegen":          "05970",  # Siegen-Wittgenstein
    "soest":           "05974",
    "unna":            "05978",
    "bad oeynhausen":  "05770",  # Minden-Lübbecke
    "kerpen":          "05362",  # Rhein-Erft-Kreis
    "bergisch gladbach": "05378",  # Rheinisch-Bergischer Kreis
    "wipperfürth":     "05374",  # Oberbergischer Kreis
    "schleiden":       "05366",  # Euskirchen
    "heinsberg":       "05370",
    "jülich":          "05358",  # Düren
    "nettetal":        "05166",  # Viersen
    "erkelenz":        "05370",  # Heinsberg

    # ── Hessen (06) ──
    "darmstadt":       "06411",
    "frankfurt":       "06412",
    "frankfurt am main": "06412",
    "offenbach":       "06413",  # kreisfreie Stadt
    "offenbach am main": "06413",
    "wiesbaden":       "06414",
    "kassel":          "06611",
    "gießen":          "06531",
    "marburg":         "06534",  # Marburg-Biedenkopf
    "limburg":         "06533",  # Limburg-Weilburg
    "limburg a. d. lahn": "06533",
    "wetzlar":         "06532",  # Lahn-Dill-Kreis
    "fulda":           "06631",
    "hanau":           "06435",  # Main-Kinzig-Kreis
    "bad homburg":     "06434",  # Hochtaunuskreis
    "bad homburg v. d. höhe": "06434",
    "friedberg":       "06440",  # Wetteraukreis
    "friedberg (hessen)": "06440",
    "korbach":         "06635",  # Waldeck-Frankenberg
    "fritzlar":        "06634",  # Schwalm-Eder-Kreis
    "bad hersfeld":    "06632",  # Hersfeld-Rotenburg
    "eschwege":        "06636",  # Werra-Meißner-Kreis
    "königstein":      "06434",  # Hochtaunuskreis
    "idstein":         "06439",  # Rheingau-Taunus
    "rüdesheim":       "06439",  # Rheingau-Taunus
    "usingen":         "06434",  # Hochtaunuskreis
    "seligenstadt":    "06438",  # Offenbach Land
    "dillenburg":      "06532",  # Lahn-Dill-Kreis
    "büdingen":        "06440",  # Wetteraukreis
    "alsfeld":         "06535",  # Vogelsbergkreis
    "groß-gerau":      "06433",
    "bensheim":        "06431",  # Bergstraße
    "dieburg":         "06432",  # Darmstadt-Dieburg
    "lampertheim":     "06431",  # Bergstraße
    "michelstadt":     "06437",  # Odenwaldkreis
    "bad schwalbach":  "06439",  # Rheingau-Taunus-Kreis

    # ── Rheinland-Pfalz (07) ──
    "koblenz":         "07111",
    "trier":           "07211",
    "mainz":           "07315",
    "ludwigshafen":    "07314",
    "ludwigshafen am rhein": "07314",
    "kaiserslautern":  "07312",
    "zweibrücken":     "07320",
    "landau":          "07313",  # kreisfreie Stadt
    "landau in der pfalz": "07313",
    "pirmasens":       "07317",
    "speyer":          "07318",
    "frankenthal":     "07311",
    "worms":           "07319",
    "neustadt":        "07316",  # a. d. Weinstraße
    "neustadt an der weinstraße": "07316",
    "bad neuenahr-ahrweiler": "07131",  # Ahrweiler
    "bad kreuznach":   "07133",
    "montabaur":       "07143",  # Westerwaldkreis
    "neuwied":         "07138",
    "cochem":          "07135",  # Cochem-Zell
    "mayen":           "07137",  # Mayen-Koblenz
    "simmern":         "07140",  # Rhein-Hunsrück-Kreis
    "andernach":       "07137",  # Mayen-Koblenz
    "linz":            "07138",  # Neuwied
    "sinzig":          "07131",  # Ahrweiler
    "altenkirchen":    "07132",
    "betzdorf":        "07132",  # Altenkirchen
    "bitburg":         "07232",  # Eifelkreis Bitburg-Prüm
    "prüm":            "07232",
    "daun":            "07233",  # Vulkaneifel
    "bernkastel-kues": "07231",  # Bernkastel-Wittlich
    "wittlich":        "07231",
    "hermeskeil":      "07235",  # Trier-Saarburg
    "saarburg":        "07235",  # Trier-Saarburg
    "alzey":           "07331",  # Alzey-Worms
    "bad dürkheim":    "07332",
    "germersheim":     "07334",
    "grünstadt":       "07332",  # Bad Dürkheim
    "kusel":           "07336",
    "rockenhausen":    "07333",  # Donnersbergkreis
    "kirchheimbolanden": "07333",
    "kandel":          "07334",  # Germersheim

    # ── Baden-Württemberg (08) ──
    "stuttgart":       "08111",
    "mannheim":        "08222",
    "karlsruhe":       "08212",
    "freiburg":        "08311",
    "freiburg im breisgau": "08311",
    "heidelberg":      "08221",
    "heilbronn":       "08121",
    "pforzheim":       "08231",
    "ulm":             "08421",
    "reutlingen":      "08415",
    "tübingen":        "08416",
    "konstanz":        "08335",
    "ravensburg":      "08436",
    "aalen":           "08136",  # Ostalbkreis
    "ellwangen":       "08136",  # Ostalbkreis
    "schwäbisch gmünd": "08136",  # Ostalbkreis
    "ludwigsburg":     "08118",
    "böblingen":       "08115",
    "esslingen":       "08116",
    "göppingen":       "08117",
    "waiblingen":      "08119",  # Rems-Murr-Kreis
    "backnang":        "08119",  # Rems-Murr-Kreis
    "schwäbisch hall":  "08127",
    "crailsheim":      "08127",  # Schwäbisch Hall
    "künzelsau":       "08126",  # Hohenlohekreis
    "öhringen":        "08126",  # Hohenlohekreis
    "bad mergentheim": "08128",  # Main-Tauber-Kreis
    "tauberbischofsheim": "08128",
    "mosbach":         "08225",  # Neckar-Odenwald-Kreis
    "buchen":          "08225",
    "sinsheim":        "08226",  # Rhein-Neckar-Kreis
    "weinheim":        "08226",
    "wiesloch":        "08226",
    "rastatt":         "08216",
    "bühl":            "08216",  # Rastatt
    "ettlingen":       "08215",  # Karlsruhe Land
    "bruchsal":        "08215",
    "calw":            "08235",
    "nagold":          "08235",  # Calw
    "freudenstadt":    "08237",
    "horb":            "08237",  # Freudenstadt
    "münsingen":       "08415",  # Reutlingen
    "bad urach":       "08415",
    "balingen":        "08417",  # Zollernalbkreis
    "hechingen":       "08417",
    "rottweil":        "08325",
    "villingen-schwenningen": "08326",  # Schwarzwald-Baar-Kreis
    "donaueschingen":  "08326",
    "tuttlingen":      "08327",
    "emmendingen":     "08316",
    "lörrach":         "08336",
    "schopfheim":      "08336",  # Lörrach
    "müllheim":        "08315",  # Breisgau-Hochschwarzwald
    "waldshut-tiengen": "08337",  # Waldshut
    "bad säckingen":   "08337",
    "offenburg":       "08317",  # Ortenaukreis
    "lahr":            "08317",
    "kehl":            "08317",
    "wolfach":         "08317",  # Ortenaukreis
    "überlingen":      "08435",  # Bodenseekreis
    "friedrichshafen": "08435",
    "tettnang":        "08435",
    "biberach":        "08426",  # Biberach
    "riedlingen":      "08426",
    "ehingen":         "08425",  # Alb-Donau-Kreis
    "laupheim":        "08426",  # Biberach
    "sigmaringen":     "08437",
    "bad saulgau":     "08437",  # Sigmaringen
    "wangen":          "08436",  # Ravensburg
    "bad waldsee":     "08436",
    "nürtingen":       "08116",  # Esslingen
    "kirchheim unter teck": "08116",
    "leonberg":        "08115",  # Böblingen
    "sindelfingen":    "08115",
    "herrenberg":      "08115",
    "vaihingen":       "08118",  # Ludwigsburg
    "marbach":         "08118",
    "besigheim":       "08118",
    "mühlacker":       "08236",  # Enzkreis
    "heidenheim":      "08135",

    # ── Bayern (09) ──
    "münchen":         "09162",
    "nürnberg":        "09564",
    "augsburg":        "09761",
    "regensburg":      "09362",
    "würzburg":        "09663",
    "ingolstadt":      "09161",
    "bamberg":         "09461",
    "bayreuth":        "09462",
    "coburg":          "09463",
    "erlangen":        "09562",
    "fürth":           "09563",
    "hof":             "09464",
    "schweinfurt":     "09662",
    "amberg":          "09361",
    "ansbach":         "09561",
    "aschaffenburg":   "09661",
    "landshut":        "09261",
    "passau":          "09262",
    "straubing":       "09263",
    "deggendorf":      "09271",
    "kempten":         "09763",
    "kaufbeuren":      "09762",
    "memmingen":       "09764",
    "rosenheim":       "09163",  # kreisfreie Stadt
    "traunstein":      "09189",
    "weilheim":        "09190",  # Weilheim-Schongau
    "garmisch-partenkirchen": "09180",
    "wolfratshausen":  "09173",  # Bad Tölz-Wolfratshausen
    "miesbach":        "09182",
    "starnberg":       "09188",
    "dachau":          "09174",
    "ebersberg":       "09175",
    "erding":          "09177",
    "freising":        "09178",
    "fürstenfeldbruck": "09179",
    "landsberg":       "09181",  # Landsberg am Lech
    "mühldorf":        "09183",  # Mühldorf am Inn
    "neuburg":         "09185",  # Neuburg-Schrobenhausen
    "pfaffenhofen":    "09186",  # Pfaffenhofen a.d.Ilm
    "weiden":          "09363",  # Weiden i.d.OPf.
    "schwandorf":      "09376",
    "tirschenreuth":   "09377",
    "neumarkt":        "09373",  # Neumarkt i.d.OPf.
    "cham":            "09372",
    "kelheim":         "09273",
    "dingolfing":      "09279",  # Dingolfing-Landau
    "pfarrkirchen":    "09277",  # Rottal-Inn
    "freyung":         "09272",  # Freyung-Grafenau
    "regen":           "09276",
    "zwiesel":         "09276",  # Regen
    "forchheim":       "09474",
    "kronach":         "09476",
    "kulmbach":        "09477",
    "lichtenfels":     "09478",
    "wunsiedel":       "09479",
    "aichach":         "09771",  # Aichach-Friedberg
    "dillingen":       "09773",  # Dillingen a.d.Donau
    "donauwörth":      "09779",  # Donau-Ries
    "günzburg":        "09774",
    "krumbach":        "09774",  # Günzburg
    "lindau":          "09776",
    "marktoberdorf":   "09777",  # Ostallgäu
    "mindelheim":      "09778",  # Unterallgäu
    "nördlingen":      "09779",  # Donau-Ries
    "neu-ulm":         "09775",
    "sonthofen":       "09780",  # Oberallgäu
    "bad tölz":        "09173",
    "altötting":       "09171",
    "berchtesgaden":   "09172",  # Berchtesgadener Land
    "laufen":          "09172",
    "wasserburg":      "09163",  # Rosenheim Land
    "gemünden":        "09677",  # Main-Spessart
    "kitzingen":       "09675",
    "obernburg":       "09676",  # Miltenberg
    "bad kissingen":   "09672",
    "haßfurt":         "09674",  # Haßberge
    "bad neustadt":    "09673",  # Rhön-Grabfeld
    "ochsenfurt":      "09679",  # Würzburg Land
    "hersbruck":       "09574",  # Nürnberger Land
    "lauf":            "09574",
    "neustadt a.d.aisch": "09575",
    "schwabach":       "09565",
    "weißenburg":      "09577",  # Weißenburg-Gunzenhausen
    "hilpoltstein":    "09576",  # Roth
    "erlangen-höchstadt": "09572",

    # ── Saarland (10) ──
    "saarbrücken":     "10041",
    "st. ingbert":     "10045",  # Saarpfalz-Kreis
    "homburg":         "10045",  # Saarpfalz-Kreis
    "st. wendel":      "10046",
    "merzig":          "10042",  # Merzig-Wadern
    "saarlouis":       "10044",
    "neunkirchen":     "10043",
    "völklingen":      "10041",  # Saarbrücken
    "ottweiler":       "10043",  # Neunkirchen
    "lebach":          "10044",  # Saarlouis
    "wadern":          "10042",  # Merzig-Wadern

    # ── Berlin (11) ──
    "berlin":          "11000",
    "charlottenburg":  "11000",
    "berlin (charlottenburg)": "11000",

    # ── Brandenburg (12) ──
    "potsdam":         "12054",
    "cottbus":         "12052",
    "frankfurt (oder)": "12053",
    "frankfurt/oder":  "12053",
    "neuruppin":       "12065",  # Ostprignitz-Ruppin
    "brandenburg an der havel": "12051",

    # ── Mecklenburg-Vorpommern (13) ──
    "rostock":         "13003",
    "schwerin":        "13004",
    "neubrandenburg":  "13071",  # Mecklenburgische Seenplatte
    "stralsund":       "13073",  # Vorpommern-Rügen
    "greifswald":      "13075",  # Vorpommern-Greifswald
    "güstrow":         "13072",  # Landkreis Rostock
    "wismar":          "13074",  # Nordwestmecklenburg
    "waren":           "13071",  # Mecklenburgische Seenplatte
    "bad doberan":     "13072",  # Landkreis Rostock
    "parchim":         "13076",  # Ludwigslust-Parchim
    "ludwigslust":     "13076",

    # ── Sachsen (14) ──
    "dresden":         "14612",
    "leipzig":         "14713",
    "chemnitz":        "14511",
    "zwickau":         "14524",
    "bautzen":         "14625",
    "görlitz":         "14626",
    "freiberg":        "14522",  # Mittelsachsen
    "plauen":          "14523",  # Vogtlandkreis
    "pirna":           "14628",  # Sächsische Schweiz-Osterzgebirge
    "meißen":          "14627",
    "torgau":          "14730",  # Nordsachsen
    "grimma":          "14729",  # Leipzig Land
    "annaberg-buchholz": "14521",  # Erzgebirgskreis
    "aue":             "14521",
    "stollberg":       "14521",
    "döbeln":          "14522",  # Mittelsachsen
    "dippoldiswalde":  "14628",
    "riesa":           "14627",  # Meißen
    "hoyerswerda":     "14625",  # Bautzen
    "eilenburg":       "14730",  # Nordsachsen
    "oschatz":         "14730",
    "delitzsch":       "14730",
    "borna":           "14729",  # Leipzig Land

    # ── Sachsen-Anhalt (15) ──
    "magdeburg":       "15003",
    "halle":           "15002",
    "halle (saale)":   "15002",
    "dessau":          "15001",  # Dessau-Roßlau
    "dessau-roßlau":   "15001",
    "stendal":         "15090",
    "halberstadt":     "15085",  # Harz
    "wernigerode":     "15085",
    "naumburg":        "15088",  # Burgenlandkreis
    "merseburg":       "15088",  # Burgenlandkreis
    "sangerhausen":    "15087",  # Mansfeld-Südharz
    "aschersleben":    "15089",  # Salzlandkreis
    "bernburg":        "15089",
    "schönebeck":      "15089",  # Salzlandkreis
    "wittenberg":      "15091",
    "bitterfeld":      "15082",  # Anhalt-Bitterfeld
    "köthen":          "15082",
    "burg":            "15086",  # Jerichower Land
    "salzwedel":       "15081",  # Altmarkkreis Salzwedel
    "gardelegen":      "15081",

    # ── Thüringen (16) ──
    "erfurt":          "16051",
    "gera":            "16052",
    "jena":            "16053",
    "weimar":          "16055",
    "suhl":            "16054",
    "gotha":           "16067",
    "nordhausen":      "16062",
    "eisenach":        "16056",
    "mühlhausen":      "16064",  # Unstrut-Hainich-Kreis
    "sondershausen":   "16065",  # Kyffhäuserkreis
    "meiningen":       "16066",  # Schmalkalden-Meiningen
    "rudolstadt":      "16073",  # Saalfeld-Rudolstadt
    "saalfeld":        "16073",
    "altenburg":       "16077",  # Altenburger Land
    "greiz":           "16076",
    "sonneberg":       "16072",
    "arnstadt":        "16070",  # Ilm-Kreis
    "bad salzungen":   "16063",  # Wartburgkreis
    "hildburghausen":  "16069",
    "schmalkalden":    "16066",
    "pößneck":         "16075",  # Saale-Orla-Kreis
    "lobenstein":      "16075",
    "stadtroda":       "16074",  # Saale-Holzland-Kreis
    "sömmerda":        "16068",
    "apolda":          "16071",  # Weimarer Land
    "heiligenstadt":   "16061",  # Eichsfeld
    "worbis":          "16061",
}


# ── Tier 3: XJustiz court code → Kreis AGS ───────────────────────
#
# company_number format: "K1101R_VR30468" or "R3101R3104_HRB123PI"
# The first code (e.g. K1101) is the XJustiz ID of the court.
#
# We map the ~40 most common court code prefixes.

XJUSTIZ_TO_KREIS = {
    # Hamburg
    "K1101":  "02000",
    # Bremen
    "H1101":  "04011",
    # Berlin
    "D3410":  "11000",   # AG Charlottenburg
    # München
    "Y1201":  "09162",
    # Nürnberg
    "Y1301":  "09564",
    # Augsburg
    "Y1101":  "09761",
    # Stuttgart
    "R3201":  "08111",
    # Mannheim
    "R3103":  "08222",
    # Freiburg
    "R3301":  "08311",
    # Düsseldorf
    "R2101":  "05111",
    # Köln
    "R2501":  "05315",
    # Frankfurt
    "V1101":  "06412",
    # Darmstadt
    "V1401":  "06411",
    # Hannover
    "P1101":  "03241",
    # Saarbrücken
    "T1101":  "10041",
    # Dresden
    "U1201":  "14612",
    # Leipzig
    "U1301":  "14713",
    # Magdeburg
    "W1210":  "15003",
    # Erfurt
    "G1310":  "16051",
    # Jena
    "G1320":  "16053",
    # Rostock
    "N1110":  "13003",
    # Schwerin
    "N1120":  "13004",
    # Potsdam
    "F1130":  "12054",
    # Cottbus
    "F1120":  "12052",
    # Mainz
    "S1301":  "07315",
    # Koblenz
    "S1101":  "07111",
    # Trier
    "S1201":  "07211",
    # Kiel
    "B1101":  "01002",
    # Lübeck
    "B1102":  "01003",
    # Flensburg
    "B1103":  "01001",
}


# ── Resolution functions ──────────────────────────────────────────

def build_comprehensive_mapping(plz_csv_path: Path = None,
                                 db_mapping: dict = None,
                                 data_dir: Path = None) -> dict:
    """Build merged city→Kreis mapping from all sources.

    Priority: DB mapping > Gemeinde from PLZ CSV > Registergericht table
    (more specific wins)

    Returns: {city_lower: ags_5digit}
    """
    mapping = {}

    # Layer 1: Registergericht names (lowest priority)
    mapping.update(REGISTERGERICHT_KREIS)

    # Layer 2: Gemeinde from PLZ concordance
    if plz_csv_path is None and data_dir is not None:
        plz_csv_path = ensure_plz_csv(data_dir)

    if plz_csv_path and plz_csv_path.exists():
        gemeinde = load_gemeinde_to_kreis(plz_csv_path)
        mapping.update(gemeinde)
        print(f"  Loaded {len(gemeinde):,} Gemeinde→Kreis from PLZ concordance")
    else:
        print("  ⚠ No PLZ CSV available — using Registergericht mapping only")

    # Layer 3: DB region names (highest priority — authoritative)
    if db_mapping:
        mapping.update(db_mapping)

    return mapping


def extract_court_code(company_number: str) -> str | None:
    """Extract XJustiz court code from company_number.

    Format: "K1101R_VR30468" → "K1101"
            "R3101R3104_HRB123PI" → "R3101"
    """
    if not company_number:
        return None
    # Match leading letter + digits before 'R' or '_'
    m = re.match(r'^([A-Z]\d{4})', company_number)
    return m.group(1) if m else None


def resolve_kreis(record: dict, city_mapping: dict,
                  plz_to_kreis: dict) -> tuple[str | None, str]:
    """Resolve a VR record to its Kreis AGS using all strategies.

    Returns: (ags_5digit or None, strategy_name)
    """
    attrs = record.get("all_attributes", {})

    # Strategy 1: PLZ from registered_address
    addr = record.get("registered_address", "")
    if isinstance(addr, dict):
        plz = addr.get("postal_code", "")
        if not (plz and len(plz) == 5 and plz.isdigit()):
            plz = None
            street = addr.get("street_address", "")
            if isinstance(street, str):
                m = re.search(r'\b(\d{5})\b', street)
                plz = m.group(1) if m else None
    elif isinstance(addr, str):
        m = re.search(r'\b(\d{5})\b', addr)
        plz = m.group(1) if m else None
    else:
        plz = None

    if plz and plz in plz_to_kreis:
        return plz_to_kreis[plz], "plz"

    # Strategy 2: registered_office → comprehensive city mapping
    city = attrs.get("registered_office", "")
    if city:
        key = city.lower().strip()
        ags = city_mapping.get(key)
        if ags:
            return ags, "city"

        # Try with common suffixes stripped
        for suffix in [" (oldb)", " (oldb.)", " (westf.)", " (westf)",
                       " (han.)", " (han)", " b.", " i.", " a."]:
            if key.endswith(suffix):
                short = key[:-len(suffix)].strip()
                ags = city_mapping.get(short)
                if ags:
                    return ags, "city_short"

        # Try stripping everything after last comma/parenthesis
        for sep in [",", "("]:
            if sep in key:
                short = key[:key.index(sep)].strip()
                ags = city_mapping.get(short)
                if ags:
                    return ags, "city_short"

    # Strategy 3: registrar field → Registergericht mapping
    registrar = attrs.get("registrar", "")
    if registrar:
        key = registrar.lower().strip()
        ags = city_mapping.get(key)
        if ags:
            return ags, "registrar"

    # Strategy 4: XJustiz court code from company_number
    cn = record.get("company_number", "")
    court_code = extract_court_code(cn)
    if court_code and court_code in XJUSTIZ_TO_KREIS:
        return XJUSTIZ_TO_KREIS[court_code], "xjustiz"

    return None, "none"
