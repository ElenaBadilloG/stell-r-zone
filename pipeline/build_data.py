#!/usr/bin/env python3
"""Build the Stell-R Universe data files from an undirected artist-network pickle.

    python pipeline/build_data.py artnetUND-red-2026-1013.pickle public/

Input: a pickle of {artist: {"rel_artists": {other_artist: weight, ...},
                             "avg_year": float, "avg_energy": float, ...}}
Output: <out>/names.json and <out>/graph.json, read by public/index.html.

Steps
1. 2D force layout (igraph DrL) of the largest connected component.
2. Lift to 3D: start from the 2D map plus random depth and let the
   network settle the third dimension (UMAP's optimiser, seeded with the map).
3. Even out the radius (rank transform) so the universe reads as one body;
   artists with no connections float in a faint outer halo.
4. Export positions, sound-feature percentiles, years, edges and the pool of
   candidates for "today's star".

Takes a few minutes for ~25k artists. Layouts are random-seeded, so a rebuild
produces a new arrangement (and a new set of today's stars).
"""
import argparse, json, os, pickle, pickletools, sys, time

import numpy as np
import igraph as ig
import scipy.sparse as sp
from scipy.spatial import cKDTree
from scipy.stats import rankdata


def safe_load(path):
    """Refuse pickles that reference any Python class or function: the network
    file should hold only dicts, strings and numbers."""
    data = open(path, "rb").read()
    for op, _, _ in pickletools.genops(data):
        if op.name in ("GLOBAL", "STACK_GLOBAL", "REDUCE", "INST", "OBJ", "NEWOBJ", "NEWOBJ_EX", "BUILD"):
            sys.exit(f"{path}: pickle contains {op.name}; refusing to load it")
    return pickle.loads(data)


def log(msg, t0=[time.time()]):
    print(f"[{time.time() - t0[0]:6.1f}s] {msg}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pickle")
    ap.add_argument("out", nargs="?", default="public")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)

    d = safe_load(a.pickle)
    names = list(d)
    N = len(names)
    idx = {n: i for i, n in enumerate(names)}
    E, W = [], []
    for name, v in d.items():
        i = idx[name]
        for other, w in v.get("rel_artists", {}).items():
            j = idx.get(other)
            if j is not None and i < j:
                E.append((i, j))
                W.append(w)
    log(f"{N} artists, {len(E)} connections")

    g = ig.Graph(n=N, edges=E)
    g.es["w"] = [np.log1p(w) + 1 for w in W]
    comps = g.connected_components()
    giant_ids = np.array(max(comps, key=len))
    giant = comps.giant()
    log(f"largest component: {len(giant_ids)} artists")

    # 1. 2D layout
    L = np.array(giant.layout_drl(weights="w").coords)
    L -= np.median(L, 0)
    r = np.hypot(L[:, 0], L[:, 1])
    th = np.arctan2(L[:, 1], L[:, 0])
    rr = (rankdata(r) / len(r)) ** 0.62 + rng.normal(0, 0.004, len(r))
    P2 = np.c_[rr * np.cos(th), rr * np.sin(th)]
    log("2D layout done")

    # 2. lift to 3D
    from umap.umap_ import simplicial_set_embedding, find_ab_params
    import inspect
    loc = {gid: k for k, gid in enumerate(giant_ids)}
    ge = np.array([(loc[i], loc[j]) for i, j in E if i in loc and j in loc])
    gw = np.array([w for (i, j), w in zip(E, W) if i in loc and j in loc], float)
    s = 0.35 + 0.65 * np.log1p(gw) / np.log1p(gw.max())
    G = len(giant_ids)
    A = sp.coo_matrix((np.r_[s, s], (np.r_[ge[:, 0], ge[:, 1]], np.r_[ge[:, 1], ge[:, 0]])), shape=(G, G)).tocsr()
    init = np.c_[P2 * 10, rng.normal(0, 1.2, G)]
    ab_a, ab_b = find_ab_params(1.0, 0.12)
    kw = dict(data=np.zeros((G, 1)), graph=A, n_components=3, initial_alpha=0.6, a=ab_a, b=ab_b, gamma=1.0,
              negative_sample_rate=5, n_epochs=300, init=init, random_state=np.random.RandomState(a.seed),
              metric="euclidean", metric_kwds={}, densmap=False, densmap_kwds={}, output_dens=False, verbose=False)
    params = inspect.signature(simplicial_set_embedding).parameters
    out = simplicial_set_embedding(**{k: v for k, v in kw.items() if k in params})
    Y = out[0] if isinstance(out, tuple) else out
    Y = Y - np.median(Y, 0)
    log("3D lift done")

    # 3. even out the radius; halo for the unconnected
    r3 = np.linalg.norm(Y, axis=1)
    Q = Y / np.maximum(r3, 1e-9)[:, None] * ((rankdata(r3) / len(r3)) ** 0.45)[:, None]
    P = np.zeros((N, 3))
    P[giant_ids] = Q
    rest = np.setdiff1d(np.arange(N), giant_ids)
    v = rng.normal(size=(len(rest), 3))
    v /= np.linalg.norm(v, axis=1)[:, None]
    P[rest] = v * rng.uniform(1.15, 1.6, len(rest))[:, None]

    # 4. export
    def pct(key):
        return rankdata(np.array([d[n].get(key, 0) or 0 for n in names], float)) / N
    en, ac, da, va, ins, sps = [pct(k) for k in ["avg_energy", "avg_acousticness", "avg_danceability",
                                                  "avg_valence", "avg_instrumentalness", "avg_speechiness"]]
    q = lambda arr: [int(round(x * 99)) for x in arr]
    deg = np.zeros(N, int)
    for i, j in E:
        deg[i] += 1
        deg[j] += 1
    kdist = cKDTree(P).query(P, k=12)[0][:, -1]
    gset = set(giant_ids.tolist())
    dens_cut = np.percentile(kdist[giant_ids], 35)
    cand = [i for i in range(N) if i in gset and 18 <= deg[i] <= 90 and kdist[i] > dens_cut and np.linalg.norm(P[i]) < 0.75]
    flat = []
    for (i, j), w in zip(E, W):
        flat += [i, j, min(int(w), 255)]
    years = [int(round(d[n].get("avg_year") or 2000)) for n in names]
    graph = {"n": N,
             "x": [int(round(c * 10000)) for c in P[:, 0]],
             "y": [int(round(c * 10000)) for c in P[:, 1]],
             "z": [int(round(c * 10000)) for c in P[:, 2]],
             "tone": [int(round((t + 1) * 50)) for t in (ac - en)],
             "yr": years, "en": q(en), "ac": q(ac), "da": q(da), "va": q(va), "ins": q(ins), "sp": q(sps),
             "cand": cand, "e": flat}
    os.makedirs(a.out, exist_ok=True)
    json.dump(names, open(os.path.join(a.out, "names.json"), "w"), ensure_ascii=False, separators=(",", ":"))
    json.dump(graph, open(os.path.join(a.out, "graph.json"), "w"), separators=(",", ":"))
    log(f"wrote {a.out}/names.json and {a.out}/graph.json ({len(cand)} candidates for today's star)")


if __name__ == "__main__":
    main()
