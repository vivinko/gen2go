import '@testing-library/jest-dom'

// Jest型の定義
// (No need to declare jest globally in TypeScript)

// モックアップ関数
Object.defineProperty(global, 'localStorage', {
  value: {
    getItem: jest.fn(),
    setItem: jest.fn(),
    removeItem: jest.fn(),
    clear: jest.fn(),
  },
  writable: true
})

// window.gen2goOptionsのモック
Object.defineProperty(global.window, 'gen2goOptions', {
  value: {
    endpoint: 'http://api.test',
    consoleRoot: 'http://console.test',
    welcomeMessage: 'こんにちは！何かお手伝いできることはありますか？',
    initialMessage: undefined,
    layoutMode: 'fullscreen',
    sidebar: true,
    sidebarDays: 7,
    userKey: 'test-user-key',
    systemParams: {},
    aiApp: false,
    debug: false,
    title: 'Gen2Go Chat',
    enableAttachment: true,
    enablePdf: true,
    imageGeneration: false,
  },
  writable: true
})

// fetchのモック
Object.defineProperty(global, 'fetch', {
  value: jest.fn(),
  writable: true
})

// FileReaderのモック
Object.defineProperty(global, 'FileReader', {
  value: class MockFileReader {
    result: string | ArrayBuffer | null = null
    onload: ((this: FileReader, ev: ProgressEvent<FileReader>) => any) | null = null
    
    readAsText(file: File) {
      setTimeout(() => {
        this.result = 'test,data\n1,2\n3,4'
        if (this.onload) {
          const event = { target: this } as unknown as ProgressEvent<FileReader>
          this.onload.call(this as any, event)
        }
      }, 0)
    }
    
    readAsDataURL(file: File) {
      setTimeout(() => {
        this.result = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='
        if (this.onload) {
          const event = { target: this } as unknown as ProgressEvent<FileReader>
          this.onload.call(this as any, event)
        }
      }, 0)
    }
  },
  writable: true
})

const originalDocumentQuerySelector = Document.prototype.querySelector
const originalDocumentQuerySelectorAll = Document.prototype.querySelectorAll
const originalElementQuerySelector = Element.prototype.querySelector
const originalElementQuerySelectorAll = Element.prototype.querySelectorAll

const createEmptyNodeList = () => originalElementQuerySelectorAll.call(document.createElement('div'), 'div')

const withSelectorGuard = <T extends (...args: any[]) => any>(original: T, fallback: () => ReturnType<T>) => {
  return function (this: unknown, ...args: Parameters<T>): ReturnType<T> {
    try {
      return original.apply(this, args)
    } catch (error) {
      if (error instanceof DOMException || error instanceof SyntaxError) {
        return fallback()
      }
      throw error
    }
  }
}

Document.prototype.querySelector = withSelectorGuard(originalDocumentQuerySelector, () => null) as Document['querySelector']
Document.prototype.querySelectorAll = withSelectorGuard(originalDocumentQuerySelectorAll, () => createEmptyNodeList()) as Document['querySelectorAll']
Element.prototype.querySelector = withSelectorGuard(originalElementQuerySelector, () => null) as Element['querySelector']
Element.prototype.querySelectorAll = withSelectorGuard(originalElementQuerySelectorAll, () => createEmptyNodeList()) as Element['querySelectorAll']
