import pytest

from whygone import Config, ConfigError


def test_from_pyproject(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text('[tool.whygone]\nmax_runs = 5\ntime_limit = 3\ninclude = ["shop"]\n')
    config = Config.from_pyproject(path)
    assert (config.max_runs, config.time_limit, config.include) == (5, 3.0, ("shop",))
    path.write_text("")
    assert Config.from_pyproject(path) == Config()


@pytest.mark.parametrize("bad", [{"nope": 1}, {"max_runs": 0}, {"max_runs": "5"}, {"rerun": 1}])
def test_bad_values(bad):
    with pytest.raises(ConfigError):
        Config.from_mapping(bad)
