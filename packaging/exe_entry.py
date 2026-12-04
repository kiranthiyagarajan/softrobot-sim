"""Entry point of the Windows executable: same commands as `python -m softrobot_sim`."""
import sys

from softrobot_sim.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
