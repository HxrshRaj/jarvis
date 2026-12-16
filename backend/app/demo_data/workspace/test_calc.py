import pytest

from calc import add, average


def test_add():
    assert add(2, 3) == 5


def test_average():
    assert average([2, 4, 9]) == 5


def test_average_of_nothing_is_an_error():
    with pytest.raises(ValueError):
        average([])
