import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';
import type { OpenToolResult } from './types';

export interface HostCaps {
  canMessage: boolean;
  canUpdateContext: boolean;
  canOpenLinks: boolean;
}

class McpBridge {
  public app: App;
  public connected = false;
  public caps: HostCaps = { canMessage: false, canUpdateContext: false, canOpenLinks: false };
  private onInitResultCb: ((data: OpenToolResult) => void) | null = null;
  private onThemeCb: ((theme: string) => void) | null = null;

  constructor() {
    this.app = new App({ name: 'Codex Review', version: '0.2.0' }, {});
  }

  public async connect(
    onInitResult: (data: OpenToolResult) => void,
    onThemeChange?: (theme: string) => void
  ): Promise<void> {
    this.onInitResultCb = onInitResult;
    this.onThemeCb = onThemeChange ?? null;

    this.app.ontoolresult = (result) => {
      const sc = result?.structuredContent as OpenToolResult | undefined;
      if (sc && this.onInitResultCb) {
        this.onInitResultCb(sc);
      }
    };

    this.app.onhostcontextchanged = (ctx) => {
      if (ctx?.theme) {
        applyDocumentTheme(ctx.theme);
        this.onThemeCb?.(ctx.theme);
      }
      if (ctx?.styles?.variables) {
        applyHostStyleVariables(ctx.styles.variables);
      }
    };

    await this.app.connect();
    this.connected = true;

    const ctx = this.app.getHostContext();
    if (ctx?.theme) {
      applyDocumentTheme(ctx.theme);
      this.onThemeCb?.(ctx.theme);
    }
    if (ctx?.styles?.variables) {
      applyHostStyleVariables(ctx.styles.variables);
    }

    const hostCaps = this.app.getHostCapabilities() as Record<string, unknown> | undefined;
    this.caps = {
      canMessage: Boolean(hostCaps?.message),
      canUpdateContext: Boolean(hostCaps?.updateModelContext),
      canOpenLinks: Boolean(hostCaps?.openLinks),
    };
  }

  public async callTool<T = Record<string, unknown>>(
    name: string,
    args: Record<string, unknown> = {}
  ): Promise<T> {
    const res = await this.app.callServerTool({ name, arguments: args });
    if (res?.isError) {
      const errText =
        res.content?.map((c) => ('text' in c ? c.text : '')).join(' ') || `Tool ${name} failed`;
      throw new Error(errText);
    }
    return (res?.structuredContent ?? {}) as T;
  }

  public async sendMessageToChat(text: string): Promise<boolean> {
    if (!this.caps.canMessage) return false;
    await this.app.sendMessage({
      role: 'user',
      content: [{ type: 'text', text }],
    });
    return true;
  }

  public async attachToContext(text: string, label: string): Promise<boolean> {
    if (!this.caps.canUpdateContext) return false;
    await this.app.updateModelContext({
      content: [
        {
          type: 'text',
          text,
          _meta: { 'com.google.antigravity/ui': { label } },
        } as unknown as { type: 'text'; text: string },
      ],
    });
    return true;
  }

  public async openFileInAntigravity(absPath: string): Promise<boolean> {
    try {
      const normalized = absPath.replace(/\\/g, '/');
      const uri = /^[a-zA-Z]:\//.test(normalized)
        ? `file:///${normalized[0].toUpperCase()}${normalized.slice(1)}`
        : normalized.startsWith('file://')
          ? normalized
          : `file://${normalized.startsWith('/') ? '' : '/'}${normalized}`;

      const res = (await (
        this.app as unknown as {
          request: (req: unknown, schema?: unknown) => Promise<{ isError?: boolean }>;
        }
      ).request({
        method: 'com.google.antigravity/toggle-aux-pane',
        params: { tabType: 'fileView', uri },
      })) as { isError?: boolean } | undefined;
      return !res?.isError;
    } catch {
      return false;
    }
  }
}

export const mcpBridge = new McpBridge();
