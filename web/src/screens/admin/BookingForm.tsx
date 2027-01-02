import * as React from "react";
import { api } from "@/lib/api";
import { fmtRub } from "@/lib/format";
import { shortDate } from "@/lib/dates";
import { useApp } from "@/components/app-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { DateField } from "@/components/date-field";
import type { AdminBooking, AdminState } from "../Admin";

export function BookingForm({ adm, editing, onDone, onBack }: { adm: AdminState; editing: AdminBooking | null; onDone: () => Promise<void>; onBack: () => void }) {
  const { me, ok, fail } = useApp();
  const e = editing;
  const manual = !e || e.manual;
  const [name, setName] = React.useState(e?.name || "");
  const [contact, setContact] = React.useState(e?.username || "");
  const [date, setDate] = React.useState(e?.date || me.today);
  const [time, setTime] = React.useState(e?.time || adm.schedule.start);
  const [amount, setAmount] = React.useState(e && e.amount !== null && e.amount !== undefined ? String(e.amount) : "");
  const [busy, setBusy] = React.useState(false);

  const locked = !!(e && e.pay_status && e.pay_status !== "unpaid");
  const price = e && e.pay_amount ? e.pay_amount : me.pay?.price || 0;

  async function save() {
    if (manual && !name.trim()) { fail("Укажите имя клиента"); return; }
    if (!date || !time) { fail("Выберите дату и время"); return; }
    setBusy(true);
    try {
      if (!e) {
        await api("/api/admin/booking", { method: "POST", body: { name: name.trim(), contact: contact.trim(), slot: `${date}T${time}`, amount: amount.trim() } });
        ok(`Запись добавлена: ${shortDate(date)}, ${time}`);
      } else {
        const body: any = { id: e.id, slot: `${date}T${time}` };
        if (manual) { body.name = name.trim(); body.contact = contact.trim(); }
        if (!locked) body.amount = amount.trim();
        const r = await api<any>("/api/admin/booking/update", { method: "POST", body });
        ok(r.changed ? "Запись изменена" : "Изменений нет");
      }
      await onDone();
    } catch (err: any) { fail(err.message); setBusy(false); }
  }

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader><CardTitle className="text-lg">{e ? "Изменить запись" : "Добавить запись вручную"}</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {manual ? (
            <>
              <div className="space-y-2"><Label htmlFor="n-name">Имя клиента</Label><Input id="n-name" value={name} maxLength={80} autoComplete="off" onChange={(x) => setName(x.target.value)} /></div>
              <div className="space-y-2"><Label htmlFor="n-contact">Контакт, если нужен (телефон или @ник)</Label><Input id="n-contact" value={contact} maxLength={80} autoComplete="off" onChange={(x) => setContact(x.target.value)} /></div>
            </>
          ) : (
            <div><div className="font-semibold">{e!.name}</div><p className="text-sm text-muted-foreground">Записался через приложение: можно перенести время</p></div>
          )}
          <div className="space-y-2"><Label htmlFor="n-date">Дата</Label><DateField id="n-date" value={date} onChange={setDate} min={me.today} /></div>
          <div className="space-y-2"><Label htmlFor="n-time">Время</Label><Input id="n-time" type="time" value={time} onChange={(x) => setTime(x.target.value)} /></div>
          {locked ? (
            <div><div className="font-semibold">Стоимость: {fmtRub(e!.amount || 0)}</div><p className="text-sm text-muted-foreground">Оплата уже начата или получена, изменить нельзя</p></div>
          ) : (
            <div className="space-y-2">
              <Label htmlFor="n-amount">Стоимость, ₽</Label>
              <Input id="n-amount" type="number" inputMode="numeric" min={0} max={1000000} step={100} value={amount} onChange={(x) => setAmount(x.target.value)}
                placeholder={price ? `${price} (по умолчанию)` : "не указана"} />
              <p className="text-xs text-muted-foreground">
                {price ? `Пусто: обычная цена клиента ${fmtRub(price)}. 0: без оплаты. ` : ""}
                {e && !e.manual ? "Клиент увидит сумму на кнопке «Оплатить»." : ""}
              </p>
            </div>
          )}
          <div className="grid gap-2">
            <Button size="lg" disabled={busy} onClick={save} id={e ? "save-edit" : "save-new"}>{e ? "Сохранить" : "Добавить запись"}</Button>
            {e && <Button variant="ghost" onClick={onBack}>Назад</Button>}
          </div>
        </CardContent>
      </Card>
      <p className="text-xs text-muted-foreground">
        {e ? (e.manual ? "Изменения придут вам в чат." : "Клиент получит уведомление о новом времени.") : "Запись можно поставить на любое время. Напоминания о ней придут вам в чат."}
      </p>
    </div>
  );
}
