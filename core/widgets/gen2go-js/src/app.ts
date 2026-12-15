import { Gen2GoGenerateOptions, Gen2GoGenerateResult } from "./types"

// APIの接続先は、次の優先順で決める。
//   1. gen2goGenerate()のoptions.endpoint
//   2. ビルド時の環境変数ENDPOINT
//   3. このスクリプト自身の配信元。core/apiの<API_ROOT>/static/js/gen2go.jsから
//      配信される前提で、末尾の/static/js/<file>を取り除いたURLをAPIのルートとみなす。
// document.currentScriptはスクリプトの読み込み中しか参照できないため、ここで取得しておく。
const scriptBaseUrl: string | null = (() => {
    const script = document.currentScript as HTMLScriptElement | null
    if (!script || !script.src) {
        return null
    }
    // /static/js/配下以外から配信されている場合（webpack-dev-server等）は推定しない
    const match = script.src.match(/^(.*)\/static\/js\/[^/?#]*(?:[?#].*)?$/)
    return match ? match[1] : null
})()

const resolveEndpoint = (options: Gen2GoGenerateOptions): string | null => {
    const endpoint = options.endpoint || process.env.ENDPOINT || scriptBaseUrl
    return endpoint ? endpoint.replace(/\/+$/, '') : null
}

window.gen2goGenerate = async (target: string, options: Gen2GoGenerateOptions) => {
    const temperature = options.temperature ?? null
    const maxTokens = options.maxTokens ?? null
    const streaming = options.streaming ?? false
    const base64Image = options.base64Image ?? null
    const base64Pdf = options.base64Pdf ?? null
    const base64Data = options.base64Data ?? null
    const csvData = options.csvData ?? null
    const beforeClear = options.beforeClear ?? true
    const showWaitMessage = options.showErrorMessage ?? true
    const waitMessage = options.waitMessage ?? 'お待ちください...'
    const showErrorMessage = options.showErrorMessage ?? true
    const errorMessage = options.errorMessage ?? 'エラーが発生しました'

    if (options.identifier === '') {
        options.identifier = process.env.PROMPT_IDENTIFIER!
    }

    const targetEl = document.querySelector(target)
    if (targetEl === null) {
        console.error('[Gen2Go] target not found!')
        return
    }

    console.debug('options', options)
    
    if (beforeClear) {
        if (targetEl instanceof HTMLInputElement || targetEl instanceof HTMLTextAreaElement) {
            targetEl.value = ''
        }
    }

    const endpoint = resolveEndpoint(options)
    if (endpoint === null) {
        console.error('[Gen2Go] API endpoint could not be determined. Set options.endpoint.')
        return
    }
    const url = `${endpoint}/${options.identifier}/generate`
    if (showWaitMessage) {
        if (targetEl instanceof HTMLInputElement || targetEl instanceof HTMLTextAreaElement) {
            targetEl.value = waitMessage
        }
    }

    const params = {
        method: 'POST',
        body: JSON.stringify({
            prompt: options.prompt,
            temperature: temperature,
            max_tokens: maxTokens,
            streaming: streaming,
            base64_image: base64Image,
            base64_pdf: base64Pdf,
            base64_data: base64Data,
            csv_data: csvData,
            debug: options.debug,
        }),
        headers: {
            'Content-Type': 'application/json',
        }
    }

    if (options.streaming) {
        try {
            const response = await fetch(url, params)
            const reader = response.body!.getReader()
            const decoder = new TextDecoder()
            let receivedText = ''
            while (true) {
                const { value, done } = await reader.read()
                if (done) break
                receivedText += decoder.decode(value, {stream: true})
                const lines = receivedText.split('\n')
                receivedText = lines.pop() ?? ''
                lines.forEach((line) => {
                    if (line) {
                        const data = JSON.parse(line)
                        if (targetEl instanceof HTMLInputElement || targetEl instanceof HTMLTextAreaElement) {
                            targetEl.value = data.ai_message ?? ''
                        }
                    }
                })
            }    
        } catch (e) {
            console.error(e)
            if (showErrorMessage) {
                if (targetEl instanceof HTMLInputElement || targetEl instanceof HTMLTextAreaElement) {
                    targetEl.value = errorMessage
                }
            }
        }
    } else {
        fetch(url, params).then(async (res) => {
            console.debug(res)
            const result: Gen2GoGenerateResult = await res.json()
            if (targetEl instanceof HTMLInputElement || targetEl instanceof HTMLTextAreaElement) {
                if (result.error) {
                    targetEl.value = result.error
                } else {
                    targetEl.value = result.ai_message!
                }
            }
        }).catch(e => {
            console.error(e)
            if (showErrorMessage) {
                if (targetEl instanceof HTMLInputElement || targetEl instanceof HTMLTextAreaElement) {
                    targetEl.value = errorMessage
                }
            }    
        })    
    }
}