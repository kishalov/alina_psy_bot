import * as React from "react";
import { toast } from "sonner";
import { LogIn } from "lucide-react";
import { api } from "@/lib/api";
import { setSession } from "@/lib/telegram";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export type SiteInfo = { seller_name: string; inn: string; offer_url: string; privacy_url: string; landing_html: string };

export function Login({ site }: { site: SiteInfo | null }) {
  const [bot, setBot] = React.useState<string | null>(null);
  const [review, setReview] = React.useState(false);
  const [login, setLogin] = React.useState("");
  const [pass, setPass] = React.useState("");
  const box = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    api<{ bot_username: string; review_login: boolean }>("/api/public-config", { noAuthRedirect: true })
      .then((c) => { setBot(c.bot_username || ""); setReview(!!c.review_login); })
      .catch(() => setBot(""));
  }, []);

  React.useEffect(() => {
    if (!bot || !box.current) return;
    window.onTelegramAuth = async (u: any) => {
      try {
        const r = await api<{ session: string }>("/api/login", { method: "POST", body: u, noAuthRedirect: true });
        setSession(r.session);
        location.reload();
      } catch (e: any) { toast.error(e.message); }
    };
    const sc = document.createElement("script");
    sc.async = true;
    sc.src = "https://telegram.org/js/telegram-widget.js?22";
    sc.setAttribute("data-telegram-login", bot);
    sc.setAttribute("data-size", "large");
    sc.setAttribute("data-radius", "12");
    sc.setAttribute("data-request-access", "write");
    sc.setAttribute("data-userpic", "false");
    sc.setAttribute("data-onauth", "onTelegramAuth(user)");
    box.current.appendChild(sc);
    return () => { if (box.current) box.current.innerHTML = ""; };
  }, [bot]);

  async function reviewLogin() {
    try {
      const r = await api<{ session: string }>("/api/login-password", { method: "POST", body: { login, password: pass }, noAuthRedirect: true });
      setSession(r.session);
      location.reload();
    } catch (e: any) { toast.error(e.message); }
  }

  return (
    <div className="space-y-5">
      <Card>
        <CardContent className="space-y-4 p-6 text-center">
          <LogIn className="mx-auto h-8 w-8 text-primary" />
          <h1 className="text-xl font-semibold">Запись на сессию</h1>
          <p className="text-sm text-muted-foreground">Войдите через Telegram, чтобы записаться, увидеть свои записи и получать напоминания.</p>
          <div ref={box} className="flex min-h-[44px] justify-center" data-testid="tg-login" />
          {bot === "" && <p className="text-sm text-muted-foreground">Вход через Telegram временно недоступен.</p>}
          {review && (
            <details className="text-left">
              <summary className="cursor-pointer text-center text-sm text-muted-foreground">Вход по логину и паролю</summary>
              <div className="mt-3 space-y-2">
                <Input value={login} onChange={(e) => setLogin(e.target.value)} autoComplete="username" placeholder="Логин" />
                <Input value={pass} onChange={(e) => setPass(e.target.value)} type="password" autoComplete="current-password" placeholder="Пароль" />
                <Button className="w-full" onClick={reviewLogin}>Войти</Button>
              </div>
            </details>
          )}
        </CardContent>
      </Card>
      {site?.landing_html && <div id="landing" dangerouslySetInnerHTML={{ __html: site.landing_html }} />}
    </div>
  );
}
