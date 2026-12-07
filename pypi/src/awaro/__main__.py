"""python -m awaro: the same as the `awaro` command."""
import sys

from .cli import main

sys.exit(main())
