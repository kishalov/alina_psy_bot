// Обвязка Telegram Mini App. Вне Telegram (обычный браузер) tg пустой, вход идёт через Telegram Login.
declare global {
  interface Window {
    Telegram?: any;
    onTelegramAuth?: (u: any) => void;
  }
}

export const tg: any = typeof window !== "undefined" ? window.Telegram?.WebApp : undefined;
export const inTg: boolean = !!(tg && tg.initData);

export const SKEY = "psy_session";
export const getSession = (): string => {
  try { return localStorage.getItem(SKEY) || ""; } catch { return ""; }
};
export const setSession = (v: string) => {
  try { v ? localStorage.setItem(SKEY, v) : localStorage.removeItem(SKEY); } catch { /* приватный режим */ }
};

export type Haptic = "sel" | "success" | "error";
export const haptic = (kind: Haptic) => {
  try {
    if (kind === "sel") tg.HapticFeedback.selectionChanged();
    else tg.HapticFeedback.notificationOccurred(kind);
  } catch { /* вне Telegram */ }
};

export const openUrl = (u: string) => {
  if (inTg && tg.openLink) tg.openLink(u);
  else if (/^https?:/.test(u)) window.location.href = u;
  else window.open(u, "_blank");
};

export const openLinkNew = (u: string) => {
  if (inTg && tg.openLink) tg.openLink(u);
  else window.open(u, "_blank", "noopener");
};

export const openTgLink = (u: string) => {
  if (inTg && tg.openTelegramLink) tg.openTelegramLink(u);
  else window.open(u, "_blank", "noopener");
};

export function initTelegram() {
  if (!inTg) return;
  try {
    tg.ready();
    tg.expand();
    tg.setHeaderColor?.("#10130b");
    tg.setBackgroundColor?.("#10130b");
    tg.setBottomBarColor?.("#10130b");
    tg.MainButton.setParams({ color: "#b4db6b", text_color: "#0f1408" });
  } catch { /* старые версии Telegram */ }
}
