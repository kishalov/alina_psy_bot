import * as React from "react";
import { api } from "@/lib/api";
import { haptic } from "@/lib/telegram";
import { ruPlural } from "@/lib/format";
import { WD_SHORT, addDays, toObj, toStr, weekdayIdx } from "@/lib/dates";
import { useApp } from "@/components/app-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Calendar } from "@/components/ui/calendar";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import type { AdminState } from "../Admin";

export function Schedule({ adm, setAdm }: { adm: AdminState; setAdm: (a: AdminState) => void }) {
  const { me, ok, fail } = useApp();
  const s = adm.schedule;
  const [days, setDays] = React.useState<number[]>(s.days);
  const [start, setStart] = React.useState(s.start);
  const [end, setEnd] = React.useState(s.end);
  const [step, setStep] = React.useState(String(s.step));
  const [busy, setBusy] = React.useState(false);
  const [month, setMonth] = React.useState(toObj(me.today));
  const steps = Array.from(new Set([30, 45, 50, 60, 75, 90, s.step])).sort((a, b) => a - b);
  const last = addDays(me.today, 180);
  const off = new Set(adm.days_off);

  async function save() {
    setBusy(true);
    try {
      await api("/api/admin/schedule", { method: "POST", body: { days, start, end, step: Number(step) } });
      setAdm({ ...adm, schedule: { days, start, end, step: Number(step) } });
      ok("Расписание сохранено");
    } catch (e: any) { fail(e.message); }
    setBusy(false);
  }

  async function toggleOff(d: string) {
    const makeOff = !off.has(d);
    try {
      const r = await api<any>("/api/admin/dayoff", { method: "POST", body: { day: d, off: makeOff } });
      setAdm({ ...adm, days_off: makeOff ? [...adm.days_off, d] : adm.days_off.filter((x) => x !== d) });
      haptic("sel");
      if (makeOff && r.bookings) fail(`На этот день уже есть записей: ${r.bookings}. Они не отменены.`);
    } catch (e: any) { fail(e.message); }
  }

  const isWork = (d: string) => days.includes(weekdayIdx(d)) && d >= me.today && d <= last;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader><CardTitle className="text-lg">Рабочие дни и часы</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          <ToggleGroup type="multiple" value={days.map(String)} onValueChange={(v) => { setDays(v.map(Number).sort()); haptic("sel"); }}>
            {WD_SHORT.map((w, i) => <ToggleGroupItem key={w} value={String(i)} aria-label={w}>{w}</ToggleGroupItem>)}
          </ToggleGroup>
          <div className="grid grid-cols-2 gap-3">
            <div className="min-w-0 space-y-2"><Label htmlFor="f-start">Начало</Label><Input id="f-start" type="time" value={start} onChange={(e) => setStart(e.target.value)} /></div>
            <div className="min-w-0 space-y-2"><Label htmlFor="f-end">Конец</Label><Input id="f-end" type="time" value={end} onChange={(e) => setEnd(e.target.value)} /></div>
          </div>
          <div className="space-y-2">
            <Label>Длина слота</Label>
            <Select value={step} onValueChange={setStep}>
              <SelectTrigger id="f-step"><SelectValue /></SelectTrigger>
              <SelectContent>{steps.map((n) => <SelectItem key={n} value={String(n)}>{n} мин</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <Button size="lg" className="w-full" disabled={busy} onClick={save} id="save-sched">Сохранить расписание</Button>
        </CardContent>
      </Card>

      <Card>
        <CardContent className="p-4">
          <p className="mb-1 text-sm text-muted-foreground">
            {off.size ? `Закрыто: ${off.size} ${ruPlural(off.size, "день", "дня", "дней")}` : "Закрытых дней нет"}
          </p>
          <Calendar
            mode="single"
            month={month}
            onMonthChange={setMonth}
            onDayClick={(d) => { const k = toStr(d); if (isWork(k)) toggleOff(k); }}
            fromDate={toObj(me.today)}
            toDate={toObj(last)}
            disabled={(d) => !isWork(toStr(d))}
            modifiers={{ working: (d) => isWork(toStr(d)) && !off.has(toStr(d)), closed: (d) => off.has(toStr(d)) && toStr(d) >= me.today }}
            modifiersClassNames={{
              working: "bg-accent text-accent-foreground font-semibold",
              closed: "bg-destructive/20 text-destructive line-through",
            }}
          />
        </CardContent>
      </Card>
      <p className="text-xs text-muted-foreground">Нажмите на рабочий день, чтобы закрыть запись на него (отпуск, выходной). Нажмите ещё раз, чтобы открыть.</p>
    </div>
  );
}
