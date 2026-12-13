"""GUI, command-line and subprocess entry points for SVG2ASS."""

import sys
from pathlib import Path

# A source checkout, a wheel and the stand-alone distribution must all start
# the very same worker. Never rely on the working directory of an opened file.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--trace-worker":
        from svg2ass.worker import worker_main

        return worker_main(args[1])
    if args == ["--batch-worker"]:
        from svg2ass.batch_engine import batch_main

        return batch_main()
    if args and args[0] == "--trace":
        from svg2ass.cli import cli

        return cli(args[1:])
    from svg2ass.app import launch

    return launch(args)


if __name__ == "__main__":
    sys.exit(main())
