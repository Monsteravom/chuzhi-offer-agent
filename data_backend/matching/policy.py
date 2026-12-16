"""Matching policy constants.

All thresholds live here so sensitivity analysis can rerun the pipeline
with different values (spec: Implementation Decisions → 校名匹配).
"""

CONFIDENCE_EXACT = 1.0
CONFIDENCE_NORMALIZED = 0.95
CONFIDENCE_ALIAS = 0.90

# L4 fuzzy matching (ticket 05).
FUZZY_AUTO_PASS = 0.95       # >= auto pass, provided the margin below holds
FUZZY_REVIEW_FLOOR = 0.80    # below auto pass and above floor -> needs review
FUZZY_MIN_MARGIN = 0.05      # best vs runner-up must differ by at least this
FUZZY_MIN_CHARS = 5          # normalized raw shorter than this never fuzzy-matches
