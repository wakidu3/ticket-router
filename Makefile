.PHONY: install test run classify-ticket

install:
	pip install -e ".[dev]"

test:
	pytest

run:
	uvicorn src.api.webhook:app --reload

classify-ticket:
	@test -n "$(KEY)" || (echo "Usage: make classify-ticket KEY=TR-1" && exit 1)
	python -m src.cli $(KEY)
