import { MessageContext } from './types';
declare const convertMarkdownToHtml: (markdownText: string, context: MessageContext[] | null) => Promise<string>;
declare const convertMessage: (message: any, role: string, sender: string | undefined, context: MessageContext[] | null) => Promise<any[]>;
export { convertMarkdownToHtml, convertMessage };
