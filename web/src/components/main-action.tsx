import * as React from "react";
import { Button } from "@/components/ui/button";
import { inTg, tg } from "@/lib/telegram";

type Props = { text: string; visible: boolean; disabled?: boolean; loading?: boolean; onClick: () => void };

/** Главная кнопка экрана: в Telegram это MainButton, в обычном браузере нижняя панель. */
export function MainAction({ text, visible, disabled, loading, onClick }: Props) {
  const ref = React.useRef(onClick);
  ref.current = onClick;

  React.useEffect(() => {
    if (!inTg) return;
    const mb = tg.MainButton;
    const handler = () => ref.current();
    mb.onClick(handler);
    return () => { try { mb.offClick(handler); mb.hide(); } catch { /* */ } };
  }, []);

  React.useEffect(() => {
    if (!inTg) return;
    const mb = tg.MainButton;
    try {
      mb.setText(text);
      disabled ? mb.disable() : mb.enable();
      loading ? mb.showProgress() : mb.hideProgress();
      visible ? mb.show() : mb.hide();
    } catch { /* */ }
  }, [text, visible, disabled, loading]);

  if (inTg || !visible) return null;
  return (
    <div className="fixed inset-x-0 bottom-0 z-40 border-t bg-background/95 px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3 backdrop-blur">
      <div className="mx-auto max-w-md">
        <Button size="lg" className="w-full" disabled={disabled || loading} onClick={onClick} data-testid="main-action">
          {loading ? "Подождите…" : text}
        </Button>
      </div>
    </div>
  );
}
