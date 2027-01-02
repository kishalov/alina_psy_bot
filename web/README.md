# Новая версия приложения (React + shadcn/ui + Radix, тёмная салатовая тема)

Старое приложение (`webapp/index.html`) работает как раньше. Эта версия — отдельный фронтенд,
он ходит в тот же бэкенд на Railway (те же записи, те же оплаты).

## Деплой на Vercel
1. Vercel → Add New → Project → выберите репозиторий `kishalov/alina_psy_bot`.
2. **Root Directory: `web`** (Framework Preset определится как Vite).
3. Environment Variables: `VITE_API_URL` = `https://alinapsybot-production.up.railway.app`
4. Deploy. Получите адрес вида `https://<проект>.vercel.app`.

## Настройка Railway (Variables)
- `CORS_ORIGINS` = `https://<проект>.vercel.app` (можно несколько через запятую; `*.vercel.app` разрешит и preview-деплои)
- `WEBAPP_V2_URL` = `https://<проект>.vercel.app`

После редеплоя Railway отправьте боту команду `/v2` (только администратору): придёт кнопка, открывающая новую версию внутри Telegram.
Обычная кнопка бота по-прежнему открывает старое приложение.

## Вход через браузер
Виджет Telegram Login работает только для домена, указанного в BotFather: `/setdomain` → `@alinkamapsy_bot` → адрес Vercel.

## Локально
```
cd web && npm install && cp .env.example .env && npm run dev
```

## Основное приложение
Пока задан `WEBAPP_V2_URL`, кнопка «Запустить приложение» и кнопка меню бота открывают новую версию.
Чтобы вернуть старую, удалите эту переменную в Railway. База и API общие, данные не переносятся и не теряются.
