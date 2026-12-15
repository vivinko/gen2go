####################################################################
# gen2go-chat: Docker Compose用の静的配信イメージ。
#
# コンソール組み込みのチャットUI（chat_index.html/ai_app_run.html など）は、
# console-appのCHAT_WIDGET_BASE_URL（ブラウザから見たこのコンテナのURL）から読み込む。
# アセットのURLは読み込み元から自動で決まり（webpackのpublicPath: 'auto'）、APIの接続先は
# 呼び出し側がgen2goChat()のoptions.endpointで渡すため、イメージは配信先のホスト名に依存しない。
#
# NOTE: このDockerfileは core/widgets/chat-widget/ をビルドコンテキストとして使う
# （他サービスと異なりgen2go-chatはplatform/パッケージに依存しないため、
# リポジトリルートをコンテキストにする必要がない）。
#   docker build -f core/widgets/chat-widget/Dockerfile -t gen2go-chat:local core/widgets/chat-widget/
####################################################################
FROM node:24-slim AS build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
# 任意: アセットのURLやAPIの接続先の既定値を固定したい場合だけ指定する（通常は不要）。
ARG CHAT_PUBLIC_PATH=
ENV CHAT_PUBLIC_PATH=${CHAT_PUBLIC_PATH}
ARG ENDPOINT=
ENV ENDPOINT=${ENDPOINT}
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
