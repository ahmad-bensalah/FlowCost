"""Rebuild the two seed files the generator uses. Needs network; the pipeline itself never fetches.

    uv run --with ijson python scripts/snapshot_seed.py

1. src/flowcost/seed/footfall_profile.json
   - airports: monthly passenger index and year-on-year growth, fitted on Eurostat
     `avia_paoc` (France, passengers carried, all flights, monthly);
   - stations: weekday, month and public-holiday indices plus the residual noise, fitted on
     Ile-de-France Mobilites daily rail validations (sum over all stations, 2025-07 to 2026-06).
   Only the fitted coefficients are stored, not the raw series.
2. src/flowcost/seed/aws_prices_eu-west-3.json
   - public On-Demand rates for the usage types the generator and the PR check price,
     from the AWS Price List bulk files (eu-west-3), plus Compute Savings Plans 1-year
     No Upfront rates for the EC2 instance types used.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import re
import statistics
import urllib.request
from collections import defaultdict
from pathlib import Path

import holidays

SEED = Path(__file__).resolve().parents[1] / "src" / "flowcost" / "seed"
EUROSTAT = (
    "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/avia_paoc"
    "?format=JSON&geo=FR&unit=PAS&tra_meas=PAS_CRD&tra_cov=TOTAL&schedule=TOTAL&freq=M&sinceTimePeriod=2023-01"
)
IDFM = (
    "https://data.iledefrance-mobilites.fr/api/explore/v2.1/catalog/datasets/"
    "validations-reseau-ferre-nombre-validations-par-jour-{q}-trimestre/records"
    "?select=jour,sum(nb_vald)%20as%20n&group_by=jour&limit=100"
)
OFFER = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/{svc}/current/eu-west-3/index.json"
EC2 = "https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/ec2-ondemand-without-sec-sel/EU%20(Paris)/Linux/index.json"
SP_INDEX = "https://pricing.us-east-1.amazonaws.com/savingsPlan/v1.0/aws/AWSComputeSavingsPlan/current/region_index.json"
INSTANCE_TYPES = [
    "t3.medium",
    "t3.large",
    "m6i.large",
    "m6i.xlarge",
    "m6i.2xlarge",
    "c6i.xlarge",
    "c6i.2xlarge",
    "g4dn.xlarge",
]
USAGE_TYPES = {
    "AmazonS3": r"EUW3-(TimedStorage-(ByteHrs|SIA-ByteHrs|GIR-ByteHrs)|Requests-Tier1)$",
    "AmazonEKS": r"EUW3-AmazonEKS-Hours:perCluster$",
    "AmazonCloudWatch": r"EUW3-(DataProcessing-Bytes|TimedStorage-ByteHrs)$",
    "AmazonKinesis": r"EUW3-(Storage-ShardHour|PutRequestPayloadUnits)$",
    "AWSDataTransfer": r"EUW3-DataTransfer-Out-Bytes$",
    "AmazonVPC": r"EUW3-PublicIPv4:(IdleAddress|InUseAddress)$",
}


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "flowcost-seed/0.1", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


def airports() -> dict:
    d = json.loads(get(EUROSTAT))
    t = d["dimension"]["time"]["category"]["index"]
    series = {month: d["value"][str(i)] for month, i in t.items() if str(i) in d["value"]}
    by_year: dict[str, dict[int, float]] = defaultdict(dict)
    for month, v in series.items():
        by_year[month[:4]][int(month[5:])] = v
    full = [y for y, m in by_year.items() if len(m) == 12]
    idx = []
    for m in range(1, 13):
        idx.append(statistics.mean(by_year[y][m] / statistics.mean(by_year[y].values()) for y in full))
    growth = sum(by_year[full[-1]].values()) / sum(by_year[full[-2]].values()) - 1
    return {
        "source": EUROSTAT,
        "license": "Eurostat, reuse authorised with acknowledgement of the source (CC BY 4.0)",
        "dataset_updated": d.get("updated"),
        "years_used": full,
        "month_index": [round(x, 4) for x in idx],
        "yoy_growth": round(growth, 4),
    }


def stations() -> dict:
    rows = []
    for q in ("1er", "2eme", "3eme", "4eme"):
        rows += json.loads(get(IDFM.format(q=q)))["results"]
    days = {dt.date.fromisoformat(r["jour"][:10]): float(r["n"]) for r in rows}
    fr = holidays.country_holidays("FR", years=sorted({d.year for d in days}))
    normal = {d: n for d, n in days.items() if d not in fr}
    mean = statistics.mean(normal.values())
    wd = [statistics.mean(n for d, n in normal.items() if d.weekday() == k) / mean for k in range(7)]
    month = []
    for m in range(1, 13):
        vals = [n / (mean * wd[d.weekday()]) for d, n in normal.items() if d.month == m]
        month.append(statistics.mean(vals))
    expected = {d: mean * wd[d.weekday()] * month[d.month - 1] for d in days}
    hol = statistics.mean(days[d] / expected[d] for d in days if d in fr)
    import math

    resid = [math.log(n / expected[d]) for d, n in normal.items()]
    return {
        "source": IDFM.replace("{q}", "<1er|2eme|3eme|4eme>"),
        "license": "Ile-de-France Mobilites open data (ODbL)",
        "first_day": min(days).isoformat(),
        "last_day": max(days).isoformat(),
        "days": len(days),
        "weekday_index": [round(x, 4) for x in wd],
        "month_index": [round(x, 4) for x in month],
        "holiday_index": round(hol, 4),
        "log_noise_sd": round(statistics.pstdev(resid), 4),
    }


def offer_rates() -> dict:
    out = {}
    for svc, pat in USAGE_TYPES.items():
        d = json.loads(get(OFFER.format(svc=svc)))
        for sku, p in d["products"].items():
            ut = p["attributes"].get("usagetype", "")
            if not re.search(pat, ut):
                continue
            for term in d["terms"]["OnDemand"].get(sku, {}).values():
                dims = sorted(term["priceDimensions"].values(), key=lambda x: float(x["beginRange"]))
                out.setdefault(svc, {})[ut] = {
                    "unit": dims[0]["unit"],
                    "rate": float(dims[0]["pricePerUnit"]["USD"]),
                    "description": dims[0]["description"],
                    "publication_date": d.get("publicationDate"),
                }
    return out


def ec2_rates() -> dict:
    d = json.loads(get(EC2))
    region = d["regions"]["EU (Paris)"]
    out = {}
    for rec in region.values():
        it = rec.get("Instance Type")
        if it in INSTANCE_TYPES:
            out[f"EUW3-BoxUsage:{it}"] = {
                "unit": "Hrs",
                "rate": float(rec["price"]),
                "vcpu": int(rec["vCPU"]),
                "memory_gib": float(rec["Memory"].split()[0]),
                "description": f"{it} Linux On-Demand, EU (Paris)",
                "publication_date": d["manifest"]["hawkFilePublicationDate"],
            }
    return out


def savings_plan_rates() -> dict:
    import ijson  # streamed: the regional Savings Plans file is ~220 MB

    idx = json.loads(get(SP_INDEX))
    url = "https://pricing.us-east-1.amazonaws.com" + next(
        r["versionUrl"] for r in idx["regions"] if r["regionCode"] == "eu-west-3"
    )
    plans: dict[str, dict] = {}
    out = {}
    sku = tsku = ut = op = pub = None
    with urllib.request.urlopen(url, timeout=600) as f:
        for prefix, event, value in ijson.parse(f, use_float=True):
            if prefix == "publicationDate":
                pub = value
            elif prefix == "products.item.sku":
                sku = value
            elif prefix == "products.item.productFamily":
                plans.setdefault(sku, {})["productFamily"] = value
            elif prefix.startswith("products.item.attributes.") and event == "string":
                plans.setdefault(sku, {})[prefix.rsplit(".", 1)[1]] = value
            elif prefix == "terms.savingsPlan.item.sku":
                tsku = value
            elif prefix == "terms.savingsPlan.item.rates.item.discountedUsageType":
                ut = value
            elif prefix == "terms.savingsPlan.item.rates.item.discountedOperation":
                op = value
            elif prefix == "terms.savingsPlan.item.rates.item.discountedRate.price":
                p = plans.get(tsku, {})
                if (
                    op == "RunInstances"
                    and p.get("productFamily") == "ComputeSavingsPlans"
                    and p.get("purchaseOption") == "No Upfront"
                    and p.get("purchaseTerm") == "1yr"
                    and ut.startswith("EUW3-BoxUsage:")
                    and ut.split(":", 1)[1] in INSTANCE_TYPES
                ):
                    out[ut] = {
                        "rate": float(value),
                        "plan": "Compute Savings Plans, 1 year, No Upfront",
                        "publication_date": pub,
                    }
    return out


def main() -> None:
    SEED.mkdir(parents=True, exist_ok=True)
    profile = {"fetched": dt.date.today().isoformat(), "airport": airports(), "station": stations()}
    (SEED / "footfall_profile.json").write_text(json.dumps(profile, indent=2) + "\n")
    prices = {
        "region": "eu-west-3",
        "currency": "USD",
        "fetched": dt.date.today().isoformat(),
        "on_demand": {"AmazonEC2": ec2_rates(), **offer_rates()},
        "savings_plan": savings_plan_rates(),
    }
    (SEED / "aws_prices_eu-west-3.json").write_text(json.dumps(prices, indent=2, sort_keys=True) + "\n")
    print("wrote", SEED / "footfall_profile.json", SEED / "aws_prices_eu-west-3.json")


if __name__ == "__main__":
    main()
