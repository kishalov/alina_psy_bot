import * as React from "react";
import { api } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { AdminBookings } from "./admin/Bookings";
import { BookingForm } from "./admin/BookingForm";
import { Schedule } from "./admin/Schedule";
import { Prices } from "./admin/Prices";

export type AdminBooking = {
  id: number; date: string; time: string; name: string; username: string | null; manual: boolean;
  pay_status: string | null; hold_until?: string; pay_amount: number; amount: number | null; past: boolean; receipt_done: boolean;
};
export type AdminState = {
  bookings: AdminBooking[];
  schedule: { days: number[]; start: string; end: string; step: number };
  days_off: string[];
};

export function Admin() {
  const { fail } = useApp();
  const [adm, setAdm] = React.useState<AdminState | null>(null);
  const [tab, setTab] = React.useState("bookings");
  const [editing, setEditing] = React.useState<AdminBooking | null>(null);

  const reload = React.useCallback(async () => {
    try { setAdm(await api<AdminState>("/api/admin/state")); } catch (e: any) { fail(e.message); }
  }, [fail]);
  React.useEffect(() => { reload(); }, [reload]);

  if (!adm) return <div className="space-y-3"><Skeleton className="h-10 w-full" /><Skeleton className="h-40 w-full" /></div>;

  const cur = tab === "edit" ? "new" : tab;
  return (
    <Tabs value={cur} onValueChange={(v) => { setEditing(null); setTab(v); }}>
      <TabsList className="grid h-auto w-full grid-cols-4 bg-muted/60">
        <TabsTrigger value="bookings" className="px-1 text-[13px]">Записи</TabsTrigger>
        <TabsTrigger value="new" className="px-1 text-[13px]">Добавить</TabsTrigger>
        <TabsTrigger value="schedule" className="px-1 text-[13px]">Расписание</TabsTrigger>
        <TabsTrigger value="prices" className="px-1 text-[13px]">Цены</TabsTrigger>
      </TabsList>
      <TabsContent value="bookings">
        <AdminBookings adm={adm} reload={reload} onEdit={(b) => { setEditing(b); setTab("edit"); }} />
      </TabsContent>
      <TabsContent value="new">
        <BookingForm
          key={editing ? `e${editing.id}` : "n"}
          adm={adm}
          editing={editing}
          onDone={async () => { await reload(); setEditing(null); setTab("bookings"); }}
          onBack={() => { setEditing(null); setTab("bookings"); }}
        />
      </TabsContent>
      <TabsContent value="schedule">
        <Schedule adm={adm} setAdm={setAdm} />
      </TabsContent>
      <TabsContent value="prices">
        {cur === "prices" && <Prices />}
      </TabsContent>
    </Tabs>
  );
}
