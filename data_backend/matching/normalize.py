"""L2 name normalization: fold case, width and punctuation away.

Keeps ASCII letters/digits and CJK ideographs so Chinese school names
survive; everything else (spaces, dashes, dots, parens, fullwidth forms)
collapses. NFKC first so fullwidth latin like `ＵＣＢ` folds too.
"""

from __future__ import annotations

import re
import unicodedata

_KEEP = re.compile(r"[^0-9a-z一-鿿]+")


def normalize(name: str) -> str:
    folded = unicodedata.normalize("NFKC", name).casefold()
    return _KEEP.sub("", folded)
