"""Exact binomial confidence intervals (Clopper-Pearson), stdlib only.

``cps eval`` reports k/n per condition. With n = 3 a k/n alone hides how
little it says, so every k/n is reported beside its Clopper-Pearson interval.

The interval comes from the beta-distribution form of the exact binomial
test::

    lower = B(alpha/2;     k,     n - k + 1)    (0 when k = 0)
    upper = B(1 - alpha/2; k + 1, n - k)        (1 when k = n)

where ``B(q; a, b)`` is the q-quantile of a Beta(a, b) distribution.

#: Source: C. J. Clopper and E. S. Pearson, "The use of confidence or fiducial
#: limits illustrated in the case of the binomial", Biometrika 26(4):404-413,
#: 1934 (the method); the beta-quantile form is the one in L. D. Brown,
#: T. T. Cai and A. DasGupta, "Interval Estimation for a Binomial Proportion",
#: Statistical Science 16(2):101-133, 2001, section 4.2.1, and in R's
#: ``binom.test``. The regularised incomplete beta function is evaluated by
#: its continued fraction (NIST DLMF 8.17.22) with the modified Lentz method
#: (Press et al., Numerical Recipes, 3rd ed., 2007, sections 5.2 and 6.4).
#: Population: none; this is exact maths, not a measured threshold.

The quantile is found by bisection on ``I_x(a, b)``, which is monotonic in
``x``, so the result does not depend on a starting guess. Tests pin it
against closed forms (k = 0, k = n) and published ``binom.test`` values.
"""

from __future__ import annotations

import math

#: The conventional 95% two-sided interval.
#: Population: none; a reporting convention, not a measured value.
DEFAULT_ALPHA = 0.05

_EPS = 1e-15
_TINY = 1e-300
_MAX_ITER = 500


def _beta_cf(a: float, b: float, x: float) -> float:
    """The continued fraction for I_x(a, b) (DLMF 8.17.22), modified Lentz."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > _TINY else _TINY)
    h = d
    for m in range(1, _MAX_ITER + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > _TINY else _TINY)
        c = 1.0 + aa / c
        c = c if abs(c) > _TINY else _TINY
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > _TINY else _TINY)
        c = 1.0 + aa / c
        c = c if abs(c) > _TINY else _TINY
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            return h
    raise ArithmeticError(f"incomplete beta did not converge for a={a}, b={b}, x={x}")


def betainc(a: float, b: float, x: float) -> float:
    """The regularised incomplete beta function I_x(a, b), for a, b > 0."""
    if a <= 0 or b <= 0:
        raise ValueError("a and b must be positive")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    front = math.exp(log_front)
    # The fraction converges fast for x < (a + 1) / (a + b + 2); use the
    # symmetry I_x(a, b) = 1 - I_{1-x}(b, a) on the other side.
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_cf(a, b, x) / a
    return 1.0 - front * _beta_cf(b, a, 1.0 - x) / b


def beta_ppf(q: float, a: float, b: float) -> float:
    """The q-quantile of Beta(a, b): the x with I_x(a, b) = q, by bisection."""
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be from 0 to 1")
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if betainc(a, b, mid) < q:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-15:
            break
    return (lo + hi) / 2.0


def clopper_pearson(k: int, n: int, alpha: float = DEFAULT_ALPHA) -> tuple[float, float] | None:
    """The two-sided ``1 - alpha`` Clopper-Pearson interval for k successes
    in n trials, or None when n is 0 (no graded run, no interval)."""
    if n < 0 or not 0 <= k <= n:
        raise ValueError(f"need 0 <= k <= n, got k={k}, n={n}")
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be between 0 and 1")
    if n == 0:
        return None
    lower = 0.0 if k == 0 else beta_ppf(alpha / 2.0, k, n - k + 1)
    upper = 1.0 if k == n else beta_ppf(1.0 - alpha / 2.0, k + 1, n - k)
    return (lower, upper)


def fmt_interval(interval: tuple[float, float] | None) -> str:
    if interval is None:
        return "-"
    return f"[{interval[0]:.2f}, {interval[1]:.2f}]"
