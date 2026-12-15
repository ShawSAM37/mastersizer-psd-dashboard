import math

import pytest

from psd import metrics
from psd.synth import SIZES


def lognormal_cum(median, sigma):
    return [100 * 0.5 * (1 + math.erf((math.log(s) - math.log(median)) / (sigma * math.sqrt(2)))) for s in SIZES]


def test_percentiles_match_lognormal_closed_form():
    median, sigma = 25.0, 0.8
    m = metrics.compute(SIZES, lognormal_cum(median, sigma))
    z = 1.2815516  # standard normal 90th percentile
    assert m.d50 == pytest.approx(median, rel=0.01)
    assert m.d10 == pytest.approx(median * math.exp(-z * sigma), rel=0.02)
    assert m.d90 == pytest.approx(median * math.exp(z * sigma), rel=0.02)
    assert m.span == pytest.approx((m.d90 - m.d10) / m.d50)


def test_means_match_lognormal_closed_form():
    # Volume-weighted log-normal: D[4,3] = median*exp(s^2/2), D[3,2] = median*exp(-s^2/2)
    median, sigma = 30.0, 0.6
    m = metrics.compute(SIZES, lognormal_cum(median, sigma))
    assert m.d43 == pytest.approx(median * math.exp(sigma**2 / 2), rel=0.03)
    assert m.d32 == pytest.approx(median * math.exp(-sigma**2 / 2), rel=0.03)


def test_ssa_scales_with_density():
    cum = lognormal_cum(20, 0.7)
    assert metrics.compute(SIZES, cum, 2.0).ssa == pytest.approx(metrics.compute(SIZES, cum, 1.0).ssa / 2)


def test_flat_curve_is_rejected():
    with pytest.raises(ValueError):
        metrics.compute(SIZES, [0.0] * len(SIZES))


def test_frequency_integrates_to_total_volume():
    cum = lognormal_cum(40, 0.9)
    freq = metrics.frequency(SIZES, cum)
    widths = [math.log10(b) - math.log10(a) for a, b in zip(SIZES, SIZES[1:])]
    assert sum(f * w * 10 for (_, f), w in zip(freq, widths)) == pytest.approx(cum[-1] - cum[0])
