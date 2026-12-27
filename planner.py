"""A transparent baseline for the public habitat planning practice exercise."""

from itertools import combinations, product
import re


def fixture():
    """Deliberately synthetic. The six options make overlap matter."""
    return {
        "id": "reasoning-0", "status": "practice", "version": "synthetic-1",
        "prompt": "Select exactly one station from each district for at most 9 credits total.",
        "evidence": [
            {"id": "sites", "text": """ID | District | Credits | Habitat IDs
P | N | 4 | 1, 2
Q | N | 3 | 4
R | S | 3 | 1, 2
S | S | 2 | 3
T | W | 3 | 3, 5
U | W | 1 | 1"""},
            {"id": "values", "text": """Habitat 1 weighs 8
Habitat 2 weighs 5
Habitat 3 weighs 4
Habitat 4 weighs 9
Habitat 5 weighs 1"""},
        ],
        "template": {"stations": [], "habitats": [], "cost": None, "value": None},
    }


def read(packet):
    """Translate the two public text exhibits into plain data."""
    if packet.get("id") != "reasoning-0" or packet.get("status") != "practice":
        raise ValueError("This baseline accepts the field survey practice packet only")
    cards = {c["id"]: c["text"] for c in packet["evidence"]}
    budget = re.search(r"at most (\d+) credits", packet["prompt"])
    weights = {i: int(w) for i, w in re.findall(r"Habitat (\d+) weighs (\d+)", cards["values"])}
    sites = {}
    for line in cards["sites"].strip().splitlines()[1:]:
        code, district, cost, raw = (s.strip() for s in line.split("|"))
        habitats = [int(i.strip()) for i in raw.split(",")]
        if code in sites or not all(str(i) in weights for i in habitats):
            raise ValueError("Station IDs must be unique and habitat weights complete")
        sites[code] = {"district": district, "cost": int(cost), "habitats": habitats}
    if not budget or not 3 <= len(sites) <= 24 or len({s["district"] for s in sites.values()}) != 3:
        raise ValueError("Expected three districts and a small survey packet with a budget")
    return {"sites": sites, "weights": weights, "budget": int(budget.group(1))}


def plan(data, *, greedy=False):
    """Enumerate one station per district. The comparison baseline ignores overlap."""
    groups = {}
    for code, site in data["sites"].items():
        groups.setdefault(site["district"], []).append(code)
    choices = []
    for codes in product(*groups.values()):
        cost = sum(data["sites"][c]["cost"] for c in codes)
        if cost > data["budget"]:
            continue
        raw = [i for c in codes for i in data["sites"][c]["habitats"]]
        unique = sorted(set(raw))
        value = sum(data["weights"][str(i)] for i in unique)
        priority = sum(data["weights"][str(i)] for i in raw) if greedy else value
        choices.append(((priority, -cost), dict(stations=list(codes), habitats=unique,
                                                 cost=cost, value=value)))
    if not choices:
        raise ValueError("No combination fits the budget")
    return max(choices, key=lambda x: x[0])[1]


def verify(data, answer):
    """Independently audit feasibility and optimality by checking station triples."""
    sites = data["sites"]
    best = None
    chosen = None
    for triple in combinations(sites, 3):
        if len({sites[k]["district"] for k in triple}) != 3:
            continue
        cost = sum(sites[k]["cost"] for k in triple)
        if cost > data["budget"]:
            continue
        covered = sorted(int(h) for h in data["weights"]
                         if any(int(h) in sites[k]["habitats"] for k in triple))
        value = sum(data["weights"][str(h)] for h in covered)
        key = (value, -cost)
        best = max(best, key) if best else key
        if sorted(triple) == sorted(answer["stations"]):
            chosen = key
            if (answer["cost"], answer["habitats"], answer["value"]) != (cost, covered, value):
                raise ValueError("Reported totals or coverage disagree with the register")
    if chosen is None or chosen != best:
        raise ValueError("Infeasible or suboptimal station selection")
    return answer


def run(packet):
    data = read(packet)
    return verify(data, plan(data))
