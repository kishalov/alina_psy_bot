import * as React from "react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { haptic } from "@/lib/telegram";
import { useConfirm } from "@/components/confirm";

export type Me = {
  id: number; is_admin: boolean; tz: string; today: string; horizon_end: string; max_active: number;
  pay: {
    enabled: boolean; price: number; prepaid_sessions: number; prepay_all: boolean; hold_minutes: number;
    refund_hours: number; offer_url: string; privacy_url: string;
  };
};

export type PayCtx = { id: number; url: string; hold?: string; label: string; later?: boolean; amount?: number };
export type View = "book" | "my" | "admin" | "pay";

type Ctx = {
  me: Me;
  reloadMe: () => Promise<void>;
  view: View;
  go: (v: View) => void;
  payCtx: PayCtx | null;
  openPay: (ctx: PayCtx) => void;
  cancelBooking: (id: number, label: string, paid?: boolean) => Promise<boolean>;
  ok: (msg: string, ms?: number) => void;
  fail: (msg: string) => void;
};

const AppContext = React.createContext<Ctx | null>(null);
export const useApp = () => {
  const c = React.useContext(AppContext);
  if (!c) throw new Error("AppContext");
  return c;
};

export function AppProvider(props: {
  me: Me; reloadMe: () => Promise<void>; view: View; go: (v: View) => void;
  payCtx: PayCtx | null; openPay: (c: PayCtx) => void; children: React.ReactNode;
}) {
  const { me, reloadMe, view, go, payCtx, openPay, children } = props;
  const confirm = useConfirm();
  const ok = React.useCallback((msg: string, ms = 2800) => { haptic("success"); toast.success(msg, { duration: ms }); }, []);
  const fail = React.useCallback((msg: string) => { haptic("error"); toast.error(msg, { duration: 4500 }); }, []);

  const cancelBooking = React.useCallback(
    async (id: number, label: string, paid = false) => {
      const rule = paid && !me.is_admin
        ? ` Отмена не позднее чем за ${me.pay.refund_hours} ч возвращает предоплату, позже предоплата не возвращается автоматически.`
        : "";
      const yes = await confirm({
        title: "Отменить запись?",
        message: `Запись${label ? " на " + label : ""} будет отменена.${rule}`,
        confirmText: "Отменить запись",
        cancelText: "Назад",
        destructive: true,
      });
      if (!yes) return false;
      try {
        const r = await api("/api/cancel", { method: "POST", body: { id: Number(id) } });
        let msg = "Запись отменена";
        if (r.refund === "done") msg += me.is_admin ? ". Предоплата возвращена, аннулируйте чек в «Мой налог»" : ". Предоплата вернётся на карту, возврат занимает от 10 минут";
        else if (r.refund === "late") msg += me.is_admin ? ". Предоплата не возвращена: отмена была слишком поздней" : `. Менее чем за ${r.refund_hours} ч предоплата не возвращается автоматически, вопрос решит психолог`;
        else if (r.refund === "failed") msg += me.is_admin ? ". Автовозврат не удался: верните оплату в кабинете Робокассы" : ". Возврат оформит психолог";
        ok(msg, msg.length > 40 ? 6000 : 2800);
        return true;
      } catch (e: any) {
        fail(e.message);
        return false;
      }
    },
    [confirm, me, ok, fail]
  );

  const value = React.useMemo(
    () => ({ me, reloadMe, view, go, payCtx, openPay, cancelBooking, ok, fail }),
    [me, reloadMe, view, go, payCtx, openPay, cancelBooking, ok, fail]
  );
  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}
