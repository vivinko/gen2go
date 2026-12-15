import { convertMarkdownToHtml, convertMessage } from '../utils'
import { MessageContext } from '../types'

describe('utils', () => {
  describe('convertMarkdownToHtml', () => {
    it('基本的なMarkdownをHTMLに変換できること', async () => {
      const markdown = '# タイトル\n\nこれは**太字**のテキストです。'
      const result = await convertMarkdownToHtml(markdown, null)
      
      expect(result).toContain('<h1>タイトル</h1>')
      expect(result).toContain('<strong>太字</strong>')
    })

    it('コードブロックが正しくハイライトされること', async () => {
      const markdown = '```javascript\nconst x = 42;\nconsole.log(x);\n```'
      const result = await convertMarkdownToHtml(markdown, null)
      
      expect(result).toContain('<pre class="hljs">')
      expect(result).toContain('<code>')
      expect(result).toContain('hljs-keyword')
      expect(result).toContain('hljs-number')
    })

    it('リンクが正しく変換されること', async () => {
      const markdown = '[テストリンク](https://example.com)'
      const result = await convertMarkdownToHtml(markdown, null)
      
      expect(result).toContain('<a href="https://example.com">')
      expect(result).toContain('テストリンク')
    })

    it('HTMLタグがサニタイズされること', async () => {
      const markdown = '<script>alert("XSS")</script>普通のテキスト'
      const result = await convertMarkdownToHtml(markdown, null)
      
      expect(result).not.toContain('<script>')
      expect(result).toContain('普通のテキスト')
    })

    it('コンテキスト情報が参照として追加されること', async () => {
      const context: MessageContext[] = [
        {
          page_content: 'テスト文書の内容',
          score: '0.95',
          knowledge_store_identifier: 'store1',
          knowledge_document_identifier: 'doc1',
          title: 'テスト文書',
          file_name: 'test.pdf',
          page_number: 1
        }
      ]
      
      const markdown = 'これはテストメッセージです。'
      const result = await convertMarkdownToHtml(markdown, context)
      
      expect(result).toContain('ol class="context_docs"')
      expect(result).toContain('テスト文書')
      expect(result).toContain('href="http://console.test/knowledge_store/download/store1/doc1/test.pdf#page=1"')
    })

    it('consoleRootが未指定なら参照ドキュメントのリンクは相対パスになること', async () => {
      const original = window.gen2goOptions
      Object.defineProperty(window, 'gen2goOptions', { value: { ...original, consoleRoot: undefined }, writable: true })
      try {
        const context: MessageContext[] = [
          {
            page_content: 'テスト文書の内容',
            score: '0.95',
            knowledge_store_identifier: 'store1',
            knowledge_document_identifier: 'doc1',
            title: 'テスト文書',
            file_name: 'test.pdf',
            page_number: 1
          }
        ]
        const result = await convertMarkdownToHtml('本文', context)
        expect(result).toContain('href="/knowledge_store/download/store1/doc1/test.pdf#page=1"')
      } finally {
        Object.defineProperty(window, 'gen2goOptions', { value: original, writable: true })
      }
    })

    it('URLコンテキストが正しく処理されること', async () => {
      const context: MessageContext[] = [
        {
          page_content: 'ウェブページの内容',
          score: '0.9',
          url: 'https://example.com/page',
          title: 'サンプルページ'
        }
      ]
      
      const markdown = 'ウェブから情報を取得しました。'
      const result = await convertMarkdownToHtml(markdown, context)
      
      expect(result).toContain('ol class="context_docs"')
      expect(result).toContain('href="https://example.com/page"')
      expect(result).toContain('example.com')
    })
  })

  describe('convertMessage', () => {
    it('ユーザーメッセージを正しく変換できること', async () => {
      const message = 'こんにちは'
      const [messageModels, customPayload] = await convertMessage(message, 'user', undefined, null)
      
      expect(messageModels).toHaveLength(1)
      expect(messageModels[0].message).toBe('こんにちは')
      expect(messageModels[0].direction).toBe('outgoing')
      expect(customPayload).toBeNull()
    })

    it('AIメッセージを正しく変換できること', async () => {
      const message = 'こんにちは！**Gen2Go**へようこそ。'
      const [messageModels, customPayload] = await convertMessage(message, 'ai', 'Assistant', null)
      
      expect(messageModels).toHaveLength(1)
      expect(messageModels[0].message).toContain('<strong>Gen2Go</strong>')
      expect(messageModels[0].direction).toBe('incoming')
      expect(messageModels[0].sender).toBe('Assistant')
      expect(customPayload).toBeNull()
    })

    it('JSON形式のメッセージを正しく処理できること', async () => {
      const message = '{"answer": "これはJSONレスポンスです", "type": "choice", "options": ["選択肢1", "選択肢2"]}'
      const [messageModels, customPayload] = await convertMessage(message, 'ai', undefined, null)
      
      expect(messageModels).toHaveLength(1)
      expect(messageModels[0].message).toContain('これはJSONレスポンスです')
      expect(customPayload).toEqual({
        answer: 'これはJSONレスポンスです',
        type: 'choice',
        options: ['選択肢1', '選択肢2']
      })
    })

    it('配列形式のメッセージを正しく処理できること', async () => {
      const message = ['メッセージ1', 'メッセージ2', 'メッセージ3']
      const [messageModels, customPayload] = await convertMessage(message, 'ai', undefined, null)
      
      expect(messageModels).toHaveLength(1)
      expect(messageModels[0].message).toContain('メッセージ1')
      expect(messageModels[0].message).toContain('メッセージ2')
      expect(messageModels[0].message).toContain('メッセージ3')
      expect(customPayload).toBeNull()
    })

    it('コンテキスト付きメッセージを正しく処理できること', async () => {
      const context: MessageContext[] = [
        {
          page_content: '参考文書の内容',
          score: '0.8',
          knowledge_store_identifier: 'store1',
          knowledge_document_identifier: 'doc1',
          title: '参考文書'
        }
      ]
      
      const message = 'コンテキストを参照してお答えします。'
      const [messageModels, customPayload] = await convertMessage(message, 'ai', undefined, context)
      
      expect(messageModels).toHaveLength(1)
      expect(messageModels[0].message).toContain('コンテキストを参照してお答えします。')
      expect(messageModels[0].message).toContain('ol class="context_docs"')
      expect(messageModels[0].message).toContain('参考文書')
      expect(customPayload).toBeNull()
    })

    it('複数行のJSONメッセージを正しく処理できること', async () => {
      const message = `{"answer": "1行目のメッセージ"}
{"answer": "2行目のメッセージ"}
{"answer": "3行目のメッセージ"}`
      
      const [messageModels, customPayload] = await convertMessage(message, 'ai', undefined, null)
      
      expect(messageModels).toHaveLength(1)
      expect(messageModels[0].message).toContain('1行目のメッセージ')
      expect(messageModels[0].message).toContain('2行目のメッセージ')
      expect(messageModels[0].message).toContain('3行目のメッセージ')
    })

    it('無効なJSONが含まれるメッセージを正しく処理できること', async () => {
      const message = `無効なJSON行
{"answer": "有効なJSON"}
別の無効な行`
      
      const [messageModels, customPayload] = await convertMessage(message, 'ai', undefined, null)
      
      expect(messageModels).toHaveLength(1)
      expect(messageModels[0].message).toContain('有効なJSON')
      expect(messageModels[0].message).toContain('無効なJSON行')
      expect(messageModels[0].message).toContain('別の無効な行')
    })
  })
})
