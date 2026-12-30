// Upstash Redis over its REST API, with plain fetch. Everything takes a Redis object so tests can pass a fake.
export type Arg = string | number;
export interface Redis {
  cmd(...args: Arg[]): Promise<any>;
  pipe(cmds: Arg[][]): Promise<any[]>;
}

export function upstash(url: string, token: string, fetchImpl: typeof fetch = fetch): Redis {
  const base = url.replace(/\/+$/, "");
  async function post(path: string, body: unknown): Promise<any> {
    const res = await fetchImpl(base + path, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    if (!res.ok) throw new Error(`redis http ${res.status}`);
    return res.json();
  }
  return {
    async cmd(...args) {
      const out = await post("", args);
      if (out.error) throw new Error("redis: " + out.error);
      return out.result;
    },
    async pipe(cmds) {
      if (!cmds.length) return [];
      const out = await post("/pipeline", cmds);
      return out.map((o: any) => {
        if (o.error) throw new Error("redis: " + o.error);
        return o.result;
      });
    },
  };
}

export function envRedis(): Redis {
  const url = process.env.UPSTASH_REDIS_REST_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN;
  if (!url || !token) throw new Error("UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN are not set");
  return upstash(url, token);
}

// HGETALL answers a flat list [field, value, ...]: turn it into an object.
export function pairs(flat: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  if (Array.isArray(flat)) for (let i = 0; i + 1 < flat.length; i += 2) out[String(flat[i])] = String(flat[i + 1]);
  return out;
}

export function parse<T>(text: unknown, fallback: T): T {
  if (typeof text !== "string") return fallback;
  try {
    return JSON.parse(text) as T;
  } catch {
    return fallback;
  }
}
