SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

COMPOSE := docker compose -p vin-day28 \
	-f docker-compose.yml \
	-f compose/core.yml \
	-f compose/data.yml \
	-f compose/tools.yml \
	-f compose/agent.yml \
	-f compose/observability.yml
COMPOSE_ALL := $(COMPOSE) --profile core --profile data --profile agents --profile observability

PYTHON := $(shell command -v python3 2>/dev/null || command -v python 2>/dev/null || echo python3)
PROFILE ?= all
READY_TIMEOUT ?= 300

.PHONY: help init-env cp0 pull models up stop status verify test secret-scan

help:
	@echo "Capstone Day 28 · Makefile targets:"
	@echo "  make init-env     Sinh .env idempotent tu .env.example (khong ghi de gia tri cu)"
	@echo "  make cp0          Chay init-env va kiem tra san sang CP0"
	@echo "  make pull         Pull Docker images (mac dinh PROFILE=all; co the PROFILE=core|data|agents|observability)"
	@echo "  make models       Tai model embedding 384d vao ./models (CP1)"
	@echo "  make up           Khoi dong he thong idempotent va cho san sang (READY_TIMEOUT=300 giay)"
	@echo "  make stop         Dung cac container (giu nguyen volumes)"
	@echo "  make status       Xem trang thai container"
	@echo "  make verify       Kiem tra tung chang (CP0 -> CP6)"
	@echo "  make test         Chay bo kiem thu chap nhan 10 cases (CP5/CP7)"
	@echo "  make secret-scan  Quet lo bi mat trong ma nguon"

init-env:
	$(PYTHON) scripts/init_env.py

cp0: init-env
	$(PYTHON) scripts/check_cp0.py

pull:
	$(PYTHON) scripts/pull_images.py --profile $(PROFILE)

models:
	$(PYTHON) embedding/download_model.py

up: init-env
	@test -f .llm.env || (echo "ERROR: Thieu .llm.env (copy .llm.env.example -> .llm.env va dien LLM_API_KEY, LLM_MODEL)" && exit 1)
	$(COMPOSE_ALL) up -d --build
	$(PYTHON) scripts/wait_for_services.py --timeout "$(READY_TIMEOUT)" -- $(COMPOSE_ALL)

stop:
	$(COMPOSE_ALL) down

status:
	$(COMPOSE_ALL) ps

verify:
	$(PYTHON) scripts/check_cp0.py
	@echo "[verify] TODO (CP1-CP6): Bo sung script kiem chung cho CP1..CP6."

test:
	@echo "[test] TODO (CP5/CP7 · Vai 3): Chay pytest bo 10 case chap nhan trong tests/ACCEPTANCE.md."
	@exit 1

secret-scan:
	@! grep -rnIE --exclude-dir=.git --exclude-dir=volumes --exclude-dir=.venv --exclude="*.env" \
		"sk-or-|sk-proj-|sk-ant-|BEGIN (RSA|PRIVATE)|password\s*=\s*['\"][^$$]" .
	@echo "[secret-scan] Khong phat hien khoa/mat khau bi lo."
