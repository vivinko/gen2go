export declare global {
    interface Gen2GoChatOptions {
        identifier: string | undefined,
        identifiers: string[] | undefined,
        endpoint: string | undefined,
        consoleRoot: string | undefined,
        layoutMode: string | undefined,
        enableAttachment: boolean | undefined,
        enablePdf: boolean | undefined,
        sidebar: boolean | undefined,
        sidebarDays: int | undefined,
        target: string | undefined,
        title: string | undefined,
        aiModelName: string | undefined,
        aiModelClass: string | undefined,
        reasoningEfforts: string[] | undefined,
        reasoningEffortDefault: string | undefined,
        welcomeMessage: string | undefined,
        initialMessage: string | undefined,
        systemParams: object | undefined,
        aiApp: boolean | undefined,
        userKey: string | undefined,
        debug: boolean | undefined,
        imageGeneration: boolean | undefined,
        autoSuggest: boolean | undefined,
    }
    interface Window {
        gen2goChat: function(Gen2GoChatOptions)
        gen2goOptions: Gen2GoChatOptions
    }
}
