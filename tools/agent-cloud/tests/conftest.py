"""Keep SDK discovery away from the developer's profiles."""

import os

os.environ["MODAL_CONFIG_PATH"] = os.devnull
os.environ["XDG_CONFIG_HOME"] = os.devnull
