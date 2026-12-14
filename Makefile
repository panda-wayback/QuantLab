.PHONY: help backend app dev test test-backend test-frontend analyze format deps

help:
	@echo "make backend        启动后端 (http://127.0.0.1:8000)"
	@echo "make app            启动前端 (macOS)"
	@echo "make dev            同时启动后端和前端,退出前端时一并停止后端"
	@echo "make test           运行后端和前端全部测试"
	@echo "make test-backend   只运行后端测试"
	@echo "make test-frontend  只运行前端测试"
	@echo "make analyze        前端静态检查"
	@echo "make format         格式化前端代码"
	@echo "make deps           安装依赖"

backend:
	cd backend && uv run python -m quantlab

app:
	cd frontend && flutter run -d macos

dev:
	@trap 'kill 0' EXIT; \
	(cd backend && uv run python -m quantlab) & \
	sleep 3; \
	cd frontend && flutter run -d macos

test: test-backend test-frontend

test-backend:
	cd backend && uv run pytest tests

test-frontend:
	cd frontend && flutter test

analyze:
	cd frontend && flutter analyze

format:
	cd frontend && dart format lib test

deps:
	cd backend && uv sync
	cd frontend && flutter pub get
