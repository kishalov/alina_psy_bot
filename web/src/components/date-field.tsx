import * as React from "react";
import { CalendarDays } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Calendar } from "@/components/ui/calendar";
import { Button } from "@/components/ui/button";
import { longDate, toObj, toStr } from "@/lib/dates";

export function DateField({ value, onChange, min, id }: { value: string; onChange: (v: string) => void; min: string; id?: string }) {
  const [open, setOpen] = React.useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button id={id} type="button" variant="outline" className="h-11 w-full justify-start gap-2 bg-background px-3 text-base font-normal md:text-sm">
          <CalendarDays className="h-4 w-4 opacity-70" />
          {value ? `${longDate(value)} ${value.slice(0, 4)}` : "Выберите дату"}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[min(22rem,calc(100vw-1.5rem))] p-3">
        <Calendar
          mode="single"
          selected={value ? toObj(value) : undefined}
          defaultMonth={value ? toObj(value) : undefined}
          onSelect={(d) => { if (d) { onChange(toStr(d)); setOpen(false); } }}
          fromDate={toObj(min)}
          initialFocus
        />
      </PopoverContent>
    </Popover>
  );
}
