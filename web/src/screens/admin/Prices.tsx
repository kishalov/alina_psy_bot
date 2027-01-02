import * as React from "react";
import { Copy, Pencil, Send, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { haptic, openTgLink } from "@/lib/telegram";
import { fmtRub } from "@/lib/format";
import { useApp } from "@/components/app-context";
import { useConfirm } from "@/components/confirm";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";

type PriceData = {
  base: number; prepay_all: boolean;
  exempt: { key: string; name: string | null }[];
  clients: { id: number; name: string; username: string | null; price: number | null; exempt: boolean }[];
  prices: { key: string; price: number; label?: string | null; name?: string | null }[];
  links: { code: string; label: string; price: number; url: string; claimed: boolean; claimed_by: string | null }[];
};

const keyLabel = (x: { key: string; label?: string | null; name?: string | null }) =>
  (x.key.startsWith("id:") ? "ID " + x.key.slice(3) : x.key) + (x.label ? " · " + x.label : "") + (x.name ? " · " + x.name : "");
const keyToClient = (k: string) => (k.startsWith("id:") ? k.slice(3) : k);

async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return true; } catch { return false; }
}

export function Prices() {
  const { me, reloadMe, ok, fail } = useApp();
  const confirm = useConfirm();
  const [d, setD] = React.useState<PriceData | null>(null);
  const [base, setBase] = React.useState("");
  const [lkLabel, setLkLabel] = React.useState("");
  const [lkPrice, setLkPrice] = React.useState("");
  const [prClient, setPrClient] = React.useState("");
  const [prPrice, setPrPrice] = React.useState("");
  const [exClient, setExClient] = React.useState("");
  const [prName, setPrName] = React.useState("");
  const [editKey, setEditKey] = React.useState<string | null>(null);
  const [editName, setEditName] = React.useState("");
  const [rowPrice, setRowPrice] = React.useState<Record<number, string>>({});

  const apply = React.useCallback((x: PriceData) => {
    setD(x);
    setBase(x.base ? String(x.base) : "");
    const m: Record<number, string> = {};
    x.clients.forEach((c) => { m[c.id] = c.price === null ? "" : String(c.price); });
    setRowPrice(m);
  }, []);

  React.useEffect(() => { api<PriceData>("/api/admin/prices").then(apply).catch((e) => fail(e.message)); }, [apply, fail]);

  async function call(path: string, body: any, okMsg?: string): Promise<PriceData | null> {
    try {
      const r = await api<PriceData>(path, { method: "POST", body });
      apply(r);
      haptic("success");
      if (okMsg) ok(okMsg);
      return r;
    } catch (e: any) { fail(e.message); return null; }
  }

  if (!d) return <div className="space-y-3"><Skeleton className="h-28 w-full" /><Skeleton className="h-40 w-full" /></div>;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader><CardTitle className="text-lg">Предоплата</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <label className="flex cursor-pointer items-center justify-between gap-4">
            <span className="text-sm font-medium">Предоплата за каждую сессию</span>
            <Switch
              id="prepay-all"
              checked={d.prepay_all}
              onCheckedChange={async (on) => {
                const r = await call("/api/admin/prepay-all", { on }, on ? "Предоплата за каждую сессию включена" : "Предоплата только за первые сессии");
                if (r) await reloadMe();
              }}
            />
          </label>
          <p className="text-sm text-muted-foreground">
            {d.prepay_all
              ? "Включено: запись подтверждается только после оплаты. Исключения: клиенты из списка «Без предоплаты» ниже."
              : `Выключено: заранее оплачиваются только первые ${me.pay.prepaid_sessions} сессий нового клиента, остальные клиент оплачивает кнопкой «Оплатить» после записи.`}
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-lg">Базовая цена {d.prepay_all ? "сессии" : `первых ${me.pay.prepaid_sessions} сессий`}</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <div className="space-y-2">
            <Label htmlFor="base-price">Цена за сессию, ₽</Label>
            <Input id="base-price" type="number" inputMode="numeric" min={1} max={1000000} step={100} value={base} placeholder="1500" onChange={(e) => setBase(e.target.value)} />
          </div>
          <p className="text-sm text-muted-foreground">Её видят все клиенты без особой цены: в блоке на экране записи, на сайте и в оферте. На уже созданные записи и персональные цены не влияет.</p>
          <Button id="save-base" className="w-full" onClick={async () => {
            if (!base || Number(base) <= 0) { fail("Укажите цену больше нуля"); return; }
            if (await call("/api/admin/base-price", { price: base }, "Базовая цена сохранена")) await reloadMe();
          }}>Сохранить</Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-lg">Персональная ссылка с ценой</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <div className="space-y-2"><Label htmlFor="lk-label">Для кого (заметка, видна только вам)</Label><Input id="lk-label" value={lkLabel} maxLength={60} autoComplete="off" placeholder="Например, Мария" onChange={(e) => setLkLabel(e.target.value)} /></div>
          <div className="space-y-2"><Label htmlFor="lk-price">Цена за сессию, ₽</Label><Input id="lk-price" type="number" inputMode="numeric" min={0} max={1000000} step={100} value={lkPrice} placeholder={`${d.base} (базовая)`} onChange={(e) => setLkPrice(e.target.value)} /></div>
          <p className="text-sm text-muted-foreground">Отправьте ссылку клиенту. Когда он её откроет и нажмёт «Запустить» в боте, эта цена закрепится за его аккаунтом, и вы получите его имя и ID. Ссылка одноразовая: сработает только у первого, кто её откроет.</p>
          <Button id="make-link" className="w-full" onClick={async () => {
            if (!lkLabel.trim()) { fail("Напишите, для кого ссылка"); return; }
            if (lkPrice === "") { fail("Укажите цену"); return; }
            const label = lkLabel.trim();
            const r = await call("/api/admin/link", { action: "create", label, price: lkPrice }, "Ссылка создана");
            if (r) {
              setLkLabel(""); setLkPrice("");
              const l = r.links.find((x) => x.label === label && !x.claimed);
              if (l && (await copyText(l.url))) ok("Ссылка создана и скопирована");
            }
          }}>Создать ссылку</Button>
        </CardContent>
      </Card>

      {d.links.length > 0 && (
        <section className="space-y-2">
          <h3 className="px-1 text-sm font-medium text-muted-foreground">Ссылки</h3>
          <Card><CardContent className="p-0">
            {d.links.map((l, i) => (
              <div key={l.code}>
                {i > 0 && <Separator />}
                <div className="space-y-2 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-medium">{l.label}</div>
                      <div className="text-sm text-muted-foreground">{fmtRub(l.price)} · {l.claimed ? `активирована: ${l.claimed_by || "клиент"}` : "ждёт клиента"}</div>
                    </div>
                    {l.claimed ? <Badge variant="secondary">Активна</Badge> : <Badge variant="warning">Ждёт</Badge>}
                  </div>
                  {!l.claimed && (
                    <>
                      <p className="break-all text-xs text-muted-foreground">{l.url}</p>
                      <div className="flex flex-wrap gap-2">
                        <Button size="sm" variant="secondary" onClick={async () => (await copyText(l.url)) ? ok("Ссылка скопирована") : fail("Не удалось скопировать: выделите ссылку и скопируйте вручную")}><Copy /> Копировать</Button>
                        <Button size="sm" variant="secondary" onClick={() => openTgLink(`https://t.me/share/url?url=${encodeURIComponent(l.url)}&text=${encodeURIComponent("Ссылка для записи на сессию:")}`)}><Send /> Отправить</Button>
                        <Button size="sm" variant="ghost-destructive" onClick={async () => {
                          if (await confirm({ title: "Удалить ссылку?", message: "По ней уже нельзя будет получить цену.", confirmText: "Удалить", destructive: true })) await call("/api/admin/link", { action: "delete", code: l.code }, "Ссылка удалена");
                        }}><Trash2 /> Удалить</Button>
                      </div>
                    </>
                  )}
                </div>
              </div>
            ))}
          </CardContent></Card>
        </section>
      )}

      {d.clients.length > 0 && (
        <section className="space-y-2">
          <h3 className="px-1 text-sm font-medium text-muted-foreground">Клиенты и их цены</h3>
          <Card><CardContent className="p-0">
            {d.clients.map((c, i) => (
              <div key={c.id}>
                {i > 0 && <Separator />}
                <div className="space-y-2 p-4" data-testid="client-row">
                  <div className="min-w-0">
                    <div className="break-words font-medium">{c.name}</div>
                    <div className="text-sm text-muted-foreground">
                      {c.username ? `@${c.username} · ` : ""}{c.price === null ? `базовая ${fmtRub(d.base)}` : fmtRub(c.price)}{c.exempt ? " · без предоплаты" : ""}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Input className="h-10 w-28" type="number" inputMode="numeric" min={0} max={1000000} step={100} value={rowPrice[c.id] ?? ""} placeholder={String(d.base)} aria-label={`Цена для ${c.name}`} data-cid={c.id}
                      onChange={(e) => setRowPrice({ ...rowPrice, [c.id]: e.target.value })} />
                    <Button size="sm" variant="secondary" data-clsave={c.id} onClick={() => call("/api/admin/price", { client: String(c.id), price: (rowPrice[c.id] ?? "").trim() }, (rowPrice[c.id] ?? "").trim() === "" ? "Особая цена убрана" : "Цена сохранена")}>OK</Button>
                    <Button size="sm" variant="ghost" className="ml-auto text-primary" data-exempt={`id:${c.id}`} data-on={c.exempt ? "0" : "1"}
                      onClick={() => call("/api/admin/prepay-exempt", { client: String(c.id), on: !c.exempt }, c.exempt ? "Предоплата для клиента включена" : "Клиент записывается без предоплаты")}>
                      {c.exempt ? "Вернуть предоплату" : "Без предоплаты"}
                    </Button>
                  </div>
                </div>
              </div>
            ))}
          </CardContent></Card>
          <p className="px-1 text-xs text-muted-foreground">Впишите цену и нажмите OK: она действует для всех следующих сессий клиента. Пустое поле возвращает базовую цену.</p>
        </section>
      )}

      <Card>
        <CardHeader><CardTitle className="text-lg">Цена по нику или ID</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <div className="space-y-2"><Label htmlFor="pr-client">Ник в Telegram или Telegram ID</Label><Input id="pr-client" value={prClient} maxLength={40} autoComplete="off" autoCapitalize="off" placeholder="@anna" onChange={(e) => setPrClient(e.target.value)} /></div>
          <div className="space-y-2"><Label htmlFor="pr-name">Имя клиента (необязательно, видно только вам)</Label><Input id="pr-name" value={prName} maxLength={80} autoComplete="off" placeholder="Например, Анна" onChange={(e) => setPrName(e.target.value)} /></div>
          <div className="space-y-2"><Label htmlFor="pr-price">Цена за сессию, ₽</Label><Input id="pr-price" type="number" inputMode="numeric" min={0} max={1000000} step={100} value={prPrice} placeholder={`${d.base} (базовая)`} onChange={(e) => setPrPrice(e.target.value)} /></div>
          <p className="text-sm text-muted-foreground">Если ник известен, можно задать цену без ссылки. Она действует для всех сессий клиента, пока вы её не уберёте. 0 означает без оплаты.</p>
          <Button id="save-price" className="w-full" onClick={async () => {
            if (!prClient.trim()) { fail("Укажите ник или Telegram ID клиента"); return; }
            if (prPrice === "") { fail("Укажите цену"); return; }
            if (await call("/api/admin/price", { client: prClient.trim(), price: prPrice, name: prName.trim() }, "Цена сохранена")) { setPrClient(""); setPrPrice(""); setPrName(""); }
          }}>Сохранить</Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-lg">Без предоплаты</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <div className="space-y-2"><Label htmlFor="ex-client">Ник в Telegram или Telegram ID</Label><Input id="ex-client" value={exClient} maxLength={40} autoComplete="off" autoCapitalize="off" placeholder="@anna" onChange={(e) => setExClient(e.target.value)} /></div>
          <p className="text-sm text-muted-foreground">Такой клиент записывается без оплаты и платит кнопкой «Оплатить» в «Моих записях». Для остальных действует общее правило предоплаты.</p>
          <Button id="save-exempt" className="w-full" onClick={async () => {
            if (!exClient.trim()) { fail("Укажите ник или Telegram ID клиента"); return; }
            if (await call("/api/admin/prepay-exempt", { client: exClient.trim(), on: true }, "Клиент записывается без предоплаты")) setExClient("");
          }}>Разрешить запись без предоплаты</Button>
        </CardContent>
      </Card>

      {d.exempt.length > 0 && (
        <section className="space-y-2">
          <h3 className="px-1 text-sm font-medium text-muted-foreground">Клиенты без предоплаты</h3>
          <Card><CardContent className="p-0">
            {d.exempt.map((x, i) => (
              <div key={x.key}>
                {i > 0 && <Separator />}
                <div className="flex items-center justify-between gap-2 p-4">
                  <span className="min-w-0 break-words text-sm">{keyLabel(x)}</span>
                  <Button size="sm" variant="ghost-destructive" data-exempt={x.key} data-on="0" onClick={() => call("/api/admin/prepay-exempt", { client: keyToClient(x.key), on: false }, "Предоплата для клиента включена")}>Убрать</Button>
                </div>
              </div>
            ))}
          </CardContent></Card>
        </section>
      )}

      {d.prices.length > 0 ? (
        <section className="space-y-2">
          <h3 className="px-1 text-sm font-medium text-muted-foreground">Заданные цены</h3>
          <Card><CardContent className="p-0">
            {d.prices.map((x, i) => {
              const nm = x.name || x.label;
              const editing = editKey === x.key;
              const saveName = async () => {
                const r = await call("/api/admin/price-name", { client: keyToClient(x.key), name: editName.trim() }, editName.trim() ? "Имя сохранено" : "Имя убрано");
                if (r) setEditKey(null);
              };
              return (
                <div key={x.key}>
                  {i > 0 && <Separator />}
                  <div className="space-y-2 p-4" data-testid="price-row">
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        {nm && <div className="break-words font-medium">{nm}</div>}
                        <div className={nm ? "break-words text-sm text-muted-foreground" : "break-words text-sm"}>{keyLabel({ key: x.key })}</div>
                        <div className="text-sm text-muted-foreground">{fmtRub(x.price)}</div>
                      </div>
                      <div className="flex shrink-0 flex-col items-end">
                        <Button size="sm" variant="ghost" className="text-primary" data-nameedit={x.key} onClick={() => { setEditKey(editing ? null : x.key); setEditName(x.name || ""); }}>
                          <Pencil /> {nm ? "Имя" : "Добавить имя"}
                        </Button>
                        <Button size="sm" variant="ghost-destructive" data-priceoff={x.key} onClick={() => call("/api/admin/price", { client: keyToClient(x.key), price: "" }, "Особая цена убрана")}>Убрать</Button>
                      </div>
                    </div>
                    {editing && (
                      <div className="flex items-center gap-2">
                        <Input className="h-10" value={editName} maxLength={80} autoFocus autoComplete="off" placeholder="Имя клиента" aria-label="Имя клиента" data-nameinput={x.key}
                          onChange={(e) => setEditName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") saveName(); }} />
                        <Button size="sm" data-namesave={x.key} onClick={saveName}>OK</Button>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </CardContent></Card>
        </section>
      ) : (
        <p className="px-1 text-sm text-muted-foreground">Особых цен пока нет: для всех действует базовая {fmtRub(d.base)}.</p>
      )}
    </div>
  );
}
