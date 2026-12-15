import React from 'react'
import { render, act, waitFor } from '@testing-library/react'
import { screen } from '@testing-library/dom'
import userEvent from '@testing-library/user-event'
import Gen2GoChat from '../app'

// mockライブラリ
jest.mock('uuid', () => ({
  v4: () => 'mock-uuid-1234'
}))

jest.mock('date-fns', () => ({
  parseISO: jest.fn((dateString) => new Date(dateString)),
  format: jest.fn(() => '2023-01-01 00:00')
}))

jest.mock('../utils', () => ({
  convertMessage: jest.fn().mockResolvedValue([
    [{ message: 'モックレスポンス', direction: 'incoming', position: 'normal' }],
    null
  ])
}))

// fetchのモックレスポンス
const mockFetchResponse = (data: any) => {
  return Promise.resolve({
    ok: true,
    status: 200,
    statusText: 'OK',
    json: () => Promise.resolve(data),
    text: () => Promise.resolve(JSON.stringify(data)),
    body: {
      getReader: () => ({
        read: () => Promise.resolve({
          value: new TextEncoder().encode('{"ai_message": "テストレスポンス", "prompt_name": "test"}'),
          done: true
        })
      })
    }
  } as Response)
}

const renderGen2GoChat = async (identifiers: string[] = ['test-bot']) => {
  const utils = render(<Gen2GoChat identifiers={identifiers} />)
  await act(async () => {
    await Promise.resolve()
  })
  return utils
}

const defaultGen2goOptions = { ...window.gen2goOptions }

describe('Gen2GoChat', () => {
  beforeEach(() => {
    // localStorageのモックをクリア
    jest.clearAllMocks()
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: { ...defaultGen2goOptions },
      writable: true
    })
    ;(global.localStorage.getItem as jest.Mock).mockReturnValue('')
    ;(global.fetch as jest.Mock).mockImplementation(() => mockFetchResponse({ sessions: [] }))
  })

  it('コンポーネントが正常にレンダリングされること', async () => {
    await renderGen2GoChat()
    
    expect(screen.getByText('Gen2Go Chat')).toBeInTheDocument()
  })

  it('ウェルカムメッセージが表示されること', async () => {
    await renderGen2GoChat()
    
    expect(screen.getByText('こんにちは！何かお手伝いできることはありますか？')).toBeInTheDocument()
  })

  it('閉じるボタンが表示されること（ポップアップモード）', async () => {
    // ポップアップモードに設定
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'popup'
      },
      writable: true
    })
    
    await renderGen2GoChat()
    
    expect(screen.getByText('閉じる')).toBeInTheDocument()
  })

  it('新規ボタンが表示されること（フルスクリーンモード + サイドバー）', async () => {
    // フルスクリーンモード + サイドバーに設定
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'fullscreen',
        sidebar: true
      },
      writable: true
    })
    
    await renderGen2GoChat()
    
    expect(screen.getByText('新規')).toBeInTheDocument()
  })

  it('閉じるボタンクリック時にカスタムイベントが発火されること', async () => {
    // ポップアップモードに設定
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'popup'
      },
      writable: true
    })
    
    jest.useFakeTimers()
    const user = userEvent.setup({ advanceTimers: jest.advanceTimersByTime })
    const eventListener = jest.fn()
    document.addEventListener('gen2goClose', eventListener)
    
    try {
      await renderGen2GoChat()
      
      const closeButton = screen.getByText('閉じる')
      await user.click(closeButton)
      
      expect(eventListener).toHaveBeenCalledWith(
        expect.objectContaining({
          detail: { message: 'close' }
        })
      )
    } finally {
      document.removeEventListener('gen2goClose', eventListener)
      jest.useRealTimers()
    }
  })

  it('新規ボタンクリック時にセッションがリセットされること', async () => {
    // フルスクリーンモード + サイドバーに設定
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'fullscreen',
        sidebar: true
      },
      writable: true
    })
    
    const user = userEvent.setup()
    await renderGen2GoChat()
    
    const newButton = screen.getByText('新規')
    await user.click(newButton)
    
    expect(global.localStorage.setItem).toHaveBeenCalledWith('gen2goSessionId', '')
  })

  it('サイドバーが表示されること（フルスクリーンモード + サイドバー）', async () => {
    // フルスクリーンモード + サイドバーに設定
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'fullscreen',
        sidebar: true
      },
      writable: true
    })
    
    await renderGen2GoChat()
    
    expect(screen.getByPlaceholderText('検索...')).toBeInTheDocument()
  })

  it('モード選択に画像生成が表示されること', async () => {
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'fullscreen',
        sidebar: true,
        reasoningEfforts: ['low', 'medium'],
        imageGeneration: true
      },
      writable: true
    })

    await renderGen2GoChat()

    const modeSelect = screen.getByLabelText('モード') as HTMLSelectElement
    expect(modeSelect).toBeInTheDocument()
    expect(modeSelect.value).toBe('chat')
    expect(screen.getByRole('option', { name: '画像生成' })).toBeInTheDocument()
  })

  it('複数identifierの場合はモード選択が表示されないこと', async () => {
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'fullscreen',
        sidebar: true,
        reasoningEfforts: ['low', 'medium'],
        imageGeneration: true
      },
      writable: true
    })

    await renderGen2GoChat(['bot-1', 'bot-2'])

    expect(screen.queryByLabelText('モード')).not.toBeInTheDocument()
  })

  it('画像生成モードで/generate_imageが呼ばれること', async () => {
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        layoutMode: 'fullscreen',
        sidebar: true,
        imageGeneration: true
      },
      writable: true
    })

    const fetchMock = global.fetch as jest.Mock
    fetchMock.mockImplementation((url: string, options?: RequestInit) => {
      if (url.includes('/generate_image') && options && options.method === 'POST') {
        return Promise.resolve({
          ok: true,
          status: 200,
          statusText: 'OK',
          json: () => Promise.resolve({
            ai_message: '![image](https://example.com/image.png)',
            image_url: 'https://example.com/image.png'
          }),
          text: () => Promise.resolve('')
        } as Response)
      }
      return mockFetchResponse({ sessions: [] })
    })

    const user = userEvent.setup()
    await renderGen2GoChat()

    const modeSelect = screen.getByLabelText('モード') as HTMLSelectElement
    await user.selectOptions(modeSelect, 'image')

    const answerInput = document.querySelector('.cs-message-input__content-editor') as HTMLElement | null
    expect(answerInput).not.toBeNull()
    await user.click(answerInput as Element)
    await user.type(answerInput as Element, '画像生成リクエスト')
    await user.keyboard('{Enter}')

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining('/generate_image'), expect.objectContaining({ method: 'POST' }))
    })

    const generateCall = fetchMock.mock.calls.find(([requestUrl]) => typeof requestUrl === 'string' && requestUrl.includes('/generate_image'))
    expect(generateCall).toBeDefined()
    const options = generateCall?.[1] as RequestInit | undefined
    expect(options?.body).toBeDefined()
    const payload = JSON.parse(options?.body as string)
    expect(payload.aspect_ratio).toBe('1:1')
  })

  it('options.endpointがAPIの接続先として使われること', async () => {
    Object.defineProperty(global.window, 'gen2goOptions', {
      value: {
        ...global.window.gen2goOptions,
        endpoint: 'http://localhost:18080/',
        layoutMode: 'fullscreen',
        sidebar: true,
      },
      writable: true
    })
    const fetchMock = global.fetch as jest.Mock
    fetchMock.mockClear()
    fetchMock.mockImplementation(() => mockFetchResponse({ sessions: [] }))

    await renderGen2GoChat(['bot-1'])

    // サイドバーの会話一覧の取得（/sessions）が、末尾のスラッシュを除いたendpointに向くこと
    const urls = fetchMock.mock.calls.map(call => String(call[0]))
    expect(urls).toContain('http://localhost:18080/bot-1/sessions')
  })
})
