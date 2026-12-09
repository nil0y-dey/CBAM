"""
M2 start-rule benchmark and binding-constraint map (paper: Tables 7 and 9; supplement: Table S9).

Put this file in paper/code/ and run from there:  python m2_rule_benchmark.py
Out (../results_extra): m2_benchmark_exact.csv, m2_bench_large.csv, m2_binding_map.csv

Trees use the parameter draws of scalability.random_tree; only the parent rule differs:
  base: customer among earlier nodes of depth <= 3 (as in scalability.py)
  deep: supplies the previous node w.p. 0.8, else a random earlier node
  wide: supplies the exporter w.p. 0.7, else a depth-1 node
Rules (all start when a slot is free):
  parallel (paper)        M0 plan nodes, by M0 value per mean week, before the customer's result is in
  sequential              same order, but only once the customer is in use
  parallel, value order   M0 plan nodes, by M0 value
  parallel, top-down      M0 plan nodes, by depth, then M0 value per week
  parallel, random order  M0 plan nodes, random order
  greedy own-value index  all nodes, by own expected saving per week
  myopic set              nodes of m0.myopic_plan, by M0 value per week
Exact part: 150 trees of 4-7 nodes per generator, K in {1,2,3}, W in {13,26,39}; each rule evaluated
exactly with m2.Solver (optimal use decisions given its starts). Runtime about 8 minutes.
Large part and map: simulation with M0 use thresholds (same dynamics as scalability.simulate_index).
"""
import csv
import math
import os
import sys
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "src"))
from cbam_verify import m0, m2                    # noqa: E402

OUT = os.path.join(HERE, "..", "results_extra")
SIZES = [(10_000, 6.0), (30_000, 8.0), (100_000, 12.0)]
RULES = ["parallel (paper)", "sequential", "parallel, value order", "parallel, top-down",
         "parallel, random order", "greedy own-value index", "myopic set"]


def gen_tree(n, rng, shape="base"):
    parent, depth = [None], [0]
    for k in range(1, n):
        if shape == "base":
            cand = [i for i in range(k) if depth[i] <= 3]
            p = int(rng.choice(cand))
        elif shape == "deep":
            p = k - 1 if rng.random() < 0.8 else int(rng.integers(0, k))
        elif shape == "wide":
            d1 = [i for i in range(k) if depth[i] == 1]
            p = 0 if (rng.random() < 0.7 or not d1) else int(rng.choice(d1))
        parent.append(p)
        depth.append(depth[p] + 1)
    a = np.ones(n)
    a[1:] = rng.uniform(0.3, 1.5, n - 1)
    w = np.ones(n)
    for k in range(1, n):
        w[k] = w[parent[k]] * a[k]
    mu = np.empty(n); cv = np.empty(n); eta = np.empty(n)
    mu[0] = rng.uniform(0.02, 0.3); cv[0] = 0.10; eta[0] = mu[0] + rng.normal(0, 0.4)
    mu[1:] = rng.uniform(0.05, 3.0, n - 1)
    cv[1:] = rng.uniform(0.15, 0.35, n - 1)
    eta[1:] = mu[1:] + rng.normal(1.0, 1.5, n - 1) * mu[1:] * cv[1:]
    cls = rng.choice(3, size=n, p=[0.3, 0.4, 0.3])
    cost = np.array([SIZES[c][0] for c in cls], float)
    weeks = np.array([SIZES[c][1] for c in cls], float)
    ids = [f"n{k}" for k in range(n)]
    terms = {}
    for k in range(n):
        ch = [ids[j] for j in range(n) if parent[j] == k]
        terms[ids[k]] = m0.Terms(ids[k], ids[parent[k]] if parent[k] is not None else "", ch, 5e6 * w[k], eta[k],
                                 mu[k], cv[k], cost[k], 0.9, w[k])
    return terms, dict(zip(ids, weeks)), depth


# ---------------------------------------------------------------- exact (small trees)
def make_rule(keep, prio, speculative=True):
    rank = {k: r for r, k in enumerate(prio)}

    def pol(p, s, t):
        ok = [k for k in p.startable(s) if keep[k] and
              (speculative or p.parent[k] < 0 or s[p.parent[k]] == m2.IN_USE)]
        return sorted(ok, key=lambda k: rank.get(k, 1e9))
    return pol


def rules_exact(prob, terms, depth, rng):
    ids = prob.ids
    plan = m0.adaptive_plan(terms)
    myo = m0.myopic_plan(terms)
    keep = [plan.attempt[i] for i in ids]
    keep_myo = [myo.attempt[i] for i in ids]
    keep_all = [True] * prob.n
    nv = [plan.node_value[i] for i in ids]
    wk = prob.mean_weeks
    own = [t.rho * t.B * m0.put(t.K, t.mean, t.cv) - t.cost for t in prob.terms]
    by = lambda score: sorted(range(prob.n), key=lambda k: -score[k])   # noqa: E731
    idx = [nv[k] / wk[k] for k in range(prob.n)]
    out = {
        "parallel (paper)": make_rule(keep, by(idx), True),
        "sequential": make_rule(keep, by(idx), False),
        "parallel, value order": make_rule(keep, by(nv), True),
        "parallel, top-down": make_rule(keep, sorted(range(prob.n), key=lambda k: (depth[k], -idx[k])), True),
        "parallel, random order": make_rule(keep, list(rng.permutation(prob.n)), True),
        "greedy own-value index": make_rule(keep_all, by([own[k] / wk[k] for k in range(prob.n)]), True),
        "myopic set": make_rule(keep_myo, by(idx), True),
    }
    return out, plan.value


def exact_benchmark():
    rows = []
    rng = np.random.default_rng(20261210)
    for shape in ("base", "deep", "wide"):
        k = 0
        made = 0
        while made < 150:
            n = [4, 5, 6, 7][k % 4]
            K = int(rng.choice([1, 2, 3]))
            W = int(rng.choice([13, 26, 39]))
            k += 1
            terms, weeks, depth = gen_tree(n, rng, shape)
            if m0.adaptive_plan(terms).value <= 0:
                continue
            prob = m2.Problem(terms, None, m2.M2Setting(slots=K, weeks=W, durations=weeks), None)
            v_opt = m2.Solver(prob).value()
            if v_opt <= 0:
                continue
            rs, v_m0 = rules_exact(prob, terms, depth, rng)
            rec = dict(shape=shape, n=n, K=K, W=W, maxdepth=max(depth), v_m0=v_m0, v_opt=v_opt)
            for name, f in rs.items():
                sol = m2.Solver(prob, f)
                rec[name] = sol.value()
                if name in ("parallel (paper)", "sequential"):
                    u = m2.usage(sol)
                    rec[name + "|wasted"] = u["wasted_spend"]
                    rec[name + "|spend"] = u["spend"]
            rows.append(rec)
            made += 1
        print("exact", shape, made, flush=True)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- simulation (large trees)
def simulate(terms, weeks, K, W, keep, prio, speculative, n_draws, rng, dscale=1.0):
    plan = m0.adaptive_plan(terms)
    ids = list(terms)
    n = len(ids)
    idx = {i: k for k, i in enumerate(ids)}
    par = np.array([idx[terms[i].parent] if terms[i].parent else -1 for i in ids])
    kids = [[j for j in range(n) if par[j] == k] for k in range(n)]
    thr = np.array([plan.threshold[i] for i in ids])
    B = np.array([terms[i].B for i in ids]); Kt = np.array([terms[i].K for i in ids])
    c = np.array([terms[i].cost for i in ids]); rho = np.array([terms[i].rho for i in ids])
    q = np.array([1.0 / (weeks[i] * dscale) for i in ids])
    mu = np.array([terms[i].mean for i in ids]); cv = np.array([terms[i].cv for i in ids])
    s = np.sqrt(np.log(1 + cv ** 2))
    prio = [k for k in prio if keep[k]]
    tot = np.zeros(n_draws)
    for d in range(n_draws):
        th = np.exp(rng.normal(np.log(mu) - s * s / 2, s))
        st = np.zeros(n, int)        # 0 idle 1 running 2 waiting 3 in use 4 dead
        val = 0.0

        def kill(k):
            stack = [k]
            while stack:
                j = stack.pop()
                st[j] = 4
                stack.extend(kids[j])

        for t in range(W + 1):
            changed = True
            while changed:
                changed = False
                for k in np.where(st == 2)[0]:
                    if par[k] < 0 or st[par[k]] == 3:
                        if th[k] < thr[k]:
                            st[k] = 3
                            val += B[k] * (Kt[k] - th[k])
                        else:
                            kill(k)
                        changed = True
            if t == W:
                break
            free = K - int((st == 1).sum())
            for k in prio:
                if free <= 0:
                    break
                if st[k] != 0:
                    continue
                if par[k] >= 0 and st[par[k]] == 4:
                    continue
                if not speculative and not (par[k] < 0 or st[par[k]] == 3):
                    continue
                st[k] = 1
                val -= c[k]
                free -= 1
            run = np.where(st == 1)[0]
            if len(run):
                done = run[rng.random(len(run)) < q[run]]
                for k in done:
                    if rng.random() < rho[k]:
                        st[k] = 2
                    else:
                        kill(k)
            if not (st < 2).any() and not (st == 2).any():
                break
        tot[d] = val
    return float(tot.mean()), float(tot.std(ddof=1) / math.sqrt(n_draws))


def rule_sets(terms, weeks, depth, rng):
    ids = list(terms)
    n = len(ids)
    plan = m0.adaptive_plan(terms)
    myo = m0.myopic_plan(terms)
    keep = [plan.attempt[i] for i in ids]
    keep_m = [myo.attempt[i] for i in ids]
    nv = [plan.node_value[i] for i in ids]
    wk = [weeks[i] for i in ids]
    own = [terms[i].rho * terms[i].B * m0.put(terms[i].K, terms[i].mean, terms[i].cv) - terms[i].cost for i in ids]
    by = lambda sc: sorted(range(n), key=lambda k: -sc[k])   # noqa: E731
    idx = [nv[k] / wk[k] for k in range(n)]
    return {
        "parallel (paper)": (keep, by(idx), True),
        "sequential": (keep, by(idx), False),
        "parallel, value order": (keep, by(nv), True),
        "parallel, top-down": (keep, sorted(range(n), key=lambda k: (depth[k], -idx[k])), True),
        "parallel, random order": (keep, list(rng.permutation(n)), True),
        "greedy own-value index": ([True] * n, by([own[k] / wk[k] for k in range(n)]), True),
        "myopic set": (keep_m, by(idx), True),
    }, plan.value


def large_benchmark():
    rng = np.random.default_rng(777)
    rows = []
    for shape in ("base", "deep", "wide"):
        for n in (20, 50):
            made = 0
            while made < 4:
                terms, weeks, depth = gen_tree(n, rng, shape)
                rs, vm0 = rule_sets(terms, weeks, depth, rng)
                if vm0 <= 0:
                    continue
                made += 1
                for K, W in ((2, 39), (4, 39), (2, 13), (4, 13)):
                    rec = dict(shape=shape, n=n, rep=made, K=K, W=W, v_m0=vm0)
                    for name, (keep, prio, spec) in rs.items():
                        rec[name], rec[name + "|se"] = simulate(terms, weeks, K, W, keep, prio, spec, 600, rng)
                    rows.append(rec)
            print("large", shape, n, flush=True)
    return pd.DataFrame(rows)


def binding_map():
    rng = np.random.default_rng(4242)
    rows = []
    for n in (5, 10, 20, 50):
        for rep in range(8):
            while True:
                terms, weeks, depth = gen_tree(n, rng, "base")
                rs, vm0 = rule_sets(terms, weeks, depth, rng)
                if vm0 > 0:
                    break
            keep, prio, _ = rs["parallel (paper)"]
            for ds in (0.5, 1.0, 1.5, 2.0):
                r = dict(n=n, rep=rep, dscale=ds, v_m0=vm0)
                r["both"], _ = simulate(terms, weeks, 2, 39, keep, prio, True, 500, rng, ds)
                r["deadline_only"], _ = simulate(terms, weeks, n, 39, keep, prio, True, 500, rng, ds)
                r["slots_only"], _ = simulate(terms, weeks, 2, 156, keep, prio, True, 500, rng, ds)
                rows.append(r)
        print("map", n, flush=True)
    return pd.DataFrame(rows)


def summarise(b, L, M):
    for r in RULES:
        b["gap|" + r] = 100 * (b.v_opt - b[r]) / b.v_opt
    print("\nExact benchmark, gap to optimum (%):")
    print(b.groupby("shape")[["gap|" + r for r in RULES]].mean().round(1).T)
    print(pd.DataFrame({"median": b[["gap|" + r for r in RULES]].median(),
                        "mean": b[["gap|" + r for r in RULES]].mean(),
                        "p90": b[["gap|" + r for r in RULES]].quantile(0.9),
                        "<=1%": 100 * (b[["gap|" + r for r in RULES]] <= 1).mean()}).round(1))
    print(b.groupby("W")[["gap|parallel (paper)", "gap|sequential"]].mean().round(1))
    for r in RULES:
        L["kept|" + r] = 100 * L[r] / L.v_m0
    print("\nLarge chains, value kept (% of M0):")
    print(L.groupby(["shape", "n"])[["kept|" + r for r in RULES]].mean().round(1).T)
    for c in ("both", "deadline_only", "slots_only"):
        M[c + "%"] = 100 * M[c] / M.v_m0
    M["loss_deadline"] = 100 - M["deadline_only%"]
    M["loss_slots"] = 100 - M["slots_only%"]
    print("\nBinding map:")
    print(M.groupby(["n", "dscale"])[["both%", "loss_deadline", "loss_slots"]].mean().round(1))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    t0 = time.perf_counter()
    b = exact_benchmark()
    b.to_csv(os.path.join(OUT, "m2_benchmark_exact.csv"), index=False)
    L = large_benchmark()
    L.to_csv(os.path.join(OUT, "m2_bench_large.csv"), index=False)
    M = binding_map()
    M.to_csv(os.path.join(OUT, "m2_binding_map.csv"), index=False)
    summarise(b, L, M)
    print(f"done in {time.perf_counter() - t0:.0f} s")
