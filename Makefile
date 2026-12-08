.PHONY: up down logs test lint fmt eval seed loadtest frontend-install frontend-build

up:
	docker compose up --build -d

down:
	docker compose down

clean:
	docker compose down -v

logs:
	docker compose logs -f backend worker

test:
	cd backend && python -m pytest -q

lint:
	cd backend && python -m ruff check app tests scripts

fmt:
	cd backend && python -m ruff check app tests scripts --fix

seed:
	cd backend && python -m scripts.seed

eval:
	cd backend && python -m scripts.eval --base-url http://localhost:8000 --model mock-small

loadtest:
	cd backend && locust -f ../loadtest/locustfile.py --host http://localhost:8000

frontend-install:
	cd frontend && npm install

frontend-build:
	cd frontend && npm run build
