export declare global {
    interface Window {
        gen2goGenerate: function
    }
}

export type Gen2GoGenerateOptions = {
    identifier: string,
    endpoint?: string | null,
    prompt: string,
    temperature?: number | null,
    maxTokens?: number | null,
    streaming?: bool | null,
    base64Image?: string | null,
    base64Pdf?: string | null,
    base64Data?: string | null,
    csvData?: string | null,
    beforeClear?: boolean | null,
    debug?: boolean | false,
    showWaitMessage?: boolean | null,
    waitMessage?: string | null,
    showErrorMessage?: boolean | null,
    errorMessage?: string | null,
}

export type Gen2GoGenerateResult = {
    generated_at?: string | null,
    system_message?: string | null,
    human_message?: string | null,
    ai_message?: string | null,
    generation_time?: number | null,
    detail?: string | null,
    error?: string | null,
}