#!/usr/bin/env python3
"""
Extract key module contents for Claude review.
Run: cd ~/CSRE && python3 extract_for_review.py > csre_modules_review.txt
"""
import os

TARGET_FILES = [
    # Phase 3
    "csre/ingestion/vereinsregister.py",
    "csre/ingestion/registergericht_kreis.py",
    "csre/ingestion/diagnose_mapping.py",
    # Phase 4
    "csre/ingestion/freiwilligensurvey.py",
    "csre/ingestion/buergerbegehren.py",
    "csre/ingestion/local_media.py",
    # Validation & Diagnostics
    "csre/validate_cei.py",
    "csre/diagnose_cei_dimensions.py",
    # Updated orchestrator & scoring
    "csre/run_csre.py",
    "csre/models/scoring_cei.py",
    # Updated dashboard integration
    "csre/dashboard_pages.py",
    # Updated main scoring
    "models/scoring.py",
    # Updated main dashboard
    "dashboard.py",
    # Diagnostic output docs
    "Documents/cei_dimension_diagnostics.md",
    "output/cei_dimension_diagnostics.md",
]

SEP = "=" * 78

for path in TARGET_FILES:
    print(SEP)
    print(f"FILE: {path}")
    if os.path.isfile(path):
        size = os.path.getsize(path)
        print(f"SIZE: {size:,} bytes")
        print(SEP)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                print(f.read())
        except Exception as e:
            print(f"[ERROR reading file: {e}]")
    else:
        print(f"[FILE NOT FOUND]")
        print(SEP)
    print()
    print()

print(SEP)
print("END OF EXTRACTION")
print(SEP)
