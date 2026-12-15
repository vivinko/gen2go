import { MessagePayload } from '@chatscope/chat-ui-kit-react'

interface Gen2GoChatProps {
    identifiers: string[],
}

interface MessageContext {
    page_content: string,
    score: string,
    knowledge_store_identifier?: string,
    knowledge_document_identifier?: string,
    title?: string,
    url?: string,
    file_name?: string,
    page_label?: string,
    page_number?: number,
}

interface ConversationMessage {
    role: string,
    message: string[],
    context: MessageContext[] | null,
}

interface ConversationType {
    session_id: string,
    messages: ConversationMessage[],
    generated_at: string,
}

interface MultiChoice {
    [key: string]: string[]
}

export { Gen2GoChatProps, ConversationType, ConversationMessage, MessageContext, MultiChoice }
