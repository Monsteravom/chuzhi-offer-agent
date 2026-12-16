"""Agent tests need school_mapping built (the view joins it for filters)."""

import pytest

from data_backend.matching.build import build_all
from data_backend.matching.resolver import load_resolver


@pytest.fixture(scope="module", autouse=True)
def built_mapping(db):
    build_all(db, load_resolver(db))
    return db
