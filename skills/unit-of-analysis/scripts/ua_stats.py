"""Inference on the declared unit. Two-sided tests, signed effects, stable intervals."""

import hashlib
from itertools import combinations
import math
import warnings

from ua_io import canonical, need
from ua_design import validate, population, endpoint
import numpy as np
from scipy import stats, special


def check_finite(obj):
    """Fail closed instead of exporting NaN or Infinity."""
    if isinstance(obj, dict):
        for x in obj.values():
            check_finite(x)
    elif isinstance(obj, (tuple, list)):
        for x in obj:
            check_finite(x)
    elif isinstance(obj, float):
        need(math.isfinite(obj), "Numerically unstable result")


def seed_for(plan, key):
    b = canonical([plan.get("seed", 2601), key]).encode("utf-8")
    return int.from_bytes(hashlib.sha256(b).digest()[:8], "little")


def interval(center, se, df, level):
    width = float(stats.t.isf((1 - level) / 2, df)) * se
    return [float(center - width), float(center + width)]


def constant(x):
    return bool(np.max(x) == np.min(x))


def normality(x):
    if len(x) < 3:
        return dict(unavailable="fewer_than_three")
    if len(x) > 5000:
        return dict(unavailable="above_shapiro_limit")
    if constant(x):
        return dict(unavailable="constant")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        w, p = stats.shapiro(x)
    if caught or not np.isfinite([w, p]).all():
        return dict(unavailable="unstable_shapiro")
    return dict(test="Shapiro-Wilk", W=float(w), p=float(p))


def spread(arrays):
    """Brown-Forsythe diagnostic. No variance pre-test is used to select a t-test."""
    if min(map(len, arrays)) < 2:
        return dict(unavailable="insufficient_units")
    devs = [np.abs(v - np.median(v)) for v in arrays]
    if all(constant(x) for x in devs):
        return dict(unavailable="constant_absolute_deviations")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        w, p = stats.levene(*arrays, center="median")
    if caught or not np.isfinite([w, p]).all():
        return dict(unavailable="unstable_levene")
    return dict(
        test="Levene (median)",
        F=float(w),
        df1=len(arrays) - 1,
        df2=sum(map(len, arrays)) - len(arrays),
        p=float(p),
    )


def summary(x, level):
    n = len(x)
    if not n:
        return dict(n=0, unavailable="empty")
    q1, med, q3 = map(float, np.quantile(x, [0.25, 0.5, 0.75], method="linear"))
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    mean = math.fsum(map(float, x)) / n
    info = dict(
        n=n,
        distinct=len(np.unique(x)),
        mean=mean,
        min=float(x.min()),
        max=float(x.max()),
        q1=q1,
        median=med,
        q3=q3,
        iqr=iqr,
        fences=[lo, hi],
        outside_fences=int(np.count_nonzero((x < lo) | (x > hi))),
        sd=None,
        se=None,
        mean_ci=None,
        adjusted_skew=None,
    )
    if n >= 2:
        sd = 0.0 if constant(x) else float(np.linalg.norm(x - mean) / math.sqrt(n - 1))
        se = sd / math.sqrt(n)
        info.update(sd=sd, se=se)
        if sd > 0:
            info["mean_ci"] = interval(mean, se, n - 1, level)
            if n >= 3:
                z = (x - mean) / sd
                info["adjusted_skew"] = float(np.sum(z**3) * n / ((n - 1) * (n - 2)))
    info["normality"] = normality(x)
    return info


def caution(info):
    if info["n"] == 0:
        return ["no_units"]
    warnings = []
    if info["n"] < 10:
        warnings.append("small_sample")
    if info["distinct"] == 1:
        warnings.append("zero_variation")
    if info["outside_fences"]:
        warnings.append("inspect_flagged_units")
    if info["normality"].get("p", 1) < 0.05:
        warnings.append("shapiro_below_0.05")
    if "unavailable" in info["normality"]:
        warnings.append("shape_unassessed")
    return warnings


def mean_test(a, b, paired, level):
    if min(len(a), len(b)) < 2:
        return dict(block="need_two_per_group")
    if paired:
        d = b - a
        n = len(d)
        if constant(d):
            return dict(block="constant_differences")
        delta = math.fsum(d) / n
        sd = float(d.std(ddof=1))
        df = n - 1
        se = sd / math.sqrt(n)
        extra = dict(test="paired t", n_pairs=n, dz=delta / sd)
    else:
        if constant(a) or constant(b):
            return dict(block="constant_group")
        na, nb = len(a), len(b)
        va, vb = float(a.var(ddof=1)), float(b.var(ddof=1))
        delta = math.fsum(b) / nb - math.fsum(a) / na
        se = math.sqrt(va / na + vb / nb)
        wa = (va / na) / se**2
        wb = (vb / nb) / se**2
        df = 1 / (wa**2 / (na - 1) + wb**2 / (nb - 1))
        nu = na + nb - 2
        pooled = math.sqrt(((na - 1) * va + (nb - 1) * vb) / nu)
        g_factor = math.exp(
            special.gammaln(nu / 2) - 0.5 * math.log(nu / 2) - special.gammaln((nu - 1) / 2)
        )
        extra = dict(
            test="Welch t", cohen_d_pooled=delta / pooled, hedges_g_pooled=g_factor * delta / pooled
        )
    t = delta / se
    return dict(
        **extra,
        estimate=delta,
        effect="mean(B) - mean(A)",
        se=se,
        statistic=t,
        df=df,
        p=float(2 * stats.t.sf(abs(t), df)),
        ci=interval(delta, se, df, level),
        ci_method="pointwise Student t",
        level=level,
    )


def welch(groups):
    if min(map(len, groups)) < 2:
        return dict(block="need_two_per_group")
    if any(map(constant, groups)):
        return dict(block="constant_group")
    k = len(groups)
    sizes = np.array([len(x) for x in groups], dtype=float)
    w = sizes / np.array([x.var(ddof=1) for x in groups])
    means = np.array([x.mean() for x in groups])
    center = np.average(means, weights=w)
    c = np.sum((1 - w / w.sum()) ** 2 / (sizes - 1)) / (k * k - 1)
    f = float(np.sum(w * (means - center) ** 2) / ((k - 1) * (1 + 2 * (k - 2) * c)))
    df2 = float(1 / (3 * c))
    between = np.sum(sizes * (means - np.average(means, weights=sizes)) ** 2)
    total = np.sum((np.concatenate(groups) - np.average(means, weights=sizes)) ** 2)
    return dict(
        test="Welch ANOVA",
        statistic=f,
        df1=k - 1,
        df2=df2,
        p=float(stats.f.sf(f, k - 1, df2)),
        descriptive_eta_squared=float(between / total),
    )


def holm(family, level):
    """Keep untestable planned comparisons in the denominator (as p=1)."""
    m = len(family)
    running = 0.0
    for i, r in enumerate(sorted(family, key=lambda x: x.get("p", 1.0))):
        r["family_size"] = m
        if "p" not in r:
            continue
        running = max(running, min(1.0, (m - i) * r["p"]))
        r.update(p_holm=running, reject=bool(running <= 1 - level))
        if "se" in r and m > 1:
            r["ci_bonferroni"] = interval(r["estimate"], r["se"], r["df"], 1 - (1 - level) / m)


def sign(a, b, level):
    diff = b - a
    positive = int(np.count_nonzero(diff > 0))
    negative = int(np.count_nonzero(diff < 0))
    n = positive + negative
    details = dict(nonzero=n, positive=positive, negative=negative, ties=len(a) - n)
    if n < 2:
        return dict(block="insufficient_non_tied_pairs", **details)
    result = stats.binomtest(positive, n)
    ci = result.proportion_ci(confidence_level=level, method="exact")
    return dict(
        **details,
        test="exact paired sign",
        statistic=positive,
        p=float(result.pvalue),
        effect="P(B>A | B!=A)",
        estimate=positive / n,
        null=0.5,
        level=level,
        ci=list(map(float, ci)),
        ci_method="Clopper-Pearson",
    )


def delta_many(a, b):
    """Compute Cliff's delta for each bootstrap draw via pooled midranks."""
    m, n = a.shape[1], b.shape[1]
    ranks = stats.rankdata(np.concatenate((b, a), axis=1), axis=1)
    u = ranks[:, :n].sum(axis=1) - n * (n + 1) / 2
    return 2 * u / (m * n) - 1


def boot(a, b, level, rng, paired=False, draws=2000):
    # Paired draws for correlation, independent groups for Cliff's delta.
    out = []
    batch = max(1, min(256, 120000 // (len(a) + len(b))))
    for i in range(0, draws, batch):
        size = min(batch, draws - i)
        ia = rng.integers(len(a), size=(size, len(a)))
        ib = ia if paired else rng.integers(len(b), size=(size, len(b)))
        aa, bb = a[ia], b[ib]
        if paired:
            x = stats.rankdata(aa, axis=1)
            y = stats.rankdata(bb, axis=1)
            x -= (len(a) + 1) / 2
            y -= (len(a) + 1) / 2
            denominator = np.linalg.norm(x, axis=1) * np.linalg.norm(y, axis=1)
            r = np.divide(
                (x * y).sum(axis=1), denominator, out=np.full(size, np.nan), where=denominator != 0
            )
            out.extend(np.clip(r[np.isfinite(r)], -1, 1))
        else:
            out.extend(delta_many(aa, bb))
    info = dict(ci=None, ci_method="percentile bootstrap", level=level, draws=draws, usable=len(out))
    if len(out) < 0.95 * draws:
        info["ci_warning"] = "too_many_degenerate_draws"
    else:
        low, high = map(float, np.quantile(out, [(1 - level) / 2, (1 + level) / 2]))
        if high <= low:
            info["ci_warning"] = "degenerate_bootstrap"
        else:
            info["ci"] = [low, high]
    return info


def ranks(a, b, paired, level, seed):
    if paired:
        return sign(a, b, level)
    if min(len(a), len(b)) < 2:
        return dict(block="need_two_per_group")
    pooled = np.r_[a, b]
    n = len(pooled)
    if constant(pooled):
        return dict(block="all_values_tied")
    ties = len(np.unique(pooled)) < n
    use_exact = not ties and min(len(a), len(b)) <= 8 and len(a) * len(b) <= 8000
    method = "exact" if use_exact else "asymptotic"
    result = stats.mannwhitneyu(b, a, alternative="two-sided", method=method, use_continuity=True)
    u = float(result.statistic)
    p = float(result.pvalue)
    # For small tied samples enumerate allocations using the absolute centered U.
    if ties and n <= 22 and math.comb(n, len(b)) <= 20000:
        r = stats.rankdata(pooled)
        center = len(b) * (n + 1) / 2
        distance = abs(u - len(a) * len(b) / 2)
        extreme = sum(abs(sum(t) - center) >= distance for t in combinations(r, len(b)))
        p = float(extreme / math.comb(n, len(b)))
        method = "exact_label_permutation"
    ci = boot(a, b, level, np.random.default_rng(seed))
    return dict(
        test="Mann-Whitney U",
        method=method,
        statistic=u,
        p=p,
        ties=ties,
        effect="Cliff delta: P(B>A) - P(B<A)",
        estimate=2 * u / (len(a) * len(b)) - 1,
        seed=str(seed),
        **ci,
    )


def rank_omnibus(groups):
    if min(map(len, groups)) < 2:
        return dict(block="need_two_per_group")
    if constant(np.concatenate(groups)):
        return dict(block="all_values_tied")
    h, p = stats.kruskal(*groups)
    n = sum(map(len, groups))
    return dict(
        test="Kruskal-Wallis",
        statistic=float(h),
        df=len(groups) - 1,
        p=float(p),
        rank_epsilon_squared=float(h / (n - 1)),
        small_cell=min(map(len, groups)) < 5,
    )


def spearman_p(a, b, seed):
    """Exchangeability under independence. Two tails defined by absolute correlation."""
    from itertools import permutations

    n = len(a)
    if n >= 500:
        return float(stats.spearmanr(a, b).pvalue), "large_sample_t"
    x = stats.rankdata(a) - (n + 1) / 2
    y = stats.rankdata(b) - (n + 1) / 2
    limit = abs(float(x @ y))
    if n <= 7:
        exceed = sum(abs(float(x @ z)) >= limit for z in permutations(y))
        return exceed / math.factorial(n), "exact_permutation"
    rng = np.random.default_rng(seed)
    exceed = 0
    for _ in range(20):
        samples = rng.permuted(np.broadcast_to(y, (500, n)), axis=1)
        exceed += int((np.abs((samples * x).sum(axis=1)) >= limit).sum())
    return (1 + exceed) / 10001, "permutation_10000_plus_one"


def corr(a, b, how, level, seed):
    n = len(a)
    if n < 4:
        return dict(block="need_four_complete_units")
    if constant(a) or constant(b):
        return dict(block="constant_field")
    if how == "pearson":
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            r, p = stats.pearsonr(a, b)
        if caught:
            return dict(block="unstable_pearson")
        r = float(r)
        out = dict(
            test="Pearson",
            statistic=r,
            effect="r",
            estimate=r,
            p=float(p),
            df=n - 2,
            ci_method="Fisher z",
            level=level,
        )
        if abs(r) >= 1 - 1e-14:
            return dict(**out, ci=None, ci_warning="near_perfect_dependence_check_derivation")
        half = stats.norm.isf((1 - level) / 2) / math.sqrt(n - 3)
        return dict(**out, ci=list(map(float, np.tanh(np.arctanh(r) + [-half, half]))))
    rho = float(stats.spearmanr(a, b).statistic)
    p, method = spearman_p(a, b, seed)
    ci = boot(a, b, level, np.random.default_rng(seed + 1), paired=True)
    return dict(
        test="Spearman",
        statistic=rho,
        effect="rho",
        estimate=rho,
        p=p,
        p_method=method,
        seed=str(seed),
        **ci,
    )


def association(plan, request, by_name):
    g = request.get("group", "all")
    x, y = request["x"], request["y"]
    out = dict(**request)
    out["group"] = g
    left, right = by_name[x], by_name[y]
    if left["blocks"] or right["blocks"]:
        return dict(**out, block="review_endpoint_before_correlation")

    def index(ep):
        return {tuple(u["id"]): u["value"] for u in ep["units"][g] if u["included"]}

    a, b = index(left), index(right)
    ids = sorted(set(a) & set(b))
    denom = max(
        left["loss_by_group"][g]["expected_units"], right["loss_by_group"][g]["expected_units"]
    )
    loss = 1 - len(ids) / denom if denom else 1.0
    out.update(
        n=len(ids),
        ids=ids,
        unit_loss=loss,
        unmatched_left=len(a) - len(ids),
        unmatched_right=len(b) - len(ids),
    )
    if loss > plan.get("max_loss", 0.2) + 1e-12:
        return dict(**out, block="excess_joint_loss")
    xs, ys = np.array([a[i] for i in ids]), np.array([b[i] for i in ids])
    out.update(corr(xs, ys, request["method"], plan.get("confidence", 0.95), seed_for(plan, request)))
    return out


def evaluate(ep, plan, spec):
    gs = ep["groups"]
    paired = plan["design"] == "paired"
    level = plan.get("confidence", 0.95)
    how = ep["method"]
    ep.update(summary={}, contrasts=[], diagnostics={})
    arrays = {}
    keys = {}
    for g in gs:
        members = [u for u in ep["units"][g] if u["included"]]
        keys[g] = [u["id"] for u in members]
        arrays[g] = np.array([u["value"] for u in members], dtype=float)
        info = summary(arrays[g], level)
        ep["summary"][g] = info
        if ep["blocks"]:
            info["mean_ci"] = None
        if len(members):
            lo, hi = info["fences"]
            for u in members:
                u["outlier"] = not lo <= u["value"] <= hi
        if not paired:
            ep["warnings"].extend(f"{w}:{g}" for w in caution(info))
    if paired:
        a, b = gs
        need(keys[a] == keys[b], "Pairing error. Stop and inspect unit identifiers.")
        d = arrays[b] - arrays[a]
        info = summary(d, level)
        if ep["blocks"]:
            info["mean_ci"] = None
        ep["diagnostics"]["paired_differences"] = info
        ep["warnings"].extend(f"{w}:difference" for w in caution(info))
    elif len(gs) > 1:
        diag = spread(list(arrays.values()))
        ep["diagnostics"]["variance"] = diag
        if diag.get("p", 1) < 0.05:
            ep["warnings"].append("unequal_spread")
    if how == "describe" or len(gs) == 1:
        return
    if len(gs) > 2:
        if ep["blocks"]:
            omni = {"block": "review_endpoint"}
        elif how == "mean":
            omni = welch(list(arrays.values()))
        else:
            omni = rank_omnibus(list(arrays.values()))
        ep["omnibus"] = omni
    for a, b in combinations(gs, 2):
        result = dict(A=a, B=b, n_A=len(arrays[a]), n_B=len(arrays[b]))
        if ep["blocks"]:
            result["block"] = "review_endpoint"
        elif how == "mean":
            result.update(mean_test(arrays[a], arrays[b], paired, level))
            if "important" in spec:
                result["important"] = spec["important"]
        else:
            if min(len(arrays[a]), len(arrays[b])) < 10:
                ep["warnings"].append(f"rank_small_sample:{a}/{b}")
            seed = seed_for(plan, [ep["field"], a, b])
            result.update(ranks(arrays[a], arrays[b], paired, level, seed))
        ep["contrasts"].append(result)


def findings(res):
    if "block" in res:
        res["interpretation"] = "withheld"
        return
    res["interpretation"] = (
        "evidence_against_null" if res["reject"] else "inconclusive_not_equivalence"
    )
    if "important" in res:
        low, high = res.get("ci_bonferroni", res["ci"])
        margin = res["important"]
        res["practical"] = (
            "above_margin"
            if low > margin
            else "below_negative_margin"
            if high < -margin
            else "inside_margins"
            if low >= -margin and high <= margin
            else "unresolved"
        )


def analyze(src, plan):

    validate(plan, src)
    entries, flow = population(src, plan)
    level = plan.get("confidence", 0.95)
    endpoints = []
    for spec in plan["outcomes"]:
        ep = endpoint(plan, spec, entries, flow)
        evaluate(ep, plan, spec)
        endpoints.append(ep)
    by_name = {ep["field"]: ep for ep in endpoints}
    assoc = [association(plan, v, by_name) for v in plan.get("correlations", [])]
    contrasts = [r for ep in endpoints for r in ep["contrasts"]]
    omnibus = [ep["omnibus"] for ep in endpoints if "omnibus" in ep]
    imperfect = any(ep["blocks"] for ep in endpoints)
    for family in (contrasts, omnibus, assoc):
        holm(family, level)
        for result in family:
            findings(result)
            imperfect |= "block" in result or "ci_warning" in result
    data = dict(
        case_id=plan["case_id"],
        status="partial" if imperfect else "computed",
        confidence=level,
        seed=plan.get("seed", 2601),
        design=plan["design"],
        unit_key=plan["unit_key"],
        basis=plan["basis"],
        source={**{k: v for k, v in src.items() if k != "rows"}, "count": len(entries)},
        population=flow,
        outcomes=endpoints,
        correlations=assoc,
        families=dict(contrasts=len(contrasts), omnibus=len(omnibus), correlations=len(assoc)),
        adjustment="Holm within each family including blocked planned tests",
        version=1,
    )
    check_finite(data)
    return data
