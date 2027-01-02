import * as React from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { DayPicker } from "react-day-picker";
import { ru } from "date-fns/locale";
import { cn } from "@/lib/utils";
import { buttonVariants } from "@/components/ui/button";

export type CalendarProps = React.ComponentProps<typeof DayPicker>;

function Calendar({ className, classNames, showOutsideDays = false, ...props }: CalendarProps) {
  return (
    <DayPicker
      locale={ru}
      weekStartsOn={1}
      showOutsideDays={showOutsideDays}
      className={cn("w-full", className)}
      classNames={{
        months: "flex flex-col",
        month: "space-y-3 w-full",
        caption: "flex justify-between items-center px-1 pt-1",
        caption_label: "text-base font-semibold capitalize",
        nav: "flex items-center gap-1",
        nav_button: cn(buttonVariants({ variant: "outline" }), "h-9 w-9 bg-transparent p-0 opacity-90 hover:opacity-100 disabled:opacity-35"),
        nav_button_previous: "",
        nav_button_next: "",
        table: "w-full border-collapse",
        head_row: "flex",
        head_cell: "text-muted-foreground rounded-md flex-1 font-medium text-xs py-1.5 text-center",
        row: "flex w-full mt-1.5",
        cell: "flex-1 flex justify-center p-0 text-center text-sm relative focus-within:relative focus-within:z-20",
        day: cn("h-10 w-10 rounded-full p-0 font-normal text-sm transition-colors hover:bg-accent aria-selected:opacity-100 disabled:cursor-default"),
        day_selected: "bg-primary text-primary-foreground font-bold hover:bg-primary hover:text-primary-foreground focus:bg-primary focus:text-primary-foreground",
        day_today: "ring-1 ring-inset ring-foreground/60",
        day_outside: "text-muted-foreground opacity-50",
        day_disabled: "text-muted-foreground/60 hover:bg-transparent",
        day_hidden: "invisible",
        ...classNames,
      }}
      components={{
        IconLeft: () => <ChevronLeft className="h-4 w-4" />,
        IconRight: () => <ChevronRight className="h-4 w-4" />,
      }}
      {...props}
    />
  );
}
Calendar.displayName = "Calendar";

export { Calendar };
