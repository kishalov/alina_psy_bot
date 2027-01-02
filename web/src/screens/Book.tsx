import * as React from "react";
import { CalendarCheck2, Info, ShieldCheck } from "lucide-react";
import { api } from "@/lib/api";
import { haptic, openLinkNew, inTg } from "@/lib/telegram";
import { fmtRub, ruPlural } from "@/lib/format";
import { longDate, monthKey, shortDate, toObj, toStr } from "@/lib/dates";
import { useApp } from "@/components/app-context";
import { Calendar } from "@/components/ui/calendar";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Skeleton } from "@/components/ui/skeleton";
import { MainAction } from "@/components/main-action";
import { cn } from "@/lib/utils";

export function Book() {
  const { me, go, openPay, ok, fail } = useApp();
  const [slots, setSlots] = React.useState<Record<string, string[]> | null>(null);
  const [payNeeded, setPayNeeded] = React.useState(false);
  const [selDate, setSelDate] = React.useState<string | null>(null);
  const [selTime, setSelTime] = React.useState<string | null>(null);
  const [month, setMonth] = React.useState<Date>(toObj(me.today));
  const [consent, setConsent] = React.useState(false);
  const [busy, setBusy] = React.useState(false);

  const load = React.useCallback(async () => {
    const r = await api<{ days: Record<string, string[]>; pay_needed: boolean }>("/api/slots");
    setSlots(r.days);
    setPayNeeded(!!r.pay_needed && me.pay.enabled);
    const dates = Object.keys(r.days).sort();
    setSelDate((cur) => {
      if (cur && r.days[cur]) return cur;
      return null;
    });
    setSelTime(null);
    if (dates.length) setMonth(toObj(dates[0]));
  }, [me.pay.enabled]);

  React.useEffect(() => { load().catch((e) => fail(e.message)); }, [load, fail]);

  const p = me.pay;
  const openDays = slots ?? {};
  const count = Object.keys(openDays).filter((d) => d.startsWith(monthKey(month))).reduce((n, d) => n + openDays[d].length, 0);
  const needConsent = payNeeded && !!p.offer_url;

  async function book() {
    if (busy || !selDate || !selTime) return;
    if (needConsent && !consent) { fail("Подтвердите согласие с офертой"); return; }
    setBusy(true);
    const label = `${shortDate(selDate)}, ${selTime}`;
    try {
      const r = await api<any>("/api/book", { method: "POST", body: { slot: `${selDate}T${selTime}`, consent } });
      setSelTime(null);
      if (r.pay_url) { openPay({ id: r.id, url: r.pay_url, hold: r.hold_until, label }); return; }
      ok(`Вы записаны на ${label}`);
      go("my");
    } catch (e: any) {
      fail(e.message);
      setSelTime(null);
      try { await load(); } catch { /* */ }
    } finally {
      setBusy(false);
    }
  }

  const mainText = selDate && selTime
    ? `${payNeeded ? "Оплатить " + fmtRub(p.price) : "Записаться"} · ${shortDate(selDate)}, ${selTime}`
    : "";

  return (
    <div className="space-y-4">
      {!me.is_admin && p.price > 0 && (
        <Card className="border-primary/30 bg-primary/10">
          <CardContent className="flex gap-3 p-4">
            <Info className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
            <div className="text-sm">
              <div>
                {p.prepay_all ? "Стоимость сессии: " : `Стоимость первых ${p.prepaid_sessions} сессий: `}
                <b className="text-primary">{fmtRub(p.price)}</b>
              </div>
              <div className="text-muted-foreground">Оплата проходит через Робокассу удобным для вас способом.</div>
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="p-4 pt-4">
          {slots === null ? (
            <div className="space-y-3"><Skeleton className="h-6 w-40" /><Skeleton className="h-56 w-full" /></div>
          ) : (
            <>
              <p className="mb-1 text-sm text-muted-foreground">
                {count ? `Свободно: ${count} ${ruPlural(count, "окно", "окна", "окон")}` : "В этом месяце свободных окон нет"}
              </p>
              <Calendar
                mode="single"
                month={month}
                onMonthChange={setMonth}
                selected={selDate ? toObj(selDate) : undefined}
                onSelect={(d) => {
                  if (!d) return;
                  const s = toStr(d);
                  if (!openDays[s]) return;
                  setSelDate(s); setSelTime(null); haptic("sel");
                }}
                fromDate={toObj(me.today)}
                toDate={toObj(me.horizon_end)}
                disabled={(d) => !openDays[toStr(d)]}
                modifiers={{ open: (d) => !!openDays[toStr(d)] }}
                modifiersClassNames={{ open: "bg-accent text-accent-foreground font-semibold" }}
              />
            </>
          )}
        </CardContent>
      </Card>

      {slots !== null && !Object.keys(slots).length && (
        <Card><CardContent className="p-6 text-center">
          <CalendarCheck2 className="mx-auto mb-2 h-8 w-8 text-muted-foreground" />
          <h3 className="font-semibold">Свободных окон пока нет</h3>
          <p className="mt-1 text-sm text-muted-foreground">Загляните позже: новые времена появляются, когда расписание обновляется.</p>
        </CardContent></Card>
      )}

      {slots !== null && Object.keys(slots).length > 0 && !selDate && (
        <p className="py-2 text-center text-sm text-muted-foreground">Выберите день, и я покажу свободное время.</p>
      )}

      {selDate && openDays[selDate] && (
        <section className="space-y-3" data-testid="times">
          <h3 className="text-lg font-semibold">{longDate(selDate)}</h3>
          <div className="grid grid-cols-4 gap-2">
            {openDays[selDate].map((t) => (
              <Button
                key={t}
                variant={t === selTime ? "default" : "outline"}
                className={cn("h-11 tabular-nums", t === selTime && "ring-2 ring-primary/40")}
                aria-pressed={t === selTime}
                onClick={() => { setSelTime(t); haptic("sel"); }}
              >
                {t}
              </Button>
            ))}
          </div>

          {payNeeded && (
            <Card className="border-coral/40 bg-coral/10">
              <CardContent className="space-y-3 p-4 text-sm">
                <p>
                  <b>Предоплата {fmtRub(p.price)}.</b>{" "}
                  {p.prepay_all
                    ? "Сессия оплачивается заранее."
                    : `Первые ${p.prepaid_sessions} ${ruPlural(p.prepaid_sessions, "сессия оплачивается", "сессии оплачиваются", "сессий оплачиваются")} заранее.`}{" "}
                  Время за вами на {p.hold_minutes} мин, пока вы платите.
                </p>
                <p className="text-muted-foreground">
                  Отмена не позднее чем за {p.refund_hours} ч: деньги вернутся на карту.
                  {p.prepay_all ? "" : " Следующие сессии можно оплатить позже."}
                </p>
                {p.offer_url && (
                  <label className="flex cursor-pointer items-start gap-3">
                    <Checkbox checked={consent} onCheckedChange={(v) => { setConsent(v === true); haptic("sel"); }} id="consent" className="mt-0.5" />
                    <span>
                      Согласен с{" "}
                      <a href={p.offer_url} target="_blank" rel="noopener" className="font-medium text-primary underline underline-offset-2" onClick={(e) => { if (inTg) { e.preventDefault(); openLinkNew(p.offer_url); } }}>офертой</a>
                      {p.privacy_url && (
                        <> и{" "}
                          <a href={p.privacy_url} target="_blank" rel="noopener" className="font-medium text-primary underline underline-offset-2" onClick={(e) => { if (inTg) { e.preventDefault(); openLinkNew(p.privacy_url); } }}>политикой обработки данных</a>
                        </>
                      )}
                    </span>
                  </label>
                )}
              </CardContent>
            </Card>
          )}
          <p className="flex items-center gap-1.5 text-xs text-muted-foreground"><ShieldCheck className="h-3.5 w-3.5" /> Время указано по часовому поясу {me.tz}.</p>
        </section>
      )}

      <MainAction text={mainText} visible={!!(selDate && selTime)} disabled={needConsent && !consent} loading={busy} onClick={book} />
      {selDate && selTime && !inTg && <div className="h-20" />}
    </div>
  );
}
