"""Typed, validated configuration.

Loading never fails just because geometry is unset (so the web UI can start and
explain what is wrong). Anything that prints or previews MUST call
``Config.ensure_printable()`` first; it raises ``ConfigError`` naming every
offending field. See CLAUDE.md invariant 8.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent
PLACEHOLDER = "PLACEHOLDER"
LOGO_MODES = ("inline", "flash", "disabled")
SUPPORTED_DPI = (203, 300)  # the two TT230SM variants

DPI_WARNING = (
    "DPI unverified — labels may be mis-scaled; "
    "run printer self-test to confirm"
)


class ConfigError(ValueError):
    """Config is invalid; message names the offending field(s)."""


@dataclass(frozen=True)
class Config:
    # Geometry. None = key missing; "PLACEHOLDER" = sentinel left in place.
    dpi: int = 300
    dpi_confirmed: bool = False
    x_offset_dots: int = 0      # print-alignment trim: negative = shift everything left
    label_width_in: float | str | None = None
    label_height_in: float | str | None = None
    # Media / quality
    gap_in: float = 0.12
    density: int = 8
    speed: int = 3
    direction: int = 1
    # Content
    logo_mode: str = "disabled"
    logo_path: str = "./assets/logo.png"
    logo_flash_name: str = "LOGO.BMP"
    ttf_font_path: str = "./assets/fonts/LiberationSans-Bold.ttf"
    barcode_enabled: bool = False
    # Transport / runtime / AP
    device_path: str = "/dev/usb/lp0"
    writable_dir: str = "/run/labelstation"
    ap_ssid: str = "LabelStation"
    ap_password: str = ""
    footer_credit: str = ""     # optional line shown in the page footer, e.g. "by Jane Doe"

    def problems(self) -> list[str]:
        """Every reason this config must not be used to print, one per field."""
        out: list[str] = []
        for name in ("label_width_in", "label_height_in"):
            v = getattr(self, name)
            if v is None:
                out.append(f"{name} is missing from config.yaml")
            elif v == PLACEHOLDER:
                out.append(f"{name} is still {PLACEHOLDER} — measure the label and set it")
            elif not _is_positive_number(v):
                out.append(f"{name} must be a positive number (got {v!r})")
        if self.dpi not in SUPPORTED_DPI or isinstance(self.dpi, bool):
            out.append(f"dpi must be one of {SUPPORTED_DPI} (got {self.dpi!r})")
        if not isinstance(self.dpi_confirmed, bool):
            out.append(f"dpi_confirmed must be true/false (got {self.dpi_confirmed!r})")
        if not _is_int(self.x_offset_dots):
            out.append(f"x_offset_dots must be an integer (got {self.x_offset_dots!r})")
        if not _is_number(self.gap_in) or self.gap_in < 0:
            out.append(f"gap_in must be a number >= 0 (got {self.gap_in!r})")
        if not _is_int(self.density) or not 0 <= self.density <= 15:
            out.append(f"density must be an integer 0-15 (got {self.density!r})")
        if not _is_number(self.speed) or self.speed <= 0:
            out.append(f"speed must be a positive number (got {self.speed!r})")
        if self.direction not in (0, 1) or isinstance(self.direction, bool):
            out.append(f"direction must be 0 or 1 (got {self.direction!r})")
        if self.logo_mode not in LOGO_MODES:
            out.append(f"logo_mode must be one of {LOGO_MODES} (got {self.logo_mode!r})")
        if not isinstance(self.barcode_enabled, bool):
            out.append(f"barcode_enabled must be true/false (got {self.barcode_enabled!r})")
        if not isinstance(self.footer_credit, str) or len(self.footer_credit) > 80:
            out.append("footer_credit must be text of at most 80 characters")
        return out

    def ensure_printable(self) -> None:
        """Raise ConfigError unless print/preview is allowed (constraint 5)."""
        probs = self.problems()
        if probs:
            raise ConfigError("Config invalid, refusing to print: " + "; ".join(probs))

    def warnings(self) -> list[str]:
        """Non-blocking conditions the UI must show persistently."""
        return [] if self.dpi_confirmed is True else [DPI_WARNING]

    @property
    def width_in(self) -> float:
        """Validated label width; call ensure_printable() first."""
        self.ensure_printable()
        return float(self.label_width_in)  # type: ignore[arg-type]

    @property
    def height_in(self) -> float:
        self.ensure_printable()
        return float(self.label_height_in)  # type: ignore[arg-type]


def resolve_path(p: str) -> str:
    """Relative paths in config.yaml are relative to the app directory, not the CWD."""
    path = Path(p)
    return str(path if path.is_absolute() else (ROOT / path).resolve())


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_positive_number(v: Any) -> bool:
    return _is_number(v) and v > 0


def config_from_dict(data: dict[str, Any]) -> Config:
    """Build a Config; unknown keys are an error (typos must not pass silently)."""
    known = {f.name for f in dataclasses.fields(Config)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ConfigError(f"Unknown config key(s): {', '.join(unknown)}")
    return Config(**data)


def load_config(path: str | Path = "config.yaml") -> Config:
    """Load config.yaml. Does not require printable geometry (see module doc)."""
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")
    return config_from_dict(data)
