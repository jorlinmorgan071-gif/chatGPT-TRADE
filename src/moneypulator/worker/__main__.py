"""``python -m moneypulator.worker`` - run the mission worker process."""

from __future__ import annotations

from .runner import main

if __name__ == "__main__":
    raise SystemExit(main())
