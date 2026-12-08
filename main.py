"""ProjectIQ entry point."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from projectiq.cli import run, wants_cli
    if wants_cli(sys.argv):
        sys.exit(run(sys.argv))
    from projectiq.ui.app import main
    sys.exit(main())
