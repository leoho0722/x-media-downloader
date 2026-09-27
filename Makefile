# SAM（BuildMethod: makefile）建置 Lambda 套件時呼叫的目標。
# ARTIFACTS_DIR 由 SAM 提供；依 uv.lock 安裝 arm64 的相依套件與本專案。

LAMBDA_PLATFORM := aarch64-manylinux2014
LAMBDA_PYTHON := 3.14

.PHONY: build-ApiFunction build-WorkerFunction

build-ApiFunction build-WorkerFunction:
	uv export --quiet --frozen --no-dev --extra aws --no-editable \
		--no-header --output-file "$(ARTIFACTS_DIR)/requirements.txt"
	uv pip install --no-installer-metadata --no-compile-bytecode \
		--python-platform $(LAMBDA_PLATFORM) \
		--python $(LAMBDA_PYTHON) \
		--target "$(ARTIFACTS_DIR)" \
		--requirement "$(ARTIFACTS_DIR)/requirements.txt"
	rm "$(ARTIFACTS_DIR)/requirements.txt"
