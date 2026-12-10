"use strict";

const app = window.Telegram?.WebApp;
const eventId = window.location.pathname.split("/").at(-1);
const result = document.getElementById("result");
const label = document.getElementById("result-label");
const detail = document.getElementById("result-detail");
const camera = document.getElementById("camera");
const manual = document.getElementById("manual");
const code = document.getElementById("code");
const submit = document.getElementById("submit");
const messages = {
  ok: ["Проходи", "good"],
  used: ["Билет уже использован", "warn"],
  wrong_event: ["Билет на другую вечеринку", "bad"],
  invalid: ["Билет не найден", "bad"],
  closed: ["Проверка закрыта", "warn"],
  forbidden: ["У тебя нет доступа к этой вечеринке", "bad"],
  unauthorized: ["Открой сканер заново из бота", "warn"],
};
const hasCamera = Boolean(app?.showScanQrPopup && app.isVersionAtLeast?.("6.4"));

function show(text, tone = "idle", info = "") {
  result.dataset.tone = tone;
  label.textContent = text;
  detail.textContent = info;
}

async function request(method, body) {
  const headers = { "X-Telegram-Init-Data": app.initData };
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(`/api/scan/${encodeURIComponent(eventId)}`, {
    method,
    headers,
    body: body && JSON.stringify(body),
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
  });
  return response.json();
}

let busy = false;
let authorized = false;

function controlState() {
  camera.disabled = busy || !authorized || !hasCamera;
  code.disabled = submit.disabled = busy || !authorized;
}

async function check(value) {
  if (busy || !authorized) return;
  busy = true;
  controlState();
  show("Проверяем билет…");
  try {
    const data = await request("POST", { code: value });
    const [text, tone] = messages[data.status] || ["Проверка недоступна", "bad"];
    const guest = data.name ? `${data.name} · визитов в клуб: ${data.visits}` : "";
    show(text, tone, guest);
    if (data.status === "forbidden" || data.status === "unauthorized") authorized = false;
    app.HapticFeedback?.notificationOccurred(tone === "good" ? "success" : tone === "warn" ? "warning" : "error");
  } catch {
    show("Нет ответа от сервера", "bad", "Проверь интернет и отсканируй снова.");
  } finally {
    busy = false;
    controlState();
  }
}

camera.addEventListener("click", () => {
  try {
    app.showScanQrPopup({ text: "Наведи камеру на QR-билет КРУГА" }, (value) => {
      void check(value);
      return true;
    });
  } catch {
    show("Камера недоступна", "warn", "Введи код вручную.");
  }
});

manual.addEventListener("submit", (event) => {
  event.preventDefault();
  const value = code.value.trim();
  if (value) {
    code.value = "";
    void check(value);
  }
});

async function start() {
  if (!app?.initData) {
    show("Открой сканер из бота", "warn", "В Telegram выбери «Сканер на входе» и нужную вечеринку.");
    return;
  }
  app.ready();
  app.expand();
  try {
    const data = await request("GET");
    if (data.status !== "ok") {
      show(...(messages[data.status] || ["Вечеринка недоступна", "bad"]));
      return;
    }
    document.getElementById("club").textContent = data.club;
    document.getElementById("event").textContent = data.name;
    authorized = true;
    show("Ожидаем билет", "idle", hasCamera ? "Проверь QR-билет гостя." : "Камера недоступна. Введи код вручную.");
    controlState();
  } catch {
    show("Нет ответа от сервера", "bad", "Проверь интернет и открой сканер заново.");
  }
}
void start();
