"""What must hold for any portfolio, not only for the hand-worked examples in test_metrics_core.py and test_analysis_core.py.

Hypothesis invents the inputs. They are small made-up weights that test formulas; nothing here enters the pipeline (D-008).
The same inputs are drawn on every run. Hypothesis is a development tool (requirements-dev.lock), so where only the pipeline's
own packages are installed these tests are skipped.
"""
import math

import pytest

pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from src.analysis.core import classify, decompose, passive_construct_as, stable_band
from src.metrics.core import MetricInputError, active_share, renormalise, turnover

settings.register_profile("repo", derandomize=True, database=None, deadline=None, max_examples=150,
                          suppress_health_check=[HealthCheck.too_slow])
settings.load_profile("repo")

EPS = 1e-12
STOCKS, OTHERS = "ABCDEFGH", "STUVWXYZ"


def _scaled(d: dict[str, int]) -> dict[str, float]:
    total = sum(d.values())
    return {k: n / total for k, n in d.items()}


def portfolio(keys=STOCKS):
    """Long-only weights that sum to 1, from one stock to eight, with weights down to about a millionth."""
    return st.dictionaries(st.sampled_from(keys), st.integers(1, 1_000_000), min_size=1).map(_scaled)


def with_shorts(keys=STOCKS):
    """Weights that sum to 1 where some are below zero, as a net short future leaves them (D-020)."""
    return (st.dictionaries(st.sampled_from(keys), st.integers(-50, 1000), min_size=1)
            .filter(lambda d: sum(d.values()) > 0).map(_scaled))


def renaming():
    """Old ISIN -> new ISIN, one to one, for any subset of the stocks. New names are never old ones."""
    return st.sets(st.sampled_from(STOCKS)).map(lambda s: {k: k.lower() for k in s})


def near(a, b):
    return a == pytest.approx(b, abs=EPS)


# ---- active share ------------------------------------------------------------------------------
@given(portfolio(), portfolio())
def test_active_share_is_a_symmetric_fraction(a, b):
    x = active_share(a, b)
    assert -EPS <= x <= 1 + EPS and near(x, active_share(b, a))


@given(portfolio(), portfolio())
def test_active_share_is_zero_only_for_equal_weights(a, b):
    assert active_share(a, a) == 0
    same = all(abs(a.get(k, 0) - b.get(k, 0)) <= EPS for k in set(a) | set(b))
    assert (active_share(a, b) <= EPS) == same


@given(portfolio(), portfolio(OTHERS))
def test_active_share_is_one_without_a_common_stock(a, b):
    assert near(active_share(a, b), 1)


@given(with_shorts(), with_shorts())
def test_active_share_is_one_minus_the_overlap(a, b):
    overlap = math.fsum(min(a.get(k, 0), b.get(k, 0)) for k in set(a) | set(b))
    assert near(active_share(a, b), 1 - overlap)


@given(portfolio(), portfolio(), portfolio())
def test_active_share_obeys_the_triangle_inequality(a, b, c):
    assert active_share(a, c) <= active_share(a, b) + active_share(b, c) + EPS


# ---- renormalising -----------------------------------------------------------------------------
@given(portfolio(), st.sets(st.sampled_from(STOCKS)), st.floats(0.01, 100))
def test_renormalise_rescales_what_is_left(w, drop, scale):
    raw = {k: v * scale for k, v in w.items()}
    left = set(w) - drop
    if not left:
        with pytest.raises(MetricInputError, match="nothing left"):
            renormalise(raw, drop)
        return
    kept, dropped = renormalise(raw, drop)
    assert set(kept) == left and near(math.fsum(kept.values()), 1)
    assert near(dropped, math.fsum(w[k] for k in drop & set(w)))                       # a share, whatever the units
    assert all(kept[k] == pytest.approx(w[k] / (1 - dropped), rel=1e-6) for k in left)  # proportions unchanged
    again, nothing = renormalise(kept)
    assert near(nothing, 0) and all(near(again[k], kept[k]) for k in left)


# ---- turnover ----------------------------------------------------------------------------------
@given(with_shorts(), renaming())
def test_a_changed_isin_alone_is_not_turnover(w, isin_map):
    after = {isin_map.get(k, k): v for k, v in w.items()}
    assert near(turnover(w, after, isin_map), 0)


@given(portfolio(), portfolio(), renaming())
def test_turnover_is_the_active_share_between_two_months_on_new_isins(prev, curr, isin_map):
    old, new = ({isin_map.get(k, k): v for k, v in w.items()} for w in (prev, curr))
    assert near(turnover(prev, curr, isin_map), active_share(old, new))
    assert near(turnover(prev, new, isin_map), turnover(prev, curr))                   # the map undoes the renaming


@given(portfolio(), portfolio(), st.sampled_from(STOCKS), st.sampled_from(STOCKS))
def test_mapping_two_isins_to_one_never_adds_turnover(prev, curr, old, new):
    assert turnover(prev, curr, {old: new}) <= turnover(prev, curr) + EPS


# ---- the two parts of active share -------------------------------------------------------------
@given(portfolio(STOCKS + OTHERS), portfolio())
def test_the_parts_add_up_and_the_outside_weight_is_a_floor(fund, index):
    d = decompose(fund, index)
    assert near(d["within_part"] + d["out_part"], d["active_share"]) and near(d["active_share"], active_share(fund, index))
    assert near(d["out_of_index_weight"], math.fsum(v for k, v in fund.items() if k not in index))
    assert near(d["out_part"], d["out_of_index_weight"] / 2) and d["active_share"] >= d["out_of_index_weight"] - EPS


@given(portfolio(), st.floats(0.01, 1))
def test_index_plus_an_outside_sleeve_scores_the_sleeve(index, share):
    assert near(passive_construct_as(index, index, in_share=share), 1 - share)


# ---- classification ----------------------------------------------------------------------------
LABELS = {"truly_active", "closet", "closet_underperforming", "not_classified"}
FRACTION = st.floats(0, 1)


@given(st.floats(), st.floats(), FRACTION)
@example(math.inf, 0.0, 0.4)
@example(math.nan, 0.0, 0.4)
def test_every_fund_gets_exactly_one_label(value, excess, threshold):
    label = classify(value, excess, threshold)
    assert label in LABELS and (label == "not_classified") == (not math.isfinite(value))


@given(FRACTION, st.floats(-1, 1), FRACTION, FRACTION)
def test_a_higher_threshold_never_makes_a_fund_active(value, excess, t1, t2):
    low, high = (classify(value, excess, t) for t in sorted((t1, t2)))
    assert low == high or (low == "truly_active" and high == ("closet_underperforming" if excess < 0 else "closet"))


@given(st.lists(FRACTION, min_size=1, max_size=20), FRACTION, FRACTION)
def test_any_threshold_in_the_stable_band_gives_the_same_groups(values, threshold, u):
    low, high = stable_band(values, threshold)
    low, high = (0.0 if math.isnan(low) else low), (1.0 if math.isnan(high) else high)
    other = high - u * (high - low)                # anywhere from the upper end of the band down to just above the lower one
    if low < other:
        assert [classify(v, 1, other) for v in values] == [classify(v, 1, threshold) for v in values]
