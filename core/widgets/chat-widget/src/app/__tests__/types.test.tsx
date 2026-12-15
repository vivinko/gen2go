import { 
  Gen2GoChatProps, 
  ConversationType, 
  ConversationMessage, 
  MessageContext, 
  MultiChoice 
} from '../types'

describe('types', () => {
  describe('Gen2GoChatProps', () => {
    it('正しい型を持つべき', () => {
      const props: Gen2GoChatProps = {
        identifiers: ['bot1']
      }
      
      expect(props.identifiers).toEqual(['bot1'])
      expect(Array.isArray(props.identifiers)).toBe(true)
    })
  })

  describe('MessageContext', () => {
    it('必須フィールドを持つべき', () => {
      const context: MessageContext = {
        page_content: 'テスト内容',
        score: '0.95'
      }
      
      expect(context.page_content).toBe('テスト内容')
      expect(context.score).toBe('0.95')
    })

    it('オプションフィールドを持つことができる', () => {
      const context: MessageContext = {
        page_content: 'テスト内容',
        score: '0.95',
        knowledge_store_identifier: 'store1',
        knowledge_document_identifier: 'doc1',
        title: 'テストタイトル',
        url: 'https://example.com',
        file_name: 'test.pdf',
        page_label: 'ページ1',
        page_number: 1
      }
      
      expect(context.knowledge_store_identifier).toBe('store1')
      expect(context.knowledge_document_identifier).toBe('doc1')
      expect(context.title).toBe('テストタイトル')
      expect(context.url).toBe('https://example.com')
      expect(context.file_name).toBe('test.pdf')
      expect(context.page_label).toBe('ページ1')
      expect(context.page_number).toBe(1)
    })
  })

  describe('ConversationMessage', () => {
    it('正しい構造を持つべき', () => {
      const message: ConversationMessage = {
        role: 'user',
        message: ['テストメッセージ'],
        context: null
      }
      
      expect(message.role).toBe('user')
      expect(message.message).toEqual(['テストメッセージ'])
      expect(message.context).toBeNull()
    })

    it('コンテキストを持つことができる', () => {
      const context: MessageContext[] = [
        {
          page_content: 'コンテキスト内容',
          score: '0.9'
        }
      ]
      
      const message: ConversationMessage = {
        role: 'assistant',
        message: ['レスポンスメッセージ'],
        context: context
      }
      
      expect(message.context).toEqual(context)
      expect(message.context![0].page_content).toBe('コンテキスト内容')
    })
  })

  describe('ConversationType', () => {
    it('正しい構造を持つべき', () => {
      const conversation: ConversationType = {
        session_id: 'session123',
        messages: [
          {
            role: 'user',
            message: ['ユーザーメッセージ'],
            context: null
          },
          {
            role: 'assistant',
            message: ['アシスタントメッセージ'],
            context: null
          }
        ],
        generated_at: '2023-01-01T00:00:00Z'
      }
      
      expect(conversation.session_id).toBe('session123')
      expect(conversation.messages).toHaveLength(2)
      expect(conversation.messages[0].role).toBe('user')
      expect(conversation.messages[1].role).toBe('assistant')
      expect(conversation.generated_at).toBe('2023-01-01T00:00:00Z')
    })
  })

  describe('MultiChoice', () => {
    it('正しい構造を持つべき', () => {
      const multiChoice: MultiChoice = {
        '0': ['選択肢1', '選択肢2'],
        '1': ['選択肢3']
      }
      
      expect(multiChoice['0']).toEqual(['選択肢1', '選択肢2'])
      expect(multiChoice['1']).toEqual(['選択肢3'])
    })

    it('空のオブジェクトを許可すべき', () => {
      const multiChoice: MultiChoice = {}
      
      expect(Object.keys(multiChoice)).toHaveLength(0)
    })

    it('動的なキーを許可すべき', () => {
      const multiChoice: MultiChoice = {}
      const messageIndex = 'message_5'
      
      multiChoice[messageIndex] = ['新しい選択肢']
      
      expect(multiChoice[messageIndex]).toEqual(['新しい選択肢'])
    })
  })
})
