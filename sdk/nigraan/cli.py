import sys


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print("usage: nigraan eval SUITE.yaml [--only ID ...] [--out report.json] [--offline] [--skip-judge]")
        return 0
    if args[0] == "eval":
        from .evals import main as eval_main

        return eval_main(args[1:])
    print(f"unknown command '{args[0]}'", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
