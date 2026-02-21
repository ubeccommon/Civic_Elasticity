# CEI Dimension Diagnostics — Summary

## Bridging Capital Skew (mean = 0.804)

**Root cause**: The three inverse indicators (SGB-II rate, child poverty rate)
have right-skewed raw distributions. Min-max normalization followed by polarity
inversion (`1.0 - score`) concentrates the normalized mass near 1.0.

**Recommended fix**: Rank-based (percentile) normalization. This maps any
distribution to a uniform [0, 1] regardless of raw skewness, while preserving
ordinal information. The rank approach:
- Centers the dimension mean near 0.5 by construction
- Eliminates skew artifacts from polarity inversion
- Is standard in composite index methodology (OECD, JRC)

**Implementation**: Replace `normalize_all_indicators()` in `scoring.py` with
a `PERCENT_RANK() OVER (PARTITION BY indicator_id)` SQL expression, then apply
`1.0 - score` for negative-direction indicators. This is a single-line SQL change.

## Associational Regeneration (α = 0.352)

**Root cause**: AR conflates two conceptually distinct sub-dimensions:
1. **Economic capacity** (GDP, unemployment, population density) — structural
   preconditions that enable civic activity
2. **Civic infrastructure** (Verein density, volunteer rate) — direct measures
   of associational life

These sub-dimensions may correlate weakly or even negatively in practice
(e.g., dense urban areas have high GDP but lower Verein density per capita).

**Options**:
1. **Accept low α**: Report it transparently. Low α ≠ invalid — it means the
   dimension captures a *formative* rather than *reflective* construct. AR is
   better understood as a composite of enabling conditions, not a latent trait.
   Cite: Diamantopoulos & Winklhofer (2001) on formative indicators.
2. **Split AR**: Create two sub-dimensions (economic-capacity, civic-infra)
   with separate weights. This raises the question of how to weight 4
   dimensions instead of 3.
3. **Drop weakest item**: If α-if-deleted shows a specific indicator dragging
   α down, consider removing it.

**Recommendation for doctoral work**: Option 1 (accept + report transparently)
is strongest for a methods chapter. Formative indices are standard in
socioeconomic composites (HDI, SDGs). Sensitivity analysis showing CEI rankings
are stable under AR restructuring strengthens robustness.
