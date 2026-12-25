"""In a test, get the reason of the failure instead of "assert x in [...]"."""

import whygone


def even_and_small(numbers: list[int]) -> list[int]:
    return [n for n in numbers if n % 2 == 0 and n < 100]


def test_104_is_kept() -> None:
    whygone.assert_present(104, even_and_small, [1, 2, 104])


if __name__ == "__main__":
    try:
        test_104_is_kept()
    except AssertionError as error:
        print(error)
