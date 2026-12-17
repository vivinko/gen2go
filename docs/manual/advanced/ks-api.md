# ナレッジストアをAPIで操作する

ナレッジストアへの文書の追加・更新・削除を、APIで行えます。

以下の例の `https://api.<ドメイン>` は、お使いの環境の API の URL に置き換えてください。

## ナレッジストアのAPIキーの発行

ナレッジストアをAPIで操作するには、事前にAPIキーを発行します。
ナレッジストア画面の「APIキー再発行」ボタンをクリックすると発行され、APIキーがナレッジストア画面に表示されます。

![ナレッジストアのAPIキー](assets/ks_api_01.png)

## 文書一覧の取得

ナレッジストアの文書一覧を取得できます。

```bash
curl --request GET \
  --url https://api.<ドメイン>/knowledge_stores/{ナレッジストア識別子} \
  --header 'x-api-key: {ナレッジストアのAPIキー}'
```

レスポンスの例

```json
{
  "identifier": "{ナレッジストア識別子}",
  "name": "APIテスト",
  "status": "ENABLED",
  "created_at": "2025-12-27T06:46:18.427559+00:00",
  "modified_at": "2025-12-27T12:46:53.911179+00:00",
  "description": "",
  "documents": [
    {
      "identifier": "{文書識別子}",
      "status": "SUCCESS",
      "source_type": "IMAGE_DOC",
      "job_id": "{ジョブID}"
    }
  ]
}
```

## 文書の追加

テキスト、URL、サイトマップ、CSVファイル、PDF／オフィスファイル、PDF（画像認識）を追加できます。

| 文書タイプ | source_type の値 | MIMEタイプの例 | 備考 |
| --- | --- | --- | --- |
| テキスト | TEXT | 不要 | `text=` の後にテキストを指定します。 |
| URL | URL | 不要 | `url=` の後にURLを指定します。 |
| サイトマップ | SITEMAP | 不要 | `url=` の後にサイトマップのURLを指定します。 |
| CSV | CSV | text/csv | ファイルをアップロードします。 |
| PDF／オフィスファイル | FILE | application/pdf など | ファイルをアップロードします。 |
| PDF（画像認識） | IMAGE_DOC | application/pdf | ファイルをアップロードします。 |

テキストの場合

```bash
curl --request POST \
  --url https://api.<ドメイン>/knowledge_stores/{ナレッジストア識別子}/documents \
  --header 'x-api-key: {ナレッジストアのAPIキー}' \
  --form 'source_type=TEXT' \
  --form 'text=サンプルのテキストです。'
```

URLの場合

```bash
curl --request POST \
  --url https://api.<ドメイン>/knowledge_stores/{ナレッジストア識別子}/documents \
  --header 'x-api-key: {ナレッジストアのAPIキー}' \
  --form 'source_type=URL' \
  --form 'url=https://www.example.com/'
```

サイトマップの場合

```bash
curl --request POST \
  --url https://api.<ドメイン>/knowledge_stores/{ナレッジストア識別子}/documents \
  --header 'x-api-key: {ナレッジストアのAPIキー}' \
  --form 'source_type=SITEMAP' \
  --form 'url=https://www.example.com/sitemap.xml'
```

ファイルの場合（CSV / FILE / IMAGE_DOC）

```bash
curl --request POST \
  --url https://api.<ドメイン>/knowledge_stores/{ナレッジストア識別子}/documents \
  --header 'x-api-key: {ナレッジストアのAPIキー}' \
  --form 'source_type=CSV' \
  --form 'file=@{ファイルパス};type={MIMEタイプ}'
```

レスポンスの例

```json
{
  "document_identifier": "{文書識別子}",
  "job_id": "{ジョブID}",
  "status": "PENDING"
}
```

## 文書の更新

パスに文書識別子を加えることと、HTTPメソッドが PUT になること以外は、文書の追加と同じです。

```bash
curl --request PUT \
  --url https://api.<ドメイン>/knowledge_stores/{ナレッジストア識別子}/documents/{文書識別子} \
  --header 'x-api-key: {ナレッジストアのAPIキー}' \
  --form 'source_type=TEXT' \
  --form 'text=サンプルのテキストです。'
```

## 文書の削除

```bash
curl --request DELETE \
  --url https://api.<ドメイン>/knowledge_stores/{ナレッジストア識別子}/documents/{文書識別子} \
  --header 'x-api-key: {ナレッジストアのAPIキー}'
```

## APIの仕様

詳細は、画面右上の「ドキュメント・ステータス」＞「APIドキュメント」の KnowledgeStore の項目を参照してください。
