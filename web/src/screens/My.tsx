import * as React from "react";
import { CalendarX2 } from "lucide-react";
import { api } from "@/lib/api";
import { fmtRub } from "@/lib/format";
import { longDate, shortDate } from "@/lib/dates";
import { useApp } from "@/components/app-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";

type B = {
  id: number; date: string; time: string; past: boolean; pay_status: string | null; payable: boolean;
  pay_amount: number; amount: number; pay_url?: string; hold_until?: string;
};

export function My() {
  const { go, openPay, ok, fail, cancelBooking } = useApp();
  const [list, setList] = React.useState<B[] | null>(null);
  const [busyId, setBusyId] = React.useState<number | null>(null);

  const load = React.useCallback(async () => {
    try { setList((await api<{ bookings: B[] }>("/api/my")).bookings); } catch (e: any) { fail(e.message); setList([]); }
  }, [fail]);
  React.useEffect(() => { load(); }, [load]);

  async function payLater(b: B) {
    setBusyId(b.id);
    try {
      const r = await api<any>("/api/pay", { method: "POST", body: { id: b.id } });
      if (r.paid) { ok("Оплата получена. Спасибо!"); await load(); return; }
      openPay({ id: b.id, url: r.pay_url, later: true, amount: b.pay_amount, label: `${shortDate(b.date)}, ${b.time}` });
    } catch (e: any) { fail(e.message); } finally { setBusyId(null); }
  }

  if (list === null) return <div className="space-y-3"><Skeleton className="h-24 w-full" /><Skeleton className="h-24 w-full" /></div>;
  if (!list.length) {
    return (
      <Card><CardContent className="space-y-3 p-8 text-center">
        <CalendarX2 className="mx-auto h-9 w-9 text-muted-foreground" />
        <h3 className="text-lg font-semibold">Активных записей нет</h3>
        <p className="text-sm text-muted-foreground">Выберите удобное время в календаре.</p>
        <Button onClick={() => go("book")}>Выбрать время</Button>
      </CardContent></Card>
    );
  }

  return (
    <div className="space-y-3">
      {list.map((b) => {
        const pending = b.pay_status === "pending";
        const later = b.payable && (b.pay_status === "unpaid" || b.pay_status === "paying");
        const label = `${shortDate(b.date)}, ${b.time}`;
        return (
          <Card key={b.id} data-testid="my-row">
            <CardContent className="flex items-center gap-3 p-4">
              <div className="min-w-0 flex-1">
                <div className="font-semibold">{longDate(b.date)}</div>
                <div className="text-2xl font-bold tabular-nums text-primary">{b.time}</div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {pending && <Badge variant="warning">Ждёт оплаты до {b.hold_until}</Badge>}
                  {b.pay_status === "paid" && <Badge variant="secondary">Оплачено {fmtRub(b.amount)}</Badge>}
                  {later && <Badge variant="outline">{b.past ? "Сессия прошла, " : ""}не оплачено · {fmtRub(b.pay_amount)}</Badge>}
                </div>
              </div>
              <div className="flex shrink-0 flex-col items-stretch gap-1.5">
                {pending && (
                  <Button size="sm" onClick={() => b.pay_url ? openPay({ id: b.id, url: b.pay_url, hold: b.hold_until, label }) : fail("Не удалось открыть оплату. Отмените запись и запишитесь заново.")}>
                    Оплатить
                  </Button>
                )}
                {later && (
                  <Button size="sm" disabled={busyId === b.id} onClick={() => payLater(b)}>Оплатить {fmtRub(b.pay_amount)}</Button>
                )}
                {!b.past && (
                  <Button size="sm" variant="ghost-destructive" onClick={async () => { if (await cancelBooking(b.id, label, b.pay_status === "paid")) load(); }}>
                    Отменить
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>
        );
      })}
      <p className="text-xs text-muted-foreground">Напоминание придёт в чат с ботом заранее.</p>
    </div>
  );
}
