import argparse

ap = argparse.ArgumentParser(
    prog="ferry-tui",
    description="Terminal dashboard for ferry: tickets, progress and live log. "
                "Keys: a answer · r resume · s stop · o open · p PR · l full log · Tab switch pane (narrow) · q quit.")
ap.parse_args()

from .app import main  # noqa: E402  (import after --help so it works without a terminal)

main()
