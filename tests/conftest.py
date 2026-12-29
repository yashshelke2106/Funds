"""The tests check the code against facts of release 2026-08, so plain `pytest` must use it whatever the newest release is."""
import os

os.environ.setdefault("CLOSET_RELEASE", "2026-08")
