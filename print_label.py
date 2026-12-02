"""CLI: print one label.

  python3 print_label.py --template device --set panel_name=LP-1A \\
      --set device_name="Main Breaker" --set device_type="Breaker 800A" [--mock]
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from pathlib import Path

import printer
from config import ConfigError, load_config
from logo_tool import LogoError
from standard_templates import TEMPLATES
from tspl import LayoutError, TemplateError, build_job

HERE = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--template", required=True, choices=sorted(TEMPLATES))
    ap.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
    ap.add_argument("--copies", type=int, default=1)
    ap.add_argument("--mock", action="store_true", help="write .prn + .png instead of printing")
    ap.add_argument("--out", help="mock output dir (default: config writable_dir)")
    ap.add_argument("--config", default=str(HERE / "config.yaml"))
    ap.add_argument("--density", type=int, help="override print darkness 0-15 for this print only")
    ap.add_argument("--speed", type=float, help="override print speed (inches/second) for this print only")
    a = ap.parse_args(argv)

    values: dict[str, str] = {}
    for item in a.set:
        key, sep, val = item.partition("=")
        if not sep:
            print(f"error: --set expects FIELD=VALUE, got {item!r}", file=sys.stderr)
            return 2
        values[key] = val

    try:
        cfg = load_config(a.config)
        overrides = {k: v for k, v in (("density", a.density), ("speed", a.speed)) if v is not None}
        if overrides:
            cfg = dataclasses.replace(cfg, **overrides)   # validated by build_job via ensure_printable
        for w in cfg.warnings():
            print(f"WARNING: {w}", file=sys.stderr)
        job = build_job(TEMPLATES[a.template], values, cfg, copies=a.copies)
        for w in job.warnings:
            print(f"warning: {w}", file=sys.stderr)
        if a.mock:
            stem = f"{a.template}-{time.strftime('%Y%m%d-%H%M%S')}"
            prn, png = printer.mock(job, cfg, a.out or cfg.writable_dir, stem)
            print(f"mock: wrote {prn} and {png}")
        else:
            via = printer.send(job, cfg)
            print(f"sent {len(job.to_bytes())} bytes via {via} "
                  f"({cfg.width_in}x{cfg.height_in} in @ {cfg.dpi} dpi)")
    except (ConfigError, TemplateError, LayoutError, LogoError, printer.PrinterError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
