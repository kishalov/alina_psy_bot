import { api } from "@/lib/api";
import { openTgLink } from "@/lib/telegram";
import { fmtRub } from "@/lib/format";
import { longDate, shortDate } from "@/lib/dates";
import { useApp } from "@/components/app-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import type { AdminBooking, AdminState } from "../Admin";

export function AdminBookings({ adm, reload, onEdit }: { adm: AdminState; reload: () => Promise<void>; onEdit: (b: AdminBooking) => void }) {
  const { cancelBooking, ok, fail } = useApp();
  if (!adm.bookings.length) {
    return (
      <Card><CardContent className="space-y-1 p-8 text-center">
        <h3 className="text-lg font-semibold">Записей пока нет</h3>
        <p className="text-sm text-muted-foreground">Новые записи появятся здесь и придут в чат.</p>
      </CardContent></Card>
    );
  }
  const groups: Record<string, AdminBooking[]> = {};
  adm.bookings.forEach((b) => { (groups[b.date] = groups[b.date] || []).push(b); });

  async function receipt(id: number) {
    try {
      await api("/api/admin/receipt", { method: "POST", body: { id, done: true } });
      await reload();
      ok("Отмечено: чек выдан");
    } catch (e: any) { fail(e.message); }
  }

  return (
    <div className="space-y-5">
      {Object.keys(groups).sort().map((d) => (
        <section key={d} className="space-y-2">
          <h3 className="px-1 text-sm font-medium text-muted-foreground">{longDate(d)}</h3>
          <Card>
            <CardContent className="p-0">
              {groups[d].map((b, i) => {
                const unpaid = (b.pay_status === "unpaid" || b.pay_status === "paying") && b.pay_amount > 0;
                return (
                  <div key={b.id}>
                    {i > 0 && <Separator />}
                    <div className="flex items-start gap-3 p-4" data-testid="admin-row">
                      <div className="w-14 shrink-0 text-lg font-bold tabular-nums text-primary">{b.time}</div>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="break-words font-medium">{b.name}</div>
                        {b.username && (b.manual
                          ? <div className="text-sm text-muted-foreground">{b.username}</div>
                          : <button className="text-sm text-primary underline underline-offset-2" onClick={() => openTgLink(`https://t.me/${b.username}`)}>@{b.username}</button>)}
                        <div className="flex flex-wrap gap-1.5">
                          {b.pay_status === "pending" && <Badge variant="warning">Ждёт оплаты до {b.hold_until}</Badge>}
                          {unpaid && <Badge variant={b.past ? "destructive" : "outline"}>{b.past ? "Сессия прошла, " : ""}{b.pay_status === "paying" ? "идёт оплата" : "не оплачено"} · {fmtRub(b.pay_amount)}</Badge>}
                          {!b.pay_status && b.amount ? <Badge variant="outline">Стоимость {fmtRub(b.amount)}</Badge> : null}
                          {b.pay_status === "paid" && (b.receipt_done
                            ? <Badge variant="secondary">Оплачено {fmtRub(b.amount || 0)} · чек выдан</Badge>
                            : <Badge variant="warning">Оплачено {fmtRub(b.amount || 0)} · нужен чек</Badge>)}
                        </div>
                        {b.pay_status === "paid" && !b.receipt_done && (
                          <button className="text-sm text-primary underline underline-offset-2" onClick={() => receipt(b.id)}>Отметить: чек выдан</button>
                        )}
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-0.5">
                        <Button size="sm" variant="ghost" className="text-primary" onClick={() => onEdit(b)}>Изменить</Button>
                        <Button size="sm" variant="ghost-destructive" onClick={async () => { if (await cancelBooking(b.id, `${shortDate(b.date)}, ${b.time}`)) await reload(); }}>Отменить</Button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </CardContent>
          </Card>
        </section>
      ))}
    </div>
  );
}
