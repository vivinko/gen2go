####################################################################
# core/batch-dispatcher: cronディスパッチャーの常駐イメージ。
#
# batch_jobsテーブルを見て、期限が来たジョブをローカルのハンドラで実行する。
# core/indexer/app/Dockerfileと同じ構成。
#
# NOTE: このDockerfileはリポジトリのルートをビルドコンテキストとして使う。
#   docker build -f core/batch-dispatcher/app/Dockerfile -t gen2go-batch:local .
####################################################################
FROM python:3.11-slim

ENV PIP_DEFAULT_TIMEOUT=300

COPY platform/ /tmp/platform/
RUN pip install --no-cache-dir /tmp/platform && rm -rf /tmp/platform

COPY core/batch-dispatcher/app/requirements.txt .
RUN pip install --no-cache-dir --retries 5 --default-timeout=300 -r requirements.txt

COPY core/batch-dispatcher/app/ .

CMD ["python", "dispatcher_daemon.py"]
