####################################################################
# gen2go-js（フォーム入力欄へ生成結果を流し込む埋め込みスクリプト）のビルドステージ。
# ビルドしたgen2go.jsは、このAPIの/static/js/gen2go.jsとして配信する。接続先のAPIはスクリプトの
# 配信元から自動で決まるため、ビルド時にENDPOINTを渡す必要はない。
####################################################################
FROM node:24-slim AS gen2go-js
WORKDIR /build
COPY core/widgets/gen2go-js/package.json core/widgets/gen2go-js/yarn.lock ./
RUN yarn install --frozen-lockfile
COPY core/widgets/gen2go-js/ ./
RUN yarn build

FROM python:3.11-slim

# pip のデフォルトタイムアウトを延長
ENV PIP_DEFAULT_TIMEOUT=300

# Install the OS packages
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gcc \
        g++ \
        libc-dev \
        pkg-config \
        git \
    && rm -fR /var/lib/apt/lists/*

# NOTE: このDockerfileはリポジトリのルートをビルドコンテキストとして使う。
#   docker build -f core/api/app/Dockerfile -t gen2go-api:local .
# platform/ 共通パッケージを先にインストール（レイヤーキャッシュを効かせるため
# requirements.txt より前に行う。ビルド後は不要なのでコピー元は削除する）
COPY platform/ /tmp/platform/
RUN pip install --no-cache-dir /tmp/platform && rm -rf /tmp/platform

# Copy requirements.txt
COPY core/api/app/requirements.txt .

# Install the specified packages
RUN pip install --no-cache-dir --retries 5 --default-timeout=300 -r requirements.txt

# Download ja_core_news_sm
# RUN python -m spacy download ja_core_news_sm
RUN python -m spacy validate

# Copy function code
COPY core/api/app/ .
COPY --from=gen2go-js /build/dist/js/gen2go.js ./static/js/gen2go.js

# Set the CMD to your handler (could also be done as a parameter override outside of the Dockerfile)
# CMD [ "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080" ]
CMD [ "gunicorn", "main:app", "-k", "uvicorn.workers.UvicornWorker", "--bind", "0.0.0.0:8080", "--workers", "2", "--timeout", "900" ]