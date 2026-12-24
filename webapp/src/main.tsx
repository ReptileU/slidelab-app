import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Component, StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter } from "react-router";

import { App } from "./App";
import { LangProvider } from "./lib/app";
import { initTelegram } from "./lib/tg";
import "./styles.css";

initTelegram();

// Telegram открывает приложение с данными в хэше (#tgWebAppData=…), а HashRouter принял бы их за маршрут
// и показал пустой экран. telegram-web-app.js уже прочитал их — переводим адрес на главную.
// Ссылка t.me/<бот>?startapp=order_<номер> (кнопка «Посмотреть презентацию» в карточке статуса) — сразу в заказ.
{
  const start = (window.Telegram?.WebApp?.initDataUnsafe as { start_param?: string } | undefined)?.start_param ?? "";
  const view = new URLSearchParams(location.search).get("view"); // кнопка «Посмотреть» под готовой презентацией
  const order = /^order_(\d+)$/.exec(start) ?? (view && /^\d+$/.test(view) ? [view, view] : null);
  const demo = start === "demo" || new URLSearchParams(location.search).has("demo");
  // кнопка «Продлить пакет» под напоминанием; из канала — t.me/<бот>?startapp=cover
  const go = new URLSearchParams(location.search).get("go") ?? start;
  if (demo) history.replaceState(null, "", `${location.pathname}${location.search}#/demo`);
  else if (go === "complete" && /^\d+$/.test(new URLSearchParams(location.search).get("id") ?? ""))
    history.replaceState(null, "", `${location.pathname}${location.search}#/order?complete=${new URLSearchParams(location.search).get("id")}`); // обложка понравилась — дооформить
  else if (go === "cover") history.replaceState(null, "", `${location.pathname}${location.search}#/cover`); // реклама: бесплатная обложка
  else if (go === "invite") history.replaceState(null, "", `${location.pathname}${location.search}#/invite`); // пост в канале «Приведи однокурсника»
  else if (go === "welcome") history.replaceState(null, "", `${location.pathname}${location.search}#/?welcome=1`); // подарок от друга
  else if (go === "cases") history.replaceState(null, "", `${location.pathname}${location.search}#/packages?points=1`); // «+50 баллов» → кейсы
  else if (go === "packages") history.replaceState(null, "", `${location.pathname}${location.search}#/packages`);
  else if (go === "profile") history.replaceState(null, "", `${location.pathname}${location.search}#/profile`); // подарок — в кошелёк
  else if (order) history.replaceState(null, "", `${location.pathname}${location.search}#/orders/${order[1]}`);
  else if (!location.hash.startsWith("#/")) history.replaceState(null, "", `${location.pathname}${location.search}#/`);
}

declare global {
  interface Window {
    __slReport?: (message: unknown) => void;
  }
}

class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error) {
    window.__slReport?.(error.stack ?? error.message);
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="page no-tabbar center" style={{ paddingTop: 80 }}>
        <h1 className="title2">SlideLab</h1>
        <p className="subhead secondary">Что-то пошло не так. Закройте и откройте приложение ещё раз.</p>
        <p className="caption secondary" style={{ whiteSpace: "pre-wrap", textAlign: "left" }}>{this.state.error.message}</p>
      </div>
    );
  }
}

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: true }, mutations: { retry: false } },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
    <QueryClientProvider client={queryClient}>
      <LangProvider>
        {/* HashRouter: статика раздаётся как есть, без серверных маршрутов */}
        <HashRouter>
          <App />
        </HashRouter>
      </LangProvider>
    </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
);
