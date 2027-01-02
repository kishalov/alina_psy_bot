// Даты приходят строками YYYY-MM-DD (время психолога), работаем с ними без часовых поясов.
export const pad = (n: number) => String(n).padStart(2, "0");
export const MONTHS_GEN = ["января","февраля","марта","апреля","мая","июня","июля","августа","сентября","октября","ноября","декабря"];
export const WDAYS = ["воскресенье","понедельник","вторник","среда","четверг","пятница","суббота"];
export const WD_SHORT = ["Пн","Вт","Ср","Чт","Пт","Сб","Вс"];

export const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export const toObj = (s: string) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
export const toStr = (o: Date) => `${o.getFullYear()}-${pad(o.getMonth() + 1)}-${pad(o.getDate())}`;
export const addDays = (s: string, n: number) => { const o = toObj(s); o.setDate(o.getDate() + n); return toStr(o); };
export const weekdayIdx = (s: string) => (toObj(s).getDay() + 6) % 7; // 0 = Пн
export const longDate = (s: string) => { const o = toObj(s); return `${cap(WDAYS[o.getDay()])}, ${o.getDate()} ${MONTHS_GEN[o.getMonth()]}`; };
export const shortDate = (s: string) => { const o = toObj(s); return `${WD_SHORT[(o.getDay() + 6) % 7]} ${pad(o.getDate())}.${pad(o.getMonth() + 1)}`; };
export const monthKey = (o: Date) => `${o.getFullYear()}-${pad(o.getMonth() + 1)}`;
