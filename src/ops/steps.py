"""The order of the build. run_pipeline.py runs these steps; the first gate checks that all of them passed."""

BUILD_STEPS = ["universe", "nav", "benchmark", "portfolios", "ter", "quality", "warehouse", "metrics", "analysis",
               "inference", "coverage", "export", "report", "checklist", "test"]
AFTER_BUILD = ["gates", "publish"]              # run only when named: they judge and release a finished build
COMMANDS = ["status", "inbox", "refresh"]       # one at a time, never mixed with steps
