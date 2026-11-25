"""Keep the original model connection check command available."""

from .research.model_client import main

if __name__ == "__main__":
    raise SystemExit(main())
