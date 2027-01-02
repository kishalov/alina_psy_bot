import * as React from "react";
import { Toaster } from "sonner";
import { api, setUnauthorizedHandler } from "@/lib/api";
import { getSession, inTg, initTelegram, openUrl, setSession } from "@/lib/telegram";
import { AppProvider, type Me, type PayCtx, type View } from "@/components/app-context";
import { ConfirmProvider } from "@/components/confirm";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Login, type SiteInfo } from "@/screens/Login";
import { Book } from "@/screens/Book";
import { My } from "@/screens/My";
import { Pay } from "@/screens/Pay";
import { Admin } from "@/screens/Admin";

initTelegram();

export default function App() {
  const [auth, setAuth] = React.useState<"loading" | "login" | "ready" | "error">("loading");
  const [err, setErr] = React.useState("");
  const [me, setMe] = React.useState<Me | null>(null);
  const [view, setView] = React.useState<View>("book");
  const [payCtx, setPayCtx] = React.useState<PayCtx | null>(null);
  const [site, setSite] = React.useState<SiteInfo | null>(null);

  const loadMe = React.useCallback(async () => {
    const m = await api<Me>("/api/me");
    if (!m || !m.pay) throw new Error("Сервер вернул неполный ответ. Проверьте VITE_API_URL и CORS_ORIGINS.");
    setMe(m);
  }, []);

  React.useEffect(() => {
    setUnauthorizedHandler(() => setAuth("login"));
    api<SiteInfo>("/api/site-info", { noAuthRedirect: true }).then(setSite).catch(() => {});
    if (!inTg && !getSession()) { setAuth("login"); return; }
    loadMe().then(() => setAuth("ready")).catch((e) => {
      if (!inTg && !getSession()) return;
      setErr(e.message); setAuth("error");
    });
  }, [loadMe]);

  const go = React.useCallback((v: View) => { setView(v); window.scrollTo({ top: 0 }); }, []);
  const openPay = React.useCallback((c: PayCtx) => {
    setPayCtx(c); setView("pay");
    openUrl(c.url);
  }, []);

  return (
    <ConfirmProvider>
      <div className="mx-auto min-h-screen max-w-md px-4 pb-8 pt-3">
        {auth === "loading" && <div className="space-y-3 pt-6"><Skeleton className="h-10 w-full" /><Skeleton className="h-64 w-full" /></div>}
        {auth === "login" && <Login site={site} />}
        {auth === "error" && (
          <div className="space-y-3 pt-16 text-center">
            <h2 className="text-lg font-semibold">Не получилось загрузить</h2>
            <p className="text-sm text-muted-foreground">{err}</p>
            <Button onClick={() => location.reload()}>Попробовать ещё раз</Button>
          </div>
        )}
        {auth === "ready" && me && (
          <AppProvider me={me} reloadMe={loadMe} view={view} go={go} payCtx={payCtx} openPay={openPay}>
            <Tabs value={view === "pay" ? "book" : view} onValueChange={(v) => { setPayCtx(null); go(v as View); }} className="mb-4">
              <TabsList className="grid w-full" style={{ gridTemplateColumns: `repeat(${me.is_admin ? 3 : 2}, minmax(0, 1fr))` }}>
                <TabsTrigger value="book">Запись</TabsTrigger>
                <TabsTrigger value="my">Мои записи</TabsTrigger>
                {me.is_admin && <TabsTrigger value="admin">Кабинет</TabsTrigger>}
              </TabsList>
            </Tabs>
            {view === "book" && <Book key="book" />}
            {view === "my" && <My key="my" />}
            {view === "pay" && <Pay key="pay" />}
            {view === "admin" && me.is_admin && <Admin key="admin" />}
          </AppProvider>
        )}
        <footer className="mt-10 text-center text-xs text-muted-foreground" data-testid="footer">
          {site?.seller_name ? `${site.seller_name} · ` : ""}Самозанятый · ИНН {site?.inn || "773002035777"}
          {site && <> · <a className="underline underline-offset-2" href={site.offer_url} target="_blank" rel="noopener">Оферта</a> · <a className="underline underline-offset-2" href={site.privacy_url} target="_blank" rel="noopener">Конфиденциальность</a></>}
          {!inTg && getSession() && (
            <button className="ml-2 underline underline-offset-2" onClick={() => { setSession(""); location.reload(); }}>Выйти</button>
          )}
        </footer>
      </div>
      <Toaster
        position="top-center"
        theme="dark"
        offset={12}
        toastOptions={{ classNames: { toast: "!bg-popover !text-popover-foreground !border !border-border", title: "!text-sm" } }}
      />
    </ConfirmProvider>
  );
}
