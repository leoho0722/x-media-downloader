# Python 3.14（Debian 13 trixie）開發環境。
FROM mcr.microsoft.com/devcontainers/python:3-3.14-trixie

# 安裝 uv，版本與 CI 相同。
COPY --from=ghcr.io/astral-sh/uv:0.12.19 /uv /uvx /bin/
