"""Draw the three shipped 30-node CDN graphs from the exact Mininet JSON files.

Run with Python 3 and Matplotlib. No Mininet, network access or GUI required.
"""
import argparse
import json
from itertools import combinations
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

HERE = Path(__file__).resolve().parent
ROOT = HERE if (HERE / "topology.europe.json").exists() else HERE.parent
TITLES = {"real": "Intercontinental baseline", "europe": "Europe", "pacific": "Pacific"}
CITIES = dict(fra="Frankfurt", ist="Istanbul", sin="Singapore", lon="London",
              ams="Amsterdam", par="Paris", syd="Sydney", akl="Auckland", lax="Los Angeles")
INK, GRAY = "#162e44", "#4b6476"
COLORS = dict(client="#09756e", transit="#244d78", site="#a84a16", service="#6c459d")
PEER, PROVIDER = "#b27828", "#416b98"


def draw(region, out):
    config = json.loads((ROOT / f"topology.{region}.json").read_text())
    routers, links, cdn = config["routers"], config["links"], config["cdn"]
    alpha = cdn["providers"]["alpha"]
    services = {cdn["authority"]: "Authority", cdn["resolver"]: "Resolver", alpha["origin"]: "Origin"}
    cities = list(dict.fromkeys(r["metro"] for r in routers.values() if r["role"] == "client"))
    sites = [n for n, r in routers.items() if r["role"] == "site"]
    fig = plt.figure(figsize=(18, 11), facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, 1800), ylim=(1100, 0))
    ax.axis("off")

    def label(x, y, text, size=12, color=INK, bold=False, align="center"):
        ax.text(x, y, text, fontsize=size, color=color, ha=align, va="center",
                weight="bold" if bold else "normal", zorder=5)

    def box(x, y, w, h, color, radius=10):
        p = FancyBboxPatch((x-w/2, y-h/2), w, h, boxstyle=f"round,pad=0,rounding_size={radius}",
                           fc=color, ec="white", lw=1.5, zorder=3)
        ax.add_patch(p)
        return p

    nodes, pos = {}, {}
    def node(name, x, y):
        r = routers[name]
        role = "service" if name in services else r["role"]
        pos[name] = x, y
        if role == "site":
            nodes[name] = box(x, y, 176, 76, COLORS[role])
            label(x, y-13, f"CDN   {name.upper()}", 13, "white", True)
            label(x, y+14, r["unicast"].split("/")[0], 11, "white")
        else:
            nodes[name] = box(x, y, 142 if role == "service" else 126, 46, COLORS[role])
            label(x, y, services.get(name, "AS" + str(r["asn"])), 11.5, "white", True)

    label(48, 34, "MININET    /    CDN REPLICA SELECTION", 12, COLORS["client"], True, "left")
    label(46, 86, TITLES[region], 28, INK, True, "left")
    label(1750, 37, f"{len(routers)} nodes    /    {len(links)} links    /    {len(sites)} CDN sites",
          14, INK, True, "right")
    label(1750, 85, f"Anycast  {alpha['anycast']}     •     Default DNS site  {alpha['default_site'].upper()}",
          13, GRAY, False, "right")

    for i, city in enumerate(cities):
        x = 320 + 580*i
        ax.add_patch(Rectangle((x-277, 138), 554, 790, color="#f1f5f8", lw=0, zorder=0))
        members = [n for n, r in routers.items() if r["metro"] == city]
        clients = [n for n in members if routers[n]["role"] == "client"]
        transit = [n for n in members if routers[n]["role"] == "transit" and n not in services]
        local_services = [n for n in services if n in members]
        prefix = routers[clients[0]]["client_ip"].rsplit(".", 1)[0] + ".0/24"
        label(x, 174, CITIES[city], 19, INK, True)
        label(x, 211, f"{prefix}    •    ECS → {alpha['mappings'][prefix].upper()}", 12, GRAY)

        for j, name in enumerate(local_services):
            node(name, x + (j-(len(local_services)-1)/2)*163, 280)
        for j, name in enumerate(transit):
            spacing = {1: 0, 2: 248, 3: 174, 4: 134}[len(transit)]
            node(name, x + (j-(len(transit)-1)/2)*spacing, 449+25*(j % 2))
        # Keep each city's six clients around the local cache.
        offsets = [(-176, 584), (176, 584), (-196, 729), (196, 729), (-115, 869), (115, 869)]
        for name, (dx, y) in zip(clients, offsets):
            node(name, x+dx, y)
        if city in sites:
            node(city, x, 705)
        elif not local_services:
            label(x, 280, "No local CDN", 13, GRAY, True)

    if set(nodes) != set(routers):
        raise ValueError(f"Unplaced nodes: {set(routers) - set(nodes)}")
    # Sample points on each quadratic arc to route it around other node labels.
    def clear_bend(a, b, preferred):
        x, y = pos[a]
        dx, dy = pos[b][0]-x, pos[b][1]-y
        def penalty(rad):
            hits = set()
            for step in range(1, 50):
                t = step / 50
                curve = 2 * t * (1-t) * rad
                px, py = x+dx*t-dy*curve, y+dy*t+dx*curve
                if py < 311 or py > 919:
                    return 100
                for n, (nx, ny) in pos.items():
                    if n not in (a, b) and abs(px-nx) < nodes[n].get_width()/2+5 and abs(py-ny) < nodes[n].get_height()/2+5:
                        hits.add(n)
            return len(hits) + abs(rad-preferred)/2
        options = [preferred] + [i/20 for i in range(-10, 11)]
        return min(options, key=penalty)

    for link in links:
        a, b = link["a"], link["b"]
        peer = link["relationship"] == "peer"
        local = routers[a]["metro"] == routers[b]["metro"]
        dx, dy = pos[b][0]-pos[a][0], pos[b][1]-pos[a][1]
        # Arc the backbone links above the AS labels and local links around the cache.
        if not local and abs(dy) < 70:
            bend = (-1 if dx > 0 else 1) * min(.39, 242/max(abs(dx), 1))
        elif abs(dy) < 50 and abs(dx) > 160:
            bend = (-.24 if dx > 0 else .24) * (1 if pos[a][1] < 700 else -1)
        else:
            bend = .11 if local else (-.08 if dx > 0 else .08)
        if a not in services and b not in services:
            bend = clear_bend(a, b, bend)
        ax.add_patch(FancyArrowPatch(
            pos[a], pos[b], patchA=nodes[a], patchB=nodes[b], shrinkA=1, shrinkB=1,
            connectionstyle=f"arc3,rad={bend}", arrowstyle="-" if peer else "-|>",
            mutation_scale=14, linestyle=(0, (4, 3)) if peer else "-",
            color=PEER if peer else PROVIDER, lw=1.25, alpha=.77 if local else .57, zorder=1))

    for x, (a, b) in zip((320, 900, 1480), combinations(cities, 2)):
        delays = {e["delay_ms"] for e in links if {routers[e[k]]["metro"] for k in ("a","b")} == {a,b}}
        delay = " / ".join(f"{v:g}" for v in sorted(delays))
        label(x, 966, f"{a.upper()} – {b.upper()}    {delay} ms one way", 13, INK, True)
    ax.plot([45, 1755], [1005]*2, color="#d5dfe6", lw=1)
    for x, (role, title) in zip((63, 292, 530, 828),
                               (("client","Client AS"), ("transit","Transit AS"),
                                ("site","CDN · AS13335"), ("service","DNS or origin"))):
        box(x, 1050, 24, 24, COLORS[role], 4)
        label(x+23, 1050, title, 12, align="left")
    ax.plot([1090, 1150], [1050]*2, color=PEER, ls="--", lw=2)
    label(1165, 1050, "Peering", align="left")
    ax.add_patch(FancyArrowPatch((1330,1050),(1398,1050),arrowstyle="-|>",mutation_scale=17,
                                 color=PROVIDER,lw=2))
    label(1413, 1050, "Provider to customer", align="left")
    for suffix in ("png", "svg"):
        path = out / f"topology-{region}.{suffix}"
        fig.savefig(path, dpi=180)
        print(path)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("region", nargs="?", choices=[*TITLES, "all"], default="all")
    parser.add_argument("--out", type=Path, default=ROOT / "figures")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    for region in TITLES if args.region == "all" else [args.region]:
        draw(region, args.out)
