from shop import total_after_discount


def test_original_total():
    assert total_after_discount(100) == 100
