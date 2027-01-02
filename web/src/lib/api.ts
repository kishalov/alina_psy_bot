import { getSession, inTg, setSession, tg } from "./telegram";

// Адрес бэкенда. На Vercel задаётся переменной VITE_API_URL, локально пусто (тот же адрес).
export const API_URL: string = ((import.meta as any).env?.VITE_API_URL || "").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

let onUnauthorized: (() => void) | null = null;
export const setUnauthorizedHandler = (f: () => void) => { onUnauthorized = f; };

export async function api<T = any>(path: string, opts: { method?: string; body?: any; noAuthRedirect?: boolean } = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(API_URL + path, {
      method: opts.method || "GET",
      headers: {
        "X-Init-Data": inTg ? tg.initData : "",
        "X-Session": inTg ? "" : getSession(),
        "Content-Type": "application/json",
      },
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new ApiError("Нет связи с сервером. Проверьте интернет и попробуйте ещё раз.", 0);
  }
  let data: any = {};
  try { data = await res.json(); } catch {
    if (res.ok) throw new ApiError(`Сервер ответил не так, как ожидалось (адрес API: ${API_URL || "не задан"}). Проверьте переменную VITE_API_URL в Vercel и сделайте Redeploy.`, 0);
  }
  if (res.status === 401 && !inTg && !opts.noAuthRedirect) {
    setSession("");
    onUnauthorized?.();
    throw new ApiError(data.error || "Войдите через Telegram", 401);
  }
  if (!res.ok) throw new ApiError(data.error || "Что-то пошло не так. Попробуйте ещё раз.", res.status);
  return data as T;
}
