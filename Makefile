PY ?= python
# One study month, e.g. `make refresh RELEASE=2026-11`. Default: the newest file in releases/.
RELEASE ?=
RUN = $(PY) run_pipeline.py $(if $(RELEASE),--release $(RELEASE))

STEPS = universe nav benchmark portfolios ter quality warehouse metrics analysis inference coverage \
        export report checklist

.PHONY: setup all offline test status inbox refresh gates publish $(STEPS)

setup:
	$(PY) -m pip install -r requirements.txt

all:
	$(RUN)

offline:
	$(RUN) --offline

# Plain pytest, so the log of the last build stays as it is. The tests are written for 2026-08.
test: export CLOSET_RELEASE = 2026-08
test:
	$(PY) -m pytest -q

$(STEPS):
	$(RUN) $@

# The monthly routine: refresh does fetch + inbox + status + build + gates; publish repeats the gates first.
status inbox refresh gates publish:
	$(RUN) $@
