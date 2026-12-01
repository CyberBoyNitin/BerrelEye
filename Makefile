.PHONY: dev gateway ml web contextdrop build up down install test

dev:
	docker compose up --build

gateway:
	cd apps/gateway && go run ./cmd/server

ml:
	cd apps/ml-service && uvicorn app:app --port 8001 --reload

web:
	cd apps/web && npm run dev

contextdrop:
	cd apps/contextdrop && cargo build --release -p contextdrop-server -p contextdrop-mcp

build: contextdrop
	mkdir -p bin
	cd apps/gateway && go build -o ../../bin/berreleye-gateway ./cmd/server
	cd apps/web && npm run build

up:
	python scripts/berreleye.py up --with-web

down:
	python scripts/berreleye.py down

install:
	python scripts/integrate.py --harness auto

migrate:
	@echo "Migrations run automatically on gateway boot (postgres mode)."

seed:
	@echo "Set SEED_DEMO=true to seed demo org + registry on boot."

test:
	cd apps/gateway && go test ./...
	cd apps/contextdrop && cargo test -p contextdrop-core -p contextdrop-mcp
	cd apps/ml-service && python -m pytest -q
	cd apps/web && npx tsc --noEmit
