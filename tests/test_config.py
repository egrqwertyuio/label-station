import dataclasses
from pathlib import Path

import pytest

from config import DPI_WARNING, Config, ConfigError, config_from_dict, load_config

PROD = Path(__file__).resolve().parent.parent / "config.yaml"


def good(**kw) -> Config:
    return dataclasses.replace(Config(), label_width_in=4.0, label_height_in=2.0, **kw)


PLACEHOLDER_YAML = "label_width_in: PLACEHOLDER\nlabel_height_in: PLACEHOLDER\n"


def test_config_with_placeholders_is_rejected(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text(PLACEHOLDER_YAML)
    cfg = load_config(f)  # loading itself must work
    assert cfg.label_width_in == "PLACEHOLDER"
    with pytest.raises(ConfigError) as e:
        cfg.ensure_printable()
    msg = str(e.value)
    assert "label_width_in is still PLACEHOLDER" in msg
    assert "label_height_in is still PLACEHOLDER" in msg


def test_production_config_is_resolved_for_p1():
    cfg = load_config(PROD)
    cfg.ensure_printable()
    assert (cfg.width_in, cfg.height_in, cfg.dpi) == (3.0, 1.75, 300)
    assert cfg.dpi_confirmed is True and cfg.warnings() == []
    assert cfg.logo_mode == "disabled" and cfg.barcode_enabled is False


def test_valid_config_prints():
    good().ensure_printable()
    assert good().width_in == 4.0 and good().height_in == 2.0


def test_missing_geometry_names_field():
    with pytest.raises(ConfigError, match="label_width_in is missing"):
        Config(label_height_in=2.0).ensure_printable()


@pytest.mark.parametrize("bad", [0, -1, -0.5, "abc", True, None])
@pytest.mark.parametrize("name", ["label_width_in", "label_height_in"])
def test_bad_geometry_rejected(name, bad):
    cfg = dataclasses.replace(good(), **{name: bad})
    with pytest.raises(ConfigError, match=name):
        cfg.ensure_printable()


@pytest.mark.parametrize(
    "kw,field",
    [
        ({"dpi": 600}, "dpi"),
        ({"density": 16}, "density"),
        ({"density": -1}, "density"),
        ({"speed": 0}, "speed"),
        ({"direction": 2}, "direction"),
        ({"gap_in": -0.1}, "gap_in"),
        ({"logo_mode": "sometimes"}, "logo_mode"),
        ({"barcode_enabled": "yes"}, "barcode_enabled"),
        ({"dpi_confirmed": "false"}, "dpi_confirmed"),
    ],
)
def test_other_invalid_values_rejected(kw, field):
    with pytest.raises(ConfigError, match=field):
        good(**kw).ensure_printable()


def test_dpi_unconfirmed_warns_but_still_prints():
    cfg = good(dpi_confirmed=False)
    cfg.ensure_printable()
    assert cfg.warnings() == [DPI_WARNING]


def test_dpi_confirmed_has_no_warning():
    assert good(dpi_confirmed=True).warnings() == []


def test_unknown_key_rejected():
    with pytest.raises(ConfigError, match="dpii"):
        config_from_dict({"dpii": 300})
