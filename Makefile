.PHONY: local-init local-up local-down local-logs frontend-build

local-init:
	./scripts/init-local.sh

local-up: local-init
	docker compose up --build -d

local-down:
	docker compose down

local-logs:
	docker compose logs -f app

frontend-build:
	cd frontend && npm run build
