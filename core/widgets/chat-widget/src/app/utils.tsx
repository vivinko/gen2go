import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js'
import DOMPurify  from 'dompurify'
import { MessageModel } from '@chatscope/chat-ui-kit-react'
import { MessageContext } from './types'

const convertMarkdownToHtml = async (markdownText: string, context: MessageContext[] | null) => {
    const md: MarkdownIt = new MarkdownIt({
        breaks: true,
        html: true,
        linkify: true,
        highlight: (str, lang) => {
            if (lang && hljs.getLanguage(lang)) {
                try {
                    return '<pre class="hljs"><code>' +
                            hljs.highlight(str, {language: lang, ignoreIllegals: true}).value +
                            '</code></pre>'
                } catch (_) {}
            }
            return '<pre class="hljs"><code>' + md.utils.escapeHtml(str) + '</code></pre>'
        }
    })
    let rawHtml = md.render(markdownText)
    if (context) {
        let references = '<p class="context_title">参照情報</p>'
        const exists_keys: {[key: string]: any[]} = {}
        let knowledge_index = 1
        for (const doc of context) {
            if (doc.url) {
                if (doc.url in exists_keys) continue
                exists_keys[doc.url] = [doc]
            } else if (doc.knowledge_store_identifier && doc.knowledge_document_identifier) {
                if (doc.knowledge_document_identifier in exists_keys) {
                    exists_keys[doc.knowledge_document_identifier].push(doc)
                } else {
                    exists_keys[doc.knowledge_document_identifier] = [doc]
                }
            } else if (doc.title) {
                exists_keys[doc.title] = [doc]
            }
        }
        if (Object.keys(exists_keys).length > 0) {
            rawHtml += '<ol class="context_docs">'
            for (const key in exists_keys) {
                let count = 0
                rawHtml += '<li>'
                for (const doc of exists_keys[key]) {
                    if (doc.url) {
                        console.debug('URL', doc)
                        const url = new URL(doc.url)
                        const content = doc.page_content
                        rawHtml += `<a href="${url}" title="${content}" target="_blank">${url.hostname}</a>`
                    } else if (doc.source && doc.source != '' && doc.source.substring(0, 4) === 'http') {
                        console.debug('Source URL', doc)
                        const url = new URL(doc.source)
                        const content = doc.page_content
                        rawHtml += `<a href="${url}" title="${content}" target="_blank">${doc.title.substring(0, 50)}</a>`

                    } else if (doc.title && doc.score === '') {
                        console.debug('Tool', doc)
                        const content = doc.page_content.replace('"""', '')
                        console.debug(content)
                        rawHtml += `<a href="#" title="${content}">${doc.title.substring(0, 50)}</a>`
                        console.log(rawHtml)
                    } else {
                        console.debug('Knowledge', doc)
                        // 参照ドキュメントのリンク先はコンソール（gen2goChat()のoptions.consoleRoot）。未指定なら相対パス
                        // （コンソールの画面内で使う場合はそのまま開ける）。
                        const consoleRoot = ((typeof window !== 'undefined' && window.gen2goOptions && window.gen2goOptions.consoleRoot) || '').replace(/\/+$/, '')
                        let url = `${consoleRoot}/knowledge_store/${doc.knowledge_store_identifier}/${doc.knowledge_document_identifier}/view`
                        if (doc.file_name && doc.extension !== '.csv') url = `${consoleRoot}/knowledge_store/download/${doc.knowledge_store_identifier}/${doc.knowledge_document_identifier}/${doc.file_name}`
                        if (doc.file_name && doc.page_number) url += `#page=${doc.page_number}`
                        if (doc.file_name && doc.extension === '.csv') url += `?q=${encodeURIComponent(doc.page_content)}`
                        let title = `ナレッジ${knowledge_index++}`
                        if (doc.title) title = doc.title
                        const content = doc.page_content
                        if (count < 1) {
                            rawHtml += `<a href="${url}" title="${content}" target="_blank">${title}</a>`
                        } else {
                            rawHtml += `&nbsp;<a href="${url}" title="${content}" target="_blank">[${count + 1}]</a>`
                        }
                        count++
                    }
                }
                rawHtml += '</li>'
            }
            rawHtml += '</ol>'
        }
    }
    const safeHTML = DOMPurify.sanitize(rawHtml, { ADD_ATTR: ['target'] })
    return safeHTML
}

const convertMessage = async (message: any, role: string, sender: string | undefined, context: MessageContext[] | null) => {
    let messages = []
    let jsonAnswerMode = false
    let customPayload = null
    if (message instanceof Array) {
        messages = message
    } else {
        const lines = message.split('\n')
        for (const line of lines) {
            try {
                const answerJsonData = JSON.parse(line)
                if (!(answerJsonData instanceof Object)) {
                    throw new Error('Invalid JSON')
                }
                messages.push(answerJsonData.answer)
                jsonAnswerMode = true
                customPayload = answerJsonData
            } catch (e) {
                const matches = Array.from(line.matchAll(/"answer":\s*"([^"]*)"?/g))
                if (matches.length > 0) {
                    for (const match of matches) {
                        messages.push((match as string[])[1])
                    }
                } else {
                    messages.push(line)
                }
            }
        }
    }
    console.debug('<<<', messages)
    if (jsonAnswerMode) {
        messages = messages.filter((msg) => msg.trim() !== '')
        message = messages.join('\n\n')
    } else {
        message = messages.join('\n')
    }
    const messageModels: MessageModel[] = []
    if (role === 'user') {
        messageModels.push({ message: message, direction: 'outgoing', position: 'normal', sender: sender } as MessageModel)
    } else {
        const html = await convertMarkdownToHtml(message, context)
        messageModels.push({ message: html, direction: 'incoming', position: 'normal', sender: sender } as MessageModel)
    }
    return [messageModels, customPayload]
}

export { convertMarkdownToHtml, convertMessage }
