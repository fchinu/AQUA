"""Allow ``python3 -m aqua <config.yml>``."""
import sys

from .cli import main

sys.exit(main())
