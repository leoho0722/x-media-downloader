# SAM（BuildMethod: makefile）建置 Lambda 套件時呼叫的目標。
# ARTIFACTS_DIR 由 SAM 提供；依 uv.lock 安裝 arm64 的相依套件與本專案。

LAMBDA_PLATFORM := aarch64-manylinux2014
LAMBDA_PYTHON := 3.14

FUNCTIONS := ApiFunction WorkerFunction CustomMessageFunction \
	InvitationSenderFunction

.PHONY: $(addprefix build-,$(FUNCTIONS))

$(addprefix build-,$(FUNCTIONS)):
	uv export --quiet --frozen --no-dev --extra aws --no-editable \
		--no-header --output-file "$(ARTIFACTS_DIR)/requirements.txt"
	# 本專案的 wheel 一律重新建置：uv 預設只在 pyproject.toml 變更時才重建，
	# 否則會沿用快取中舊版的程式碼。
	uv pip install --no-installer-metadata --no-compile-bytecode \
		--refresh-package x-media-downloader \
		--python-platform $(LAMBDA_PLATFORM) \
		--python $(LAMBDA_PYTHON) \
		--target "$(ARTIFACTS_DIR)" \
		--requirement "$(ARTIFACTS_DIR)/requirements.txt"
	rm "$(ARTIFACTS_DIR)/requirements.txt"
