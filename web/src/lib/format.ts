export const fmtRub = (n: number | string) => `${Number(n).toLocaleString("ru-RU")} ₽`;

export const ruPlural = (n: number, one: string, few: string, many: string) => {
  const a = n % 10, b = n % 100;
  return a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many;
};
