"""
Bulk extraction of land-profile variables to CSV (one row per place and year,
one column per variable): the raw dataset for analysis and ML training.

Examples (run from the backend/ folder):
    python scripts/extract_land_profiles.py --regions --years 2020 2024
    python scripts/extract_land_profiles.py --points my_points.csv --years 2023

A points file needs columns: lat, lon (and optionally name, label, ...).
Extra columns are copied to the output, so labels for ML travel with the data.
"""

import argparse
import csv
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

import backend          # noqa: E402  (initialises Earth Engine)
import land_profile     # noqa: E402

DEFAULT_OUT = os.path.join(BACKEND, "data", "exports")


def region_names():
    return [r["name"] if isinstance(r, dict) else r for r in backend.list_regions_morocco()]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--regions", action="store_true", help="all 12 regions")
    target.add_argument("--points", help="CSV file with lat, lon columns")
    parser.add_argument("--years", type=int, nargs="+", default=[2024], help="one year, or a start and end year")
    parser.add_argument("--out", help="output CSV path")
    args = parser.parse_args()

    years = list(range(args.years[0], args.years[-1] + 1)) if len(args.years) == 2 else args.years

    if args.regions:
        places = [{"region": name} for name in region_names()]
        default_name = "land_profiles_regions.csv"
    else:
        with open(args.points, newline="", encoding="utf-8") as f:
            places = list(csv.DictReader(f))
        default_name = f"land_profiles_{os.path.splitext(os.path.basename(args.points))[0]}.csv"

    out_path = args.out or os.path.join(DEFAULT_OUT, default_name)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    rows = []
    total = len(places) * len(years)
    for i, place in enumerate(places):
        for year in years:
            n = len(rows) + 1
            if "region" in place:
                print(f"[{n}/{total}] region {place['region']} {year}")
                profile = land_profile.region_profile(place["region"], year)
                row = land_profile.profile_to_wide_row(profile)
            else:
                lat, lon = float(place["lat"]), float(place["lon"])
                print(f"[{n}/{total}] point {lat:.4f},{lon:.4f} {year}")
                profile = land_profile.point_profile(lat, lon, year)
                extras = {k: v for k, v in place.items() if k not in ("lat", "lon")}
                row = {**extras, **land_profile.profile_to_wide_row(profile)}
            rows.append(row)

    fieldnames = list(dict.fromkeys(k for row in rows for k in row))
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"✅ {len(rows)} rows written to {out_path}")


if __name__ == "__main__":
    main()
