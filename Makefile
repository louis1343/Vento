.PHONY: install uninstall test pentest privacy-audit all-checks

install:
	bash ./install.sh

uninstall:
	bash ./uninstall.sh

test:
	PYTHONPATH=src python3 -m unittest discover -s tests/unit -v
	PYTHONPATH=src python3 -m unittest discover -s tests/integration -v

pentest:
	PYTHONPATH=src python3 scripts/run_pentest.py --report SECURITY_PENTEST_REPORT.md

privacy-audit:
	python3 scripts/audit_repo_privacy.py

all-checks: test pentest privacy-audit
