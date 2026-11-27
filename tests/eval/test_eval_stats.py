"""Clopper-Pearson intervals against values a human can check elsewhere."""

from __future__ import annotations

import pytest

from cps_harness.eval.stats import beta_ppf, betainc, clopper_pearson, fmt_interval

#: (k, n) -> 95% interval, to 7 decimals. Source: R ``binom.test(k, n)$conf.int``
#: (R's exact Clopper-Pearson interval): 5/10 gives 0.1870860-0.8129140, 7/20
#: gives 0.1539092-0.5921885, 0/10 gives 0-0.3084971. The k/3 rows are the
#: n = 3 cases cps eval reports by default; each row was also re-derived by
#: bisecting the exact binomial tail sums (stdlib ``math.comb``) when written.
KNOWN = {
    (0, 3): (0.0, 0.7075982),
    (1, 3): (0.0084038, 0.9057007),
    (2, 3): (0.0942993, 0.9915962),
    (3, 3): (0.2924018, 1.0),
    (0, 10): (0.0, 0.3084971),
    (5, 10): (0.1870860, 0.8129140),
    (10, 10): (0.6915029, 1.0),
    (7, 20): (0.1539092, 0.5921885),
    (25, 50): (0.3552730, 0.6447270),
}


@pytest.mark.parametrize(("k", "n"), sorted(KNOWN))
def test_clopper_pearson_matches_published_values(k, n):
    lower, upper = clopper_pearson(k, n)
    want_lower, want_upper = KNOWN[(k, n)]
    assert lower == pytest.approx(want_lower, abs=5e-8)
    assert upper == pytest.approx(want_upper, abs=5e-8)


@pytest.mark.parametrize("n", [1, 2, 3, 7, 30])
def test_the_edges_match_their_closed_forms(n):
    # k = 0: upper = 1 - (alpha/2)^(1/n); k = n: lower = (alpha/2)^(1/n).
    assert clopper_pearson(0, n) == pytest.approx((0.0, 1 - 0.025 ** (1 / n)), abs=1e-12)
    assert clopper_pearson(n, n) == pytest.approx((0.025 ** (1 / n), 1.0), abs=1e-12)


def test_k_of_one_matches_its_closed_form():
    # k = 1: lower = 1 - (1 - alpha/2)^(1/n).
    for n in (2, 5, 40):
        assert clopper_pearson(1, n)[0] == pytest.approx(1 - 0.975 ** (1 / n), abs=1e-12)


def test_a_wider_alpha_gives_a_narrower_interval():
    lo95, hi95 = clopper_pearson(2, 3)
    lo80, hi80 = clopper_pearson(2, 3, alpha=0.2)
    assert lo95 < lo80 < hi80 < hi95


def test_no_graded_run_has_no_interval():
    assert clopper_pearson(0, 0) is None
    assert fmt_interval(None) == "-"
    assert fmt_interval(clopper_pearson(2, 3)) == "[0.09, 0.99]"


@pytest.mark.parametrize(("k", "n", "alpha"), [(4, 3, 0.05), (-1, 3, 0.05), (1, 3, 0.0)])
def test_bad_arguments_are_refused(k, n, alpha):
    with pytest.raises(ValueError):
        clopper_pearson(k, n, alpha)


def test_incomplete_beta_known_points():
    assert betainc(2.0, 2.0, 0.5) == pytest.approx(0.5, abs=1e-14)  # symmetric
    assert betainc(1.0, 1.0, 0.3) == pytest.approx(0.3, abs=1e-14)  # uniform
    assert betainc(1.0, 3.0, 0.2) == pytest.approx(1 - 0.8**3, abs=1e-14)
    assert beta_ppf(0.3, 1.0, 1.0) == pytest.approx(0.3, abs=1e-12)
