import React, { useState, useEffect, useRef } from 'react'
import {
    MainContainer,
    ChatContainer,
    MessageList,
    Message,
    MessageInput,
    MessageModel,
    MessagePayload,
    ConversationHeader,
    Button,
    Sidebar,
    Search,
    ConversationList,
    TypingIndicator,
    Conversation,
    AttachmentButton,
    InputToolbox,
    SendButton,
} from '@chatscope/chat-ui-kit-react'
import { library } from '@fortawesome/fontawesome-svg-core'
import { faSquare, faCheckSquare } from '@fortawesome/free-regular-svg-icons'
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome'
import { faPaperPlane } from '@fortawesome/free-solid-svg-icons'
import { v4 as uuidv4} from 'uuid'
import { parseISO, format } from 'date-fns'
import { Gen2GoChatProps, ConversationType, MultiChoice } from './types'
import { convertMessage } from './utils'
import '../styles.scss'

type ConversationMode = 'chat' | 'image'

library.add(faSquare)
library.add(faCheckSquare)
library.add(faPaperPlane)

const Gen2GoChat: React.FC<Gen2GoChatProps> = ({ identifiers }) => {
    const [messages, setMessages] = useState<MessageModel[]>([])
    const [isTyping, setTyping] = useState(false)
    const [thinking, setThinking] = useState<string>('')
    const [reasoningEffort, setReasoningEffort] = useState<string>(window.gen2goOptions.reasoningEffortDefault || 'low')
    const imageModeEnabled = window.gen2goOptions.imageGeneration === true && identifiers.length === 1
    const [conversationMode, setConversationMode] = useState<ConversationMode>('chat')
    const imageAspectRatioOptions = [
        { value: '1:1', label: '1:1' },
        { value: '16:9', label: '16:9' },
        { value: '9:16', label: '9:16' },
    ]
    const [imageAspectRatio, setImageAspectRatio] = useState<string>(imageAspectRatioOptions[0].value)
    const [conversations, setConversations] = useState<ConversationType[]>([])
    const [filteredConversations, setFilteredConversations] = useState<ConversationType[]>([])
    const [isLoading, setLoading] = useState(true)
    const [isNewSession, setNewSession] = useState(true)
    const [enableAttachment, setEnableAttachment] = useState(false)
    const [attachment, setAttachment] = useState<string[]>([])
    const [attachmentName, setAttachmentName] = useState<string[]>([])
    const [enablePdf, setEnablePdf] = useState(false)
    const [csvData, setCsvData] = useState<string[]>([])
    const [csvDataName, setCsvDataName] = useState<string[]>([])
    const [multiChoice, setMultiChoice] = useState<MultiChoice>({})
    const fileInputRef = useRef<HTMLInputElement>()
    const abortRef = useRef<AbortController | null>(null)

    // APIの接続先: gen2goChat()のoptions.endpoint → ビルド時の環境変数ENDPOINT の順に使う。
    const endpoint = (window.gen2goOptions.endpoint || process.env.ENDPOINT || '').replace(/\/+$/, '')
    if (!endpoint) {
        console.error('[Gen2Go Chat] API endpoint is not configured. Pass options.endpoint to gen2goChat().')
    }

    useEffect(() => {
        if (!imageModeEnabled && conversationMode === 'image') {
            setConversationMode('chat')
        }
    }, [imageModeEnabled, conversationMode])

    const fetchSessions = async () => {
        if (window.gen2goOptions.sidebar === false) {
            setLoading(false)
            setConversations([])
            setFilteredConversations([])
            return
        }

        const url = `${endpoint}/${identifiers[0]}/sessions`
        const params = {
            method: 'POST',
            body: JSON.stringify({
                'end_date': null,
                'days': window.gen2goOptions.sidebarDays,
                'user_key': window.gen2goOptions.userKey,
                'response_context': window.gen2goOptions.layoutMode === 'fullscreen',
            }),
            headers: {
                'Content-Type': 'application/json',
            }
        }
        try {
            const response = await fetch(url, params)
            setLoading(false)
            const jsonData = await response.json()
            setConversations(jsonData.sessions)
            setFilteredConversations(jsonData.sessions)
        } catch (e) {
            console.error(e)
        }    
    }

    const filter = (value: string) => {
        const filtered = []
        for (const conversation of conversations) {
            if (value === '') {
                filtered.push(conversation)
            } else {
                let exists = false
                const messageList = Array.isArray(conversation.messages) ? conversation.messages : []
                for (const message of messageList) {
                    const texts = Array.isArray(message.message) ? message.message : []
                    for (const text of texts) {
                        if (typeof text === 'string' && text.includes(value)) {
                            exists = true
                            break
                        }
                    }
                    if (exists) break
                }
                if (exists) {
                    filtered.push(conversation)
                    continue
                }
            }
        }
        setFilteredConversations(filtered)
    }

    const handleAttachClick = () => {
        let accept = ['text/csv', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'application/vnd.ms-excel']
        if (enableAttachment) {
            accept = accept.concat(['image/jpeg', 'image/png'])
        }
        if (enablePdf) {
            accept = accept.concat(['application/pdf'])
        }
        console.debug(accept, enableAttachment, enablePdf)
        if (!fileInputRef.current) {
            const fileInput = document.createElement('input')
            fileInput.type = 'file'
            fileInput.multiple = true
            fileInput.accept = accept.join(',')
            fileInput.style.display = 'none'
            fileInput.onchange = handleFileSelect
            document.body.appendChild(fileInput)
            fileInputRef.current = fileInput
        }
        fileInputRef.current.click()
    }
    
    const handleFileSelect = (event: any) => {
        const files = event.target.files
        console.debug(files)
        if (files && files.length > 0) {
            const processFile = (file: File): Promise<void> => {
                return new Promise((resolve) => {
                    const reader = new FileReader()
                    
                    reader.onload = () => {
                        if (file.type === 'text/csv') {
                            setCsvData(prev => [...prev, reader.result as string])
                            setCsvDataName(prev => [...prev, file.name])
                        } else {
                            setAttachment(prev => [...prev, reader.result as string])
                            setAttachmentName(prev => [...prev, file.name])
                        }
                        resolve()
                    }
                    
                    if (file.type === 'text/csv') {
                        reader.readAsText(file)
                    } else {
                        reader.readAsDataURL(file)
                    }
                })
            }
            
            // すべてのファイルを並行処理
            Promise.all(Array.from(files as FileList).map(processFile))
    
            event.target.value = ''
        }
    }

    const clearAttachment = () => {
        setAttachment([])
        setAttachmentName([])
    }

    const clearCsvData = () => {
        setCsvData([])
        setCsvDataName([])
    }

    useEffect(() => {
        console.debug('useEffect!')
        localStorage.setItem('gen2goSessionId', '')
        if (window.gen2goOptions.welcomeMessage) {
            setMessages([{ message: window.gen2goOptions.welcomeMessage, direction: 'incoming', position: 'normal' }])
        }
        if (window.gen2goOptions.initialMessage) {
            sendMessage(window.gen2goOptions.initialMessage!)
        }
        if (window.gen2goOptions.layoutMode === 'fullscreen' && window.gen2goOptions.sidebar) {
            fetchSessions()
        }
        if (window.gen2goOptions.layoutMode === 'fullscreen' && window.gen2goOptions.enableAttachment === true) {
            setEnableAttachment(true)
        }
        if (window.gen2goOptions.layoutMode === 'fullscreen' && window.gen2goOptions.enablePdf === true) {
            setEnablePdf(true)
        }
        // 初期値（任意）。必要なら window.gen2goOptions から初期化
        try {
            if ((window as any).gen2goOptions?.reasoningEffort && ['low','medium','high'].includes((window as any).gen2goOptions.reasoningEffort)) {
                setReasoningEffort((window as any).gen2goOptions.reasoningEffort)
            }
        } catch {}

        const handlePaste = (event: ClipboardEvent) => {
            event.preventDefault()
            if (event.clipboardData) {
                const text = event.clipboardData.getData('text/plain')
                document.execCommand('insertText', false, text)
            }
        }
        document.querySelector('.cs-message-input__content-editor')?.addEventListener('paste', handlePaste as any);
        return () => {
        document.querySelector('.cs-message-input__content-editor')?.removeEventListener('paste', handlePaste as any)
        }
    }, [window.gen2goOptions.welcomeMessage, window.gen2goOptions.initialMessage, window.gen2goOptions.enableAttachment, window.gen2goOptions.enablePdf])

    const ensureSessionId = () => {
        let currentSessionId = localStorage.getItem('gen2goSessionId')
        if (!currentSessionId) {
            currentSessionId = uuidv4()
            localStorage.setItem('gen2goSessionId', currentSessionId)
        }
        return currentSessionId
    }

    const sendMessage = async (text: string) => {
        const trimmed = text.trim()
        if (trimmed === '') {
            return
        }
        setMessages(prevMessages => [...prevMessages, { message: trimmed, direction: 'outgoing', position: 'normal' }])
        setThinking('')
        if (conversationMode === 'image') {
            if (!imageModeEnabled) {
                setMessages(prevMessages => [...prevMessages, { message: '画像生成モードは複数のidentifierでは利用できません。', direction: 'incoming', position: 'normal' }])
                return
            }
            const identifier = identifiers[0]
            if (!identifier) {
                setMessages(prevMessages => [...prevMessages, { message: 'identifierが設定されていません。', direction: 'incoming', position: 'normal' }])
                return
            }
            const payload: Record<string, unknown> = {
                prompt: text,
                session: true,
                session_id: ensureSessionId(),
                debug: window.gen2goOptions.debug ?? false,
                system_params: window.gen2goOptions.systemParams ?? {},
            }
            if (imageAspectRatio) {
                payload.aspect_ratio = imageAspectRatio
            }
            if (window.gen2goOptions.userKey) {
                payload.user_key = window.gen2goOptions.userKey
            }
            try {
                const url = `${endpoint}/${identifier}/generate_image`
                setTyping(true)
                setThinking('画像生成中...')
                const response = await fetch(url, {
                    method: 'POST',
                    body: JSON.stringify(payload),
                    headers: {
                        'Content-Type': 'application/json',
                    },
                })
                if (!response.ok) {
                    let detail = response.statusText || 'サーバーでエラーが発生しました。'
                    try {
                        const bodyText = await response.text()
                        if (bodyText) {
                            try {
                                const errorJson = JSON.parse(bodyText)
                                if (errorJson && typeof errorJson.detail === 'string') {
                                    detail = errorJson.detail
                                } else {
                                    detail = bodyText
                                }
                            } catch {
                                detail = bodyText
                            }
                        }
                    } catch {}
                    setMessages(prevMessages => [...prevMessages, { message: detail, direction: 'incoming', position: 'normal' }])
                    setTyping(false)
                    setThinking('')
                    return
                }
                const jsonData = await response.json()
                const sender = 'prompt_name' in jsonData ? jsonData.prompt_name as string : undefined
                const responseMessage = typeof jsonData.ai_message === 'string' ? jsonData.ai_message : ''
                if (!responseMessage) {
                    setMessages(prevMessages => [...prevMessages, { message: '画像生成結果が取得できませんでした。', direction: 'incoming', position: 'normal' }])
                } else {
                    const converted = await convertMessage(responseMessage, 'ai', sender, null)
                    const messageModels = converted[0]
                    if (messageModels.length > 0) {
                        for (const messageModel of messageModels) {
                            setMessages(prevMessages => [...prevMessages, messageModel])
                        }
                    }
                }
            } catch (error) {
                console.error('image generate error', error)
                setMessages(prevMessages => [...prevMessages, { message: '画像生成に失敗しました。', direction: 'incoming', position: 'normal' }])
            } finally {
                setTyping(false)
                setThinking('')
            }
            return
        }
        const image = []
        const pdf = []
        const data = []
        for (const attach of attachment) {
            if (attach.startsWith('data:image')) {
                image.push(attach)
            } else if (attach.startsWith('data:application/pdf')) {
                pdf.push(attach)
            } else if (attach.startsWith('data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') || attach.startsWith('data:application/vnd.ms-excel')) {
                data.push(attach)
            }
        }
        let messageHistories = null
        if (identifiers.length > 1) {
            setMessages(prevMessages => {
                messageHistories = prevMessages.map(message => ({
                    content: message.message,
                    role: message.direction === 'incoming' ? 'assistant' : 'user',
                }))
                return prevMessages
            })
        }
        const currentSessionId = ensureSessionId()
        let payload: any = {
            prompt: text,
            streaming: true,
            base64_image: image,
            base64_pdf: pdf,
            base64_data: data,
            csv_data: csvData.length > 0 ? csvData : null,
            session: true,
            session_id: currentSessionId,
            message_histories: messageHistories,
            user_key: window.gen2goOptions.userKey,
            response_context: window.gen2goOptions.layoutMode === 'fullscreen',
            system_params: window.gen2goOptions.systemParams ?? {},
            ai_app: window.gen2goOptions.aiApp ?? false,
            auto_suggest: window.gen2goOptions.autoSuggest ?? false,
            debug: window.gen2goOptions.debug ?? false,
        }
        // Reasoning options
        payload.reasoning_effort = reasoningEffort
        console.debug(payload)
        try {
            for (const identifier of identifiers) {
                const url = `${endpoint}/${identifier}/generate`
                const controller = new AbortController()
                abortRef.current = controller
                const headers: Record<string, string> = {
                    'Content-Type': 'application/json',
                }
                const params: RequestInit = {
                    method: 'POST',
                    body: JSON.stringify(payload),
                    headers,
                    signal: controller.signal,
                }
                for (const attach of attachment) {
                    if (attach.startsWith('data:image')) {
                        clearAttachment()
                        break
                    }
                }
                setTyping(true)
                const response = await fetch(url, params)
                if (!response.ok) {
                    let detail = response.statusText || 'サーバーでエラーが発生しました。'
                    try {
                        const bodyText = await response.text()
                        if (bodyText) {
                            try {
                                const errorJson = JSON.parse(bodyText)
                                if (errorJson && typeof errorJson.detail === 'string') {
                                    detail = errorJson.detail
                                } else {
                                    detail = bodyText
                                }
                            } catch {
                                detail = bodyText
                            }
                        }
                    } catch {}
                    setMessages(prevMessages => [...prevMessages, { message: detail, direction: 'incoming', position: 'normal' }])
                    setTyping(false)
                    setThinking('')
                    abortRef.current = null
                    return
                }
                const reader = response.body!.getReader()
                const decoder = new TextDecoder()
                let receivedText = ''
                let finalize = false
                let messageIndex: any = null
                while (true) {
                    const { value, done } = await reader.read()
                    receivedText += decoder.decode(value, {stream: true})
                    console.debug('<', receivedText)
                    let messageModels: MessageModel[] = []
                    let customPayload: any = null
                    const lines = receivedText.split('\n')
                    // 末尾の不完全行をバッファに残す
                    receivedText = lines.pop() || ''
                    for (const line of lines) {
                        if (line === '') continue
                        console.debug('<<', line)
                        try {
                            const jsonData = JSON.parse(line)
                            console.debug('<<.', jsonData)
                            // 推論イベント
                            if (jsonData.event === 'reasoning' && typeof jsonData.text === 'string') {
                                setThinking(jsonData.text)
                                continue
                            }
                            if (jsonData.final_response === true) {
                                finalize = true
                            }
                            let context = 'context' in jsonData ? jsonData.context : null
                            if (context === null) {
                                if ('tool_responses' in jsonData) {
                                    for (const toolResponse of jsonData.tool_responses) {
                                        if (toolResponse.name === 'KnowledgeStoreTool') {
                                            context = toolResponse.content
                                            break
                                        }
                                    }
                                }
                            }
                            const sender = 'prompt_name' in jsonData ? jsonData.prompt_name as string : undefined
                            const response = await convertMessage(jsonData.ai_message, 'ai', sender, context)
                            messageModels = response[0]
                            customPayload = response[1]
                            // extra_payload（suggest / ai_app など）のハンドリング
                            if ((!customPayload || !(customPayload instanceof Object) || !('type' in customPayload)) && jsonData.extra_payload && typeof jsonData.extra_payload === 'object') {
                                const { type, options } = jsonData.extra_payload as { type?: string, options?: any }
                                if (type && options) {
                                    customPayload = { type, options }
                                }
                            }
                            if (customPayload instanceof Object && typeof messageIndex === 'number') {
                                customPayload.messageIndex = messageIndex
                            }
                            if (messageModels.length > 0) {
                                console.debug('<<<<', messageModels)
                                for (const messageModel of messageModels) {
                                    setMessages(prevMessages => {
                                        if (messageIndex === null) {
                                            // 新しいテキストを現在の応答に追加
                                            messageIndex = prevMessages.length
                                            return [...prevMessages, messageModel]
                                        } else {
                                            // 既存の応答を更新
                                            return prevMessages.map((message, index) => {
                                                if (index === messageIndex) {
                                                    return messageModel
                                                }
                                                return message
                                            })
                                        }
                                    })
                                }
                            }
                        } catch (e) {
                            console.debug(e)
                            continue
                        }
                    }
                    if (finalize || done) {
                        console.debug('customPayload', customPayload)
                        if (customPayload && 'type' in customPayload) {
                            const payloadWithIndex = {
                                ...customPayload,
                                messageIndex: typeof customPayload.messageIndex === 'number'
                                    ? customPayload.messageIndex
                                    : (typeof messageIndex === 'number' ? messageIndex : undefined),
                            }
                            if (payloadWithIndex.type === 'choice') {
                                setMessages(prevMessages => [...prevMessages, { message: '', direction: 'incoming', position: 'normal', type: 'custom', payload: JSON.stringify(payloadWithIndex) } as MessageModel])
                            } else if (payloadWithIndex.type === 'multi_choice') {
                                if (typeof payloadWithIndex.messageIndex === 'number') {
                                    setMultiChoice(prevMultiChoice => {
                                        return {
                                            ...prevMultiChoice,
                                            [payloadWithIndex.messageIndex]: []
                                        }
                                    })
                                }
                                setMessages(prevMessages => [...prevMessages, { message: '', direction: 'incoming', position: 'normal', type: 'custom', payload: JSON.stringify(payloadWithIndex) } as MessageModel])
                            } else if (payloadWithIndex.type === 'suggest') {
                                setMessages(prevMessages => [...prevMessages, { message: '', direction: 'incoming', position: 'normal', type: 'custom', payload: JSON.stringify(payloadWithIndex) } as MessageModel])
                            }
                        }
                        setTyping(false)
                        setThinking('')
                        abortRef.current = null
                        break
                    }
                }
            }

            if (window.gen2goOptions.sidebar) {
                if (isNewSession) {
                    setNewSession(false)
                    fetchSessions()
                }
            }
        } catch (e) {
            console.error(e)
            setTyping(false)
            setThinking('')
        }
    }

    const close = () => {
        const closeEvent = new CustomEvent('gen2goClose', {
            detail: { message: 'close' },
            bubbles: true,
            cancelable: true,
        })
        document.dispatchEvent(closeEvent)
    }

    const newSession = () => {
        console.debug('newSession!')
        localStorage.setItem('gen2goSessionId', '')
        setNewSession(true)
        setAttachment([])
        setAttachmentName([])
        setCsvData([])
        setCsvDataName([])
        setThinking('')
        setTyping(false)
        if (window.gen2goOptions.welcomeMessage) {
            setMessages([{ message: window.gen2goOptions.welcomeMessage, direction: 'incoming', position: 'normal' }])
        }
        if (window.gen2goOptions.initialMessage) {
            setMessages([])
            sendMessage(window.gen2goOptions.initialMessage!)
        }
    }

    const displaySession = (displaySessionId: string) => {
        if (conversations instanceof Array) {
            conversations.map(async (conversation, index) => {
                if (conversation.session_id === displaySessionId) {
                    const messages: MessageModel[] = []
                    const messageList = Array.isArray(conversation.messages) ? conversation.messages : []
                    for (const message of messageList) {
                        console.debug(message)
                        const messageContent = Array.isArray(message.message) ? message.message : []
                        for (let i = 0; i < messageContent.length; i++) {
                            const last = i+1 === messageContent.length
                            const context = last && 'context' in message ? message.context : null
                            const sender = 'prompt_name' in message ? message.prompt_name as string : undefined
                            const text = typeof messageContent[i] === 'string' ? messageContent[i] : ''
                            if (text === '') continue
                            const response = await convertMessage(text, message.role, sender, context)
                            const messageModels = response[0]
                            if (messageModels.length > 0) {
                                for (const messageModel of messageModels) {
                                    messages.push(messageModel)
                                }
                            }
                        }
                    }
                    console.debug(messages)
                    setMessages(messages)
                    localStorage.setItem('gen2goSessionId', displaySessionId)
                    return
                }
            })
        }
    }

    const typingIndicatorContent = thinking ? thinking : 'いま考えています...'
    const showTypingIndicator = isTyping || Boolean(thinking)

    return (
        <MainContainer>
            { window.gen2goOptions.layoutMode === 'fullscreen' && window.gen2goOptions.sidebar ?
            <Sidebar position='left' loading={isLoading}>
                <Search placeholder='検索...' onChange={(value) => filter(value)} onClearClick={() => filter('')} />
                <ConversationList>
                    {Array.isArray(filteredConversations) && filteredConversations.map((conversation, index) => {
                        const rawName = conversation.messages?.[0]?.message?.[0]
                        const name = typeof rawName === 'string' ? rawName.replace(/<[^>]*>/g, '') : ''
                        return (
                            <Conversation
                                key={conversation.session_id}
                                name={name}
                                info={format(parseISO(conversation.generated_at), 'yyyy-MM-dd HH:mm')}
                                active={conversation.session_id === localStorage.getItem('gen2goSessionId')}
                                onClick={() => displaySession(conversation.session_id)}
                            />
                        )
                    })}
                </ConversationList>
            </Sidebar>
            : false }
            <ChatContainer>
                <ConversationHeader>
                    <ConversationHeader.Content userName={window.gen2goOptions.title || 'Chat'} />
                    { window.gen2goOptions.layoutMode === 'popup' ? 
                    <ConversationHeader.Actions>
                        <div style={{fontSize: '1em'}}>
                            <Button onClick={close}>閉じる</Button>
                        </div>
                    </ConversationHeader.Actions>
                    : false }
                    { window.gen2goOptions.layoutMode === 'fullscreen' ? 
                    <ConversationHeader.Actions>
                        { window.gen2goOptions.sidebar ?
                            <div className={`ai-model-badge ${window.gen2goOptions.aiModelClass}`} style={{ marginRight: '1em' }}>
                                {window.gen2goOptions.aiModelName || ''}
                            </div>
                        : null }
                        { ((window.gen2goOptions.reasoningEfforts && window.gen2goOptions.reasoningEfforts.length > 1) || imageModeEnabled) ?
                        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', fontSize: '0.9em' }}>
                            { window.gen2goOptions.sidebar && window.gen2goOptions.reasoningEfforts && window.gen2goOptions.reasoningEfforts.length > 1 && conversationMode !== 'image' ?
                                <label>
                                    <small>推論レベル</small>
                                    <select value={reasoningEffort} onChange={(e) => setReasoningEffort(e.target.value as any)} style={{ marginLeft: 4 }} className='ch-action-select'>
                                        {window.gen2goOptions.reasoningEfforts.map((effort) => (
                                            <option key={effort} value={effort}>{effort}</option>
                                        ))}
                                    </select>
                                </label>
                            : null }
                            { window.gen2goOptions.sidebar && imageModeEnabled ?
                                <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                                    <label>
                                        <small>モード</small>
                                        <select
                                            value={conversationMode}
                                            onChange={(e) => setConversationMode(e.target.value as ConversationMode)}
                                            style={{ marginLeft: 4 }}
                                            className='ch-action-select'
                                        >
                                            <option value='chat'>チャット</option>
                                            <option value='image' disabled={!imageModeEnabled}>画像生成</option>
                                        </select>
                                    </label>
                                </div>
                            : null }
                            { conversationMode === 'image' && imageModeEnabled ? (
                                <label>
                                    <small>比率</small>
                                    <select
                                        value={imageAspectRatio}
                                        onChange={(e) => setImageAspectRatio(e.target.value)}
                                        style={{ marginLeft: 4 }}
                                        className='ch-action-select'
                                    >
                                        {imageAspectRatioOptions.map(option => (
                                            <option key={option.value} value={option.value}>{option.label}</option>
                                        ))}
                                    </select>
                                </label>
                            ) : null }
                        </div>
                        : '' }
                        <div style={{marginLeft: '1em', fontSize: '1em'}}>
                            <Button onClick={newSession}>新規</Button>
                        </div>
                    </ConversationHeader.Actions>
                    : false }
                </ConversationHeader>
                <MessageList typingIndicator={ showTypingIndicator ?
                <TypingIndicator content={ typingIndicatorContent } />
                : false }>
                    {messages.map((msg, index) => (
                        <Message key={index} model={{
                            direction: msg.direction,
                            position: msg.position,
                            type: 'html',
                        }}>
                            { identifiers.length > 1 && 'sender' in msg ?
                            <Message.Header sender={msg.sender} />
                            : '' }
                            { msg.type === 'custom' && msg.payload && (
                            <Message.CustomContent>{
                                (() => {
                                    const payload = JSON.parse(msg.payload as string)
                                    if (payload.type === 'choice' || payload.type === 'suggest') {
                                        return (
                                            <>
                                                {payload.type === 'suggest' ? <div style={{ marginBottom: 6, fontWeight: 600 }}>関連質問</div> : null}
                                                {payload.options.map((option: string, index: number) => (
                                                    <Button border style={{color: 'black', backgroundColor: 'whitesmoke'}} key={index} onClick={() => sendMessage(option)}>{option}</Button>
                                                ))}
                                            </>
                                        )
                                    }
                                    if (payload.type === 'multi_choice') {
                                        return (
                                            <>
                                                {payload.options.map((option: string, index: number) => (
                                                    <Button
                                                        id={`multi-choice-${payload.messageIndex}-${index}`}
                                                        className={`multi-choice-${payload.messageIndex}`}
                                                        icon={<FontAwesomeIcon icon={(multiChoice[payload.messageIndex].includes(option)) ? faCheckSquare : faSquare} />}
                                                        style={{color: 'black', backgroundColor: 'whitesmoke'}}
                                                        key={index}
                                                        onClick={() => {
                                                            console.debug(`multi-choice-${payload.messageIndex}-${index}`)
                                                            setMultiChoice(prevMultiChoice => {
                                                                if (prevMultiChoice[payload.messageIndex].includes(option)) {
                                                                    return {
                                                                        ...prevMultiChoice,
                                                                        [payload.messageIndex]: prevMultiChoice[payload.messageIndex].filter((value) => value !== option)
                                                                    }
                                                                } else {
                                                                    return {
                                                                        ...prevMultiChoice,
                                                                        [payload.messageIndex]: [...prevMultiChoice[payload.messageIndex], option]
                                                                    }
                                                                }
                                                            })
                                                    }}>{option}</Button>
                                                ))}
                                                <SendButton style={{color: 'white', backgroundColor: 'royalblue'}} onClick={() => sendMessage(multiChoice[payload.messageIndex].join(','))}>送信</SendButton>
                                            </>
                                        )
                                    }
                                    return ''
                                })()
                            }</Message.CustomContent>
                            )}
                            { msg.type !== 'custom' && (
                            <Message.HtmlContent html={msg.message} />
                            )}
                        </Message>
                    ))}
                </MessageList>
                <MessageInput
                    attachButton={enableAttachment || enablePdf}
                    attachDisabled={conversationMode === 'image'}
                    placeholder='メッセージを入力してください'
                    onAttachClick={handleAttachClick}
                    onSend={text => sendMessage(text)}
                />
                {(attachment.length > 0 || csvData.length > 0) ?
                <InputToolbox>
                    { attachment.length > 0 ? attachment.map((attach, index) => {
                        const name = attachmentName[index] || `Attachment ${index + 1}`
                        console.debug(name)
                        return (
                            <AttachmentButton key={index} className='attached-button' onClick={() => {
                                setAttachment(attachment.filter((_, i) => i !== index))
                                setAttachmentName(attachmentName.filter((_, i) => i !== index))
                            }} border>
                                {name}
                            </AttachmentButton>
                        )
                    }) : null }
                    { csvData.length > 0 ? csvData.map((data, index) => {
                        const name = csvDataName[index] || `CSV Data ${index + 1}`
                        console.debug(name)
                        return (
                            <AttachmentButton key={index} className='attached-button' onClick={() => {
                                setCsvData(csvData.filter((_, i) => i !== index))
                                setCsvDataName(csvDataName.filter((_, i) => i !== index))
                            }} border>
                                {name}
                            </AttachmentButton>
                        )
                    }) : null }
                </InputToolbox>
                : null }
            </ChatContainer>
        </MainContainer>
    )
}

export default Gen2GoChat
