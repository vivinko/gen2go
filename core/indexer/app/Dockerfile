####################################################################
# core/indexer: インデックス作成の常駐ワーカーイメージ。
#
# indexer_jobsテーブル（PostgreSQLキュー）をポーリングしてインデックスを作成する。
#
# NOTE: このDockerfileはリポジトリのルートをビルドコンテキストとして使う。
#   docker build -f core/indexer/app/Dockerfile -t gen2go-indexer:local .
####################################################################
FROM python:3.11-slim

ENV PIP_DEFAULT_TIMEOUT=300

RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc g++ libc-dev pkg-config \
    && rm -fR /var/lib/apt/lists/*

# platform/ 共通パッケージを先にインストール（レイヤーキャッシュを効かせるため
# requirements.txt より前に行う。ビルド後は不要なのでコピー元は削除する）
COPY platform/ /tmp/platform/
RUN pip install --no-cache-dir /tmp/platform && rm -rf /tmp/platform

COPY core/indexer/app/requirements.txt .
RUN pip install --no-cache-dir --retries 5 --default-timeout=300 -r requirements.txt
RUN python -m spacy validate

COPY core/indexer/app/ .

CMD ["python", "worker.py"]
