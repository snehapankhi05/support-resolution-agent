"""The damage-demo insert refuses every database except support_ui."""

import pytest

from scripts.demo_damage_case import (
    OPEN_SKU,
    PHOTO_CASES,
    REVIEW_SKU,
    DemoDatabaseRefused,
    require_demo_database,
)


def test_support_ui_is_allowed():
    require_demo_database("support_ui")


@pytest.mark.parametrize("name", ["support", "support_test", "support_eval", None])
def test_other_databases_are_refused(name: str | None):
    with pytest.raises(DemoDatabaseRefused):
        require_demo_database(name)


def test_upload_orders_are_separate_from_the_fan_and_lamp():
    skus = [sku for sku, _name, _amount, _days in PHOTO_CASES]
    assert len(skus) == 3
    assert len(set(skus)) == 3
    assert OPEN_SKU not in skus
    assert REVIEW_SKU not in skus
