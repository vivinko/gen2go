# コントリビューションガイド

Gen2Goへの貢献に関心を持っていただき、ありがとうございます。不具合の報告、ドキュメントの改善、機能の提案、Pull Requestのいずれも歓迎します。

## はじめる前に

- **脆弱性**は、Issueではなく [SECURITY.md](SECURITY.md) の手順で報告してください。
- **不具合の報告**は、Issueに次の内容を書いてください。再現手順、期待した動作と実際の動作、使っているコミット、関係するログ（APIキーやパスワードは取り除いてください）。
- **大きな変更**（新しい機能、構成の変更、依存の追加）は、Pull Requestを作る前にIssueで相談してください。方針が合わずに作業が無駄になるのを防げます。

## 開発環境

全体を動かすには、Docker Composeを使います（[README.md](README.md) の「はじめかた」）。

```sh
cd deploy/docker-compose
./init-env.sh
docker compose up -d --build
```

各サービスを個別に開発する場合は、サービスごとにPythonの仮想環境を作り、共通ライブラリの `platform` をeditable installします（[platform/README.md](platform/README.md)）。

## テスト

変更した部分のテストを実行してから、Pull Requestを作ってください。

```sh
# 共通ライブラリ
cd platform
pip install -e '.[dev]'
pytest

# 文章生成API
cd core/api
pip install -e ../../platform -r app/requirements.txt -r requirements-dev.txt
pytest

# Webコンソール（Django）
cd core/console-app/app
python manage.py test

# チャットウィジェット
cd core/widgets/chat-widget
npm ci
npm test
```

不具合の修正には、その不具合を再現するテストを加えてください。

## Pull Requestの作り方

1. リポジトリをforkし、`main` から作業用のブランチを作る
2. 変更をコミットする（下の「コミットの署名（DCO）」を参照）
3. テストを実行する
4. `main` に向けてPull Requestを作る。何を、なぜ変えたかを説明に書き、関係するIssueがあればリンクする

1つのPull Requestには、1つの目的の変更だけを含めてください。

### コードの書き方

- Python: PEP 8に従い、インデントは4スペース。型ヒントを付けることを推奨します。
- 設定値はコードに書かず、環境変数から読みます。新しい環境変数を加えた場合は、[docs/configuration.md](docs/configuration.md) と `deploy/docker-compose/.env.example` も更新してください。
- APIキー、パスワード、個人情報をコミットしないでください。
- コメントには、コードが何をするか、なぜそうするかを書きます。

### 名称とロゴ

画面に表示する製品名やロゴは、直接書かずに設定（`BRAND_NAME` など）から読んでください。商標の扱いは [TRADEMARKS.md](TRADEMARKS.md) を参照してください。

## コミットの署名（DCO）

このプロジェクトは [Developer Certificate of Origin（DCO）](https://developercertificate.org/) を採用しています。コミットするときは、自分にその変更を提供する権利があることを確認し、コミットメッセージに `Signed-off-by` の行を付けてください。

```sh
git commit -s -m "fix: ..."
```

`-s` を付けると、`git config user.name` と `user.email` の値から次の行が加わります。

```
Signed-off-by: Your Name <you@example.com>
```

`Signed-off-by` のないコミットを含むPull Requestは、マージできません。

## ライセンス

提供していただいた変更は、このリポジトリと同じ [Apache License 2.0](LICENSE) で公開されます。
