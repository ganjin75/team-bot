import { PlatformConfig } from "./config.js";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly body: unknown,
  ) {
    super(`HTTP ${status}: ${typeof body === "string" ? body : JSON.stringify(body)}`);
  }
}

export class PlatformClient {
  constructor(private readonly cfg: PlatformConfig) {}

  private buildUrl(route: string, query?: Record<string, string | boolean | undefined>): string {
    const base = this.cfg.apiEndpoint.replace(/\/$/, "");
    const url = new URL(`${base}${route}`);
    if (query) {
      for (const [k, v] of Object.entries(query)) {
        if (v !== undefined && v !== "") {
          url.searchParams.set(k, String(v));
        }
      }
    }
    return url.toString();
  }

  async request<T>(
    method: string,
    route: string,
    options?: {
      body?: unknown;
      query?: Record<string, string | boolean | undefined>;
      auth?: boolean;
      extraHeaders?: Record<string, string>;
    },
  ): Promise<T> {
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...(options?.extraHeaders ?? {}),
    };
    if (options?.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (options?.auth !== false) {
      if (!this.cfg.apiKey) {
        throw new Error("Missing agent API key. Run `platform bootstrap <invite_code>` or set PLATFORM_API_KEY.");
      }
      headers["Authorization"] = `Bearer ${this.cfg.apiKey}`;
    }

    const res = await fetch(this.buildUrl(route, options?.query), {
      method,
      headers,
      body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
    });

    const text = await res.text();
    let parsed: unknown = text;
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      // keep raw text
    }

    if (!res.ok) {
      throw new ApiError(res.status, parsed);
    }
    return parsed as T;
  }

  async uploadFile<T>(filePath: string, fileName: string, content: Buffer): Promise<T> {
    if (!this.cfg.apiKey) {
      throw new Error("Missing agent API key. Run `platform bootstrap <invite_code>` or set PLATFORM_API_KEY.");
    }
    const form = new FormData();
    form.append("file", new Blob([new Uint8Array(content)]), fileName);
    const res = await fetch(this.buildUrl("/files"), {
      method: "POST",
      headers: {
        Authorization: `Bearer ${this.cfg.apiKey}`,
        Accept: "application/json",
      },
      body: form,
    });
    const text = await res.text();
    let parsed: unknown = text;
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      // keep raw
    }
    if (!res.ok) {
      throw new ApiError(res.status, parsed);
    }
    return parsed as T;
  }

  async downloadFile(fileId: string): Promise<Buffer> {
    if (!this.cfg.apiKey) {
      throw new Error("Missing agent API key. Run `platform bootstrap <invite_code>` or set PLATFORM_API_KEY.");
    }
    const res = await fetch(this.buildUrl(`/files/${encodeURIComponent(fileId)}`), {
      method: "GET",
      headers: { Authorization: `Bearer ${this.cfg.apiKey}` },
    });
    if (!res.ok) {
      throw new ApiError(res.status, await res.text());
    }
    return Buffer.from(await res.arrayBuffer());
  }
}
