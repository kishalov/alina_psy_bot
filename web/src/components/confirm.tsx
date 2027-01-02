import * as React from "react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type Opts = { title: string; message?: string; confirmText?: string; cancelText?: string; destructive?: boolean };
type Fn = (o: Opts) => Promise<boolean>;

const ConfirmContext = React.createContext<Fn>(async () => false);
export const useConfirm = () => React.useContext(ConfirmContext);

export function ConfirmProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = React.useState<(Opts & { resolve: (v: boolean) => void }) | null>(null);
  const confirm = React.useCallback<Fn>((o) => new Promise<boolean>((resolve) => setState({ ...o, resolve })), []);
  const close = (v: boolean) => { state?.resolve(v); setState(null); };
  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      <AlertDialog open={!!state} onOpenChange={(o) => { if (!o) close(false); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{state?.title}</AlertDialogTitle>
            {state?.message ? <AlertDialogDescription>{state.message}</AlertDialogDescription> : null}
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel onClick={() => close(false)}>{state?.cancelText || "Отмена"}</AlertDialogCancel>
            <AlertDialogAction
              className={cn(state?.destructive && buttonVariants({ variant: "destructive" }))}
              onClick={() => close(true)}
            >
              {state?.confirmText || "Да"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </ConfirmContext.Provider>
  );
}
