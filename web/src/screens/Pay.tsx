import * as React from "react";
import { Clock, ReceiptText } from "lucide-react";
import { api } from "@/lib/api";
import { openUrl } from "@/lib/telegram";
import { fmtRub } from "@/lib/format";
import { useApp } from "@/components/app-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";

export function Pay() {
  const { payCtx, go, ok, fail, cancelBooking } = useApp();
  const ctx = payCtx;

  const check = React.useCallback(async () => {
    if (!ctx) return;
    try {
      const r = await api<{ status: string }>(`/api/pay/status?id=${ctx.id}`);
      if (r.status === "paid") {
        ok(ctx.later ? "Оплата получена. Спасибо!" : `Оплата получена. Вы записаны на ${ctx.label}`);
        go("my");
      } else if (r.status === "failed") {
        fail("Оплата не прошла. Можно попробовать ещё раз.");
        go("my");
      } else if (r.status === "expired") {
        fail("Время на оплату вышло. Выберите время заново.");
        go("book");
      }
    } catch { /* временный сбой сети: повторим на следующем опросе */ }
  }, [ctx, go, ok, fail]);

  React.useEffect(() => {
    const t = setInterval(check, 4000);
    const vis = () => { if (!document.hidden) check(); };
    document.addEventListener("visibilitychange", vis);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", vis); };
  }, [check]);

  if (!ctx) return null;
  return (
    <Card data-testid="pay-view">
      <CardContent className="space-y-4 p-6 text-center">
        <Clock className="mx-auto h-9 w-9 text-primary" />
        <h2 className="text-xl font-semibold">Ждём оплату</h2>
        <p className="text-sm text-muted-foreground">
          {ctx.later
            ? <>Оплатите в открывшейся странице: сессия {ctx.label}, {fmtRub(ctx.amount || 0)}.</>
            : <>Оплатите в открывшейся странице. Время {ctx.label} держим до {ctx.hold}.</>}
        </p>
        <div className="flex gap-2.5 rounded-lg border border-warning/40 bg-warning/10 p-3 text-left text-sm">
          <ReceiptText className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
          <p>
            <b>Дождитесь формирования чека</b> после оплаты и не закрывайте страницу сразу.
            <span className="mt-1 block text-muted-foreground">Если потом отмените запись, возврат занимает от 10 минут.</span>
          </p>
        </div>
        <div className="grid gap-2">
          <Button size="lg" onClick={() => openUrl(ctx.url)}>Открыть оплату</Button>
          <Button variant="secondary" onClick={check}>Проверить оплату</Button>
          {ctx.later ? (
            <Button variant="ghost" onClick={() => go("my")}>Назад к записям</Button>
          ) : (
            <Button variant="ghost-destructive" onClick={async () => { if (await cancelBooking(ctx.id, ctx.label)) go("book"); }}>
              Отменить запись
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
