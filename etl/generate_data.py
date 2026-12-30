"""Seeded generator for realistic, deliberately imperfect commerce source CSVs."""
from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 42
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
START = date(2024, 1, 1)
END = date(2025, 12, 31)
REGIONS = {
    "Northeast": ["Maine", "New York", "Massachusetts", "Pennsylvania"],
    "Southeast": ["Florida", "Georgia", "Virginia", "Tennessee"],
    "Midwest": ["Illinois", "Ohio", "Michigan", "Minnesota"],
    "Southwest": ["Arizona", "Texas", "New Mexico", "Oklahoma"],
    "West": ["California", "Oregon", "Washington", "Nevada"],
    "Mountain": ["Colorado", "Utah", "Idaho", "Montana"],
    "Plains": ["Kansas", "Nebraska", "Iowa", "Missouri"],
    "Pacific": ["Hawaii", "Alaska", "California", "Oregon"],
}
CATEGORIES = ["Electronics", "Home", "Beauty", "Sports", "Apparel", "Grocery"]
SEGMENTS = ["Value", "Core", "Premium"]


def money_text(cents: int) -> str:
    return f"{cents / 100:.2f}"


def date_text(d: date, mixed: bool = False, fmt: str = "") -> str:
    if not mixed:
        return d.isoformat()
    if fmt == "slash":
        return d.strftime("%d/%m/%Y")
    if fmt == "month":
        return d.strftime("%b %-d, %Y") if __import__("os").name != "nt" else f"{d.strftime('%b')} {d.day}, {d.year}"
    return d.isoformat()


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(f"no rows for {path}")
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    rng = random.Random(SEED)
    RAW.mkdir(parents=True, exist_ok=True)
    for p in RAW.glob("*.csv"):
        p.unlink()
    products: list[dict] = []
    for i in range(500):
        cat = CATEGORIES[i * len(CATEGORIES) // 500]
        price = rng.randint(1200, 24000)
        # A stable, genuinely loss-making cohort across every sales channel.
        cost = rng.randint(int(price * 1.12), int(price * 1.65)) if i < 40 else rng.randint(int(price * 0.38), int(price * 0.79))
        products.append({"row_id": f"P{i+1:04}", "product_id": f"P{i+1:04}", "sku": f"SKU-{i+1:04}",
                         "product_name": f"{cat} Item {i+1:03}", "category": cat,
                         "unit_price": money_text(price), "unit_cost": money_text(cost)})

    customers = [{"row_id": f"C{i+1:05}", "customer_id": f"C{i+1:05}",
                  "customer_name": f"Customer {i+1:05}", "email": f"buyer{i+1:05}@example.test",
                  "phone": f"555-{i // 10000:03}-{i % 10000:04}", "address": f"{i+1} Market Street",
                  "segment": SEGMENTS[rng.randrange(3)]} for i in range(5000)]

    orders: list[dict] = []
    base_dates: dict[str, date] = {}
    line_rows: list[dict] = []
    item_no = 0
    span = (END - START).days
    for oi in range(20000):
        oid = f"O{oi+1:06}"
        od = START + timedelta(days=rng.randrange(span + 1))
        customer = customers[rng.randrange(len(customers))]["customer_id"]
        region = list(REGIONS)[rng.randrange(8)]
        state = REGIONS[region][rng.randrange(len(REGIONS[region]))]
        # Broad, region-shifted ordinary fees leave room for sub-p99 planted surges.
        order_ship = int(rng.uniform(350, 1900) + list(REGIONS).index(region) * 24 + rng.gauss(0, 65))
        order_ship = max(250, order_ship)
        orders.append({"row_id": f"O{oi+1:06}", "order_id": oid, "customer_id": customer,
                       "order_date": od.isoformat(), "region": region, "state": state,
                       "shipping_fee": money_text(order_ship)})
        base_dates[oid] = od
        order_units = 0
        for ln in range(1, 4):
            item_no += 1
            product = products[rng.randrange(len(products))]
            price = int(round(float(product["unit_price"]) * 100))
            pct = rng.uniform(0, 0.10)
            if od.month in (11, 12):
                pct += rng.uniform(0.08, 0.19)
            if product["category"] == "Apparel" and od.month in (1, 7, 8):
                pct += 0.08
            qty = rng.choices([1, 2, 3, 4], [0.57, 0.27, 0.11, 0.05])[0]
            order_units += qty
            line_rows.append({"row_id": f"I{item_no:07}", "order_id": oid, "line_number": ln,
                              "product_id": product["product_id"], "quantity": qty,
                              "unit_price": product["unit_price"], "discount_pct": f"{min(0.55, pct):.5f}"})
        base_shipping = int(round(float(orders[-1]["shipping_fee"]) * 100))
        orders[-1]["shipping_fee"] = money_text(round(base_shipping * (1 + .035 * (order_units - 3))))

    # Twenty planted, date-bounded events. Each target is anchored to an existing valid row.
    events: list[dict] = []
    event_types = ["discount_spike"] * 7 + ["shipping_surge"] * 7 + ["return_cluster"] * 6
    item_index = list(range(len(line_rows)))
    rng.shuffle(item_index)
    for ei, etype in enumerate(event_types, 1):
        line = line_rows[item_index[ei * 251 % len(item_index)]]
        oid = line["order_id"]
        od = base_dates[oid]
        order = orders[int(oid[1:]) - 1]
        days = rng.randint(3, 5) if etype != "discount_spike" else rng.randint(3, 4)
        start = od - timedelta(days=rng.randint(0, max(0, days - 1)))
        product = next(p for p in products if p["product_id"] == line["product_id"])
        region = order["region"]
        events.append({"event_id": f"EV{ei:02}", "sku": product["sku"], "region": region,
                       "start_date": max(START, start).isoformat(),
                       "end_date": min(END, start + timedelta(days=days - 1)).isoformat(), "event_type": etype,
                       "multiplier": round(rng.uniform(2.5, 3.4), 3) if etype == "shipping_surge" else None,
                       "discount_pct": round(rng.uniform(.40, .60), 3) if etype == "discount_spike" else None})

    # Apply planted discount and shipping changes to ordinary source rows before random noise.
    for line in line_rows:
        prod = products[int(line["product_id"][1:]) - 1]
        dt = base_dates[line["order_id"]]
        order = orders[int(line["order_id"][1:]) - 1]
        for ev in events:
            if prod["sku"] == ev["sku"] and order["region"] == ev["region"] and ev["start_date"] <= dt.isoformat() <= ev["end_date"]:
                if ev["event_type"] == "discount_spike":
                    line["discount_pct"] = str(ev["discount_pct"])
    order_skus: dict[str, set[str]] = {}
    for x in line_rows:
        order_skus.setdefault(x["order_id"], set()).add(products[int(x["product_id"][1:]) - 1]["sku"])
    for ev in events:
        if ev["event_type"] == "shipping_surge":
            for order in orders:
                dt = base_dates[order["order_id"]].isoformat()
                has_sku = ev["sku"] in order_skus[order["order_id"]]
                if has_sku and order["region"] == ev["region"] and ev["start_date"] <= dt <= ev["end_date"]:
                    order["shipping_fee"] = money_text(round(500 * ev["multiplier"]))

    # Category-sensitive returns, with return clusters guaranteed at each planted target.
    returns: list[dict] = []
    ret_no = 0
    for line in line_rows:
        prod = products[int(line["product_id"][1:]) - 1]
        od = base_dates[line["order_id"]]
        order = orders[int(line["order_id"][1:]) - 1]
        cat_rate = {"Electronics": .065, "Home": .085, "Beauty": .045, "Sports": .07, "Apparel": .17, "Grocery": .025}[prod["category"]]
        cluster = any(e["event_type"] == "return_cluster" and e["sku"] == prod["sku"] and e["region"] == order["region"] and e["start_date"] <= od.isoformat() <= e["end_date"] for e in events)
        if cluster or rng.random() < cat_rate:
            qty = int(line["quantity"])
            returned = rng.randint(1, qty)
            restocked = rng.randint(0, returned) if rng.random() < .62 else 0
            nret = 2 if returned > 1 and rng.random() < .2 else 1
            remaining, remaining_rest = returned, restocked
            for rj in range(nret):
                take = remaining if rj == nret - 1 else rng.randint(1, max(1, remaining - (nret - rj - 1)))
                rest = remaining_rest if rj == nret - 1 else min(take, remaining_rest, rng.randint(0, remaining_rest))
                ret_no += 1
                returns.append({"row_id": f"R{ret_no:07}", "return_id": f"R{ret_no:07}", "order_id": line["order_id"],
                                "line_number": line["line_number"], "return_date": (od + timedelta(days=rng.randint(1, 40))).isoformat(),
                                "returned_qty": take, "restocked_qty": rest})
                remaining -= take
                remaining_rest -= rest

    # If rounding left an empty restock component, all quantities are still clamped during ETL.
    counts: dict[str, list[str]] = {}
    def note(key: str, rowid: str) -> None:
        counts.setdefault(key, []).append(rowid)

    # Keep the single anchor row(s) for each planted event valid so survival is demonstrable.
    event_line_indexes, protected_order_ids = set(), set()
    for idx, line in enumerate(line_rows):
        prod = products[int(line["product_id"][1:]) - 1]
        od = base_dates[line["order_id"]]
        order = orders[int(line["order_id"][1:]) - 1]
        if any(prod["sku"] == ev["sku"] and order["region"] == ev["region"] and ev["start_date"] <= od.isoformat() <= ev["end_date"] for ev in events):
            event_line_indexes.add(idx); protected_order_ids.add(line["order_id"])
    eligible_line_indexes = [i for i in range(len(line_rows)) if i not in event_line_indexes]
    # Null discount injection: 2% of base item rows.
    for idx in rng.sample(eligible_line_indexes, int(len(line_rows) * .02)):
        line_rows[idx]["discount_pct"] = ""
        note("null_discounts", line_rows[idx]["row_id"])
    # Negative quantity: 0.5% of base line rows.
    for idx in rng.sample(eligible_line_indexes, int(len(line_rows) * .005)):
        line_rows[idx]["quantity"] = -abs(int(line_rows[idx]["quantity"]))
        note("negative_quantities", line_rows[idx]["row_id"])
    # Orphans on three separate FK edges.
    for idx in rng.sample(range(len(orders)), int(len(orders) * .003)):
        orders[idx]["customer_id"] = f"UNKNOWN-C{idx}"
        note("orphan_customers", orders[idx]["row_id"])
    for idx in rng.sample(eligible_line_indexes, int(len(line_rows) * .003)):
        line_rows[idx]["product_id"] = f"UNKNOWN-P{idx}"
        note("orphan_products", line_rows[idx]["row_id"])
    protected_return_indexes = set()
    line_lookup_for_returns = {(x["order_id"], x["line_number"]): x for x in line_rows}
    for idx, ret in enumerate(returns):
        line = line_lookup_for_returns.get((ret["order_id"], ret["line_number"]))
        if line is None: continue
        if not line["product_id"].startswith("P"): continue
        prod = products[int(line["product_id"][1:]) - 1]
        od = base_dates[line["order_id"]]
        order = orders[int(line["order_id"][1:]) - 1]
        if any(ev["event_type"] == "return_cluster" and prod["sku"] == ev["sku"] and order["region"] == ev["region"] and ev["start_date"] <= od.isoformat() <= ev["end_date"] for ev in events):
            protected_return_indexes.add(idx)
    eligible_returns = [i for i in range(len(returns)) if i not in protected_return_indexes]
    for idx in rng.sample(eligible_returns, min(max(1, int(len(returns) * .003)), len(eligible_returns))):
        returns[idx]["order_id"] = f"UNKNOWN-O{idx}"
        note("orphan_orders", returns[idx]["row_id"])
    # Mixed date formats (5% of order dates); the format tag and row IDs are explicit.
    date_rows = rng.sample(range(len(orders)), int(len(orders) * .05))
    for k, idx in enumerate(date_rows):
        d = base_dates[orders[idx]["order_id"]]
        fmt = ["iso", "slash", "month"][k % 3]
        orders[idx]["order_date"] = date_text(d, True, fmt)
        note(f"mixed_dates_{fmt}", orders[idx]["row_id"])
    # Single-order 10x noise; distinct from planted sub-4x events.
    eligible_orders = [i for i, o in enumerate(orders) if o["order_id"] not in protected_order_ids]
    for idx in rng.sample(eligible_orders, int(len(orders) * .005)):
        orders[idx]["shipping_fee"] = money_text(int(round(float(orders[idx]["shipping_fee"]) * 10)))
        note("shipping_10x", orders[idx]["row_id"])
    # Text normalization noise on 5% of order/customer/product/item rows.
    for table, rows, fields in [("orders", orders, ("region", "state")), ("customers", customers, ("segment",)), ("products", products, ("category", "product_name"))]:
        for idx in rng.sample(range(len(rows)), max(1, int(len(rows) * .05))):
            for field in fields:
                val = rows[idx][field]
                rows[idx][field] = f" {val.swapcase()} " if rng.random() < .5 else f" {val} "
            note("text_variants", rows[idx]["row_id"])

    # Duplicates are appended after all primary mutations so first-row retention is deterministic.
    order_dups = []
    for idx in rng.sample(range(20000), int(20000 * .015)):
        clone = dict(orders[idx]); clone["row_id"] = f"ODUP-{clone['row_id']}"
        order_dups.append(clone); note("duplicate_orders", clone["row_id"])
    item_dups = []
    for idx in rng.sample(range(60000), int(60000 * .015)):
        clone = dict(line_rows[idx]); clone["row_id"] = f"IDUP-{clone['row_id']}"
        item_dups.append(clone); note("duplicate_order_items", clone["row_id"])
    return_dups = []
    for idx in rng.sample(range(len(returns)), max(1, int(len(returns) * .01))):
        clone = dict(returns[idx]); clone["row_id"] = f"RDUP-{clone['row_id']}"
        return_dups.append(clone); note("duplicate_returns", clone["row_id"])

    write_csv(RAW / "orders.csv", orders + order_dups)
    write_csv(RAW / "order_items.csv", line_rows + item_dups)
    write_csv(RAW / "returns.csv", returns + return_dups if returns else [{"row_id": "R0000000", "return_id": "R0000000", "order_id": "", "line_number": 0, "return_date": "", "returned_qty": 0, "restocked_qty": 0}])
    write_csv(RAW / "customers.csv", customers)
    write_csv(RAW / "products.csv", products)
    manifest = {"seed": SEED, "base_rows": {"orders": 20000, "order_items": 60000, "returns": len(returns), "customers": len(customers), "products": len(products)},
                "injected_counts": {k: len(v) for k, v in sorted(counts.items())}, "row_ids": counts}
    (RAW / "injection_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (RAW / "planted_events.json").write_text(json.dumps(events, indent=2), encoding="utf-8")
    print(json.dumps({"orders_rows": len(orders)+len(order_dups), "order_item_rows": len(line_rows)+len(item_dups), "return_rows": len(returns)+len(return_dups), "events": len(events), "injections": manifest["injected_counts"]}, indent=2))


if __name__ == "__main__":
    main()
