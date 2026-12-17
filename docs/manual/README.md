# 操作マニュアル

Gen2Go（ジェン・ツー・ゴー）の画面での操作方法を説明します。
Gen2Go では、さまざまな生成AIモデルを使って、RAG（ナレッジストア）を使えるナレッジチャットを作れます。作ったチャットは、チャットボットとしてWebサイトで公開したり、APIで業務システムに組み込んだりできます。

サーバーの導入と設定は、次の文書を参照してください。

- [導入手順](../deployment.md)
- [設定（環境変数）](../configuration.md)

このマニュアルでは、各画面のURLを次のように書きます。`<ドメイン>` は、`.env` の `GEN2GO_DOMAIN` に設定した値です。
`GEN2GO_DOMAIN` を設定していない場合は、`http://console.localhost:8000` などのローカルのURLになります。

| 画面 | URL |
|---|---|
| 管理画面（コンソール） | `https://console.<ドメイン>` |
| 利用者向け画面 | `https://apps.<ドメイン>` |
| API | `https://api.<ドメイン>` |

## 基本的な使い方

Gen2Go を使うには、まずプロンプトを作ります。
Gen2Go のプロンプトは、生成AIへの指示に共通して使うメッセージで、いわゆるシステムメッセージにあたります。ナレッジストア（RAG）、サンプル文例、AIエージェントのツールも、プロンプトごとに設定します。

1. [プロンプトを作ってみよう](basic/create-prompt.md)
2. [プロンプトをテンプレートから作成する](basic/create-prompt-from-template.md)
3. [ナレッジストアでRAGを実現する](basic/knowledge-store.md)
4. [グループにユーザーを招待しよう](basic/group-user.md)

## 応用的な使い方

- [ナレッジチャットで関連質問を提案する（オートサジェスト）](advanced/auto-suggest.md)
- [ナレッジチャットで画像を生成する](advanced/image-generation.md)
- [ログの確認](advanced/logs.md)
- [チャットログ分析を使用する](advanced/chat-log-analytics.md)
- [AIアプリを作ってみよう](advanced/ai-app.md)
- [テキスト埋め込みでないPDFファイルをナレッジストアに登録する](advanced/image-pdf.md)
- [ナレッジストアをAPIで操作する](advanced/ks-api.md)
- [グループをエクスポート・インポートする（別の環境への移行）](advanced/export-import.md)

APIの仕様は、画面右上の「ドキュメント・ステータス」＞「APIドキュメント」（`https://api.<ドメイン>/redoc`）で確認できます。
