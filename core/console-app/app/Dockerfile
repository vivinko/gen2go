FROM python:3.11-slim

# pip のデフォルトタイムアウトを延長
ENV PIP_DEFAULT_TIMEOUT=300

# Install the OS packages
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        default-libmysqlclient-dev \
        gcc \
        libc-dev \
        pkg-config \
    && rm -fR /var/lib/apt/lists/*

# NOTE: このDockerfileはリポジトリのルートをビルドコンテキストとして使う。
#   docker build -f core/console-app/app/Dockerfile -t gen2go-console-app:local .
# platform/ 共通パッケージを先にインストール（レイヤーキャッシュを効かせるため
# requirements.txt より前に行う。ビルド後は不要なのでコピー元は削除する）
COPY platform/ /tmp/platform/
RUN pip install --no-cache-dir /tmp/platform && rm -rf /tmp/platform

# Copy requirements.txt
COPY core/console-app/app/requirements.txt .

# Install the specified packages
RUN pip install --no-cache-dir --retries 5 --default-timeout=300 -r requirements.txt

# Copy function code
COPY core/console-app/app/ .

# Collection static file
#
# collectstatic は静的ファイルを集めるだけの処理で、DB接続やメール送信を
# 実際には行わない。しかし redplum/settings.py はモジュールimport時に
# PRODUCTION_HOST/PG_*/FROM_EMAIL/SMTP_*/DJANGO_SECRET_KEY/DJANGO_SERIALIZE_KEY を
# デフォルトなしの必須値として読むため、値を与えないとビルドが失敗する。
# ここではビルド専用のダミー値をこのRUN命令にのみ与える（イメージのENVには
# 残らず、次の docker run 時にプラットフォーム側から渡される実際の値で
# 上書きされる。実行時のフェイルファスト挙動は変更しない）。
RUN PRODUCTION_HOST=build.invalid \
    PG_DATABASE=build \
    PG_USER=build \
    PG_PASSWORD=build \
    FROM_EMAIL=build@invalid.example \
    SMTP_SERVER=build.invalid \
    SMTP_USERNAME=build \
    SMTP_PASSWORD=build \
    DJANGO_SECRET_KEY=build-only-secret-key-not-used-at-runtime-0000 \
    DJANGO_SERIALIZE_KEY=YnVpbGQtb25seS1rZXktbm90LXVzZWQtYXQtcnVudGk= \
    python manage.py collectstatic --noinput

# Set the CMD to your handler (could also be done as a parameter override outside of the Dockerfile)
CMD [ "gunicorn", "--bind", "0.0.0.0:8080", "redplum.wsgi:application" ]
