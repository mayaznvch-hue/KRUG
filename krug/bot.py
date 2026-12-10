import re
import secrets
from datetime import datetime
from html import escape
from io import BytesIO

import qrcode
from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand, BotCommandScopeChat, BufferedInputFile, CallbackQuery, FSInputFile,
    InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo,
)

from .config import ROOT

PAGE = 7
GUEST_COMMANDS = [
    BotCommand(command="menu", description="Главное меню"),
    BotCommand(command="id", description="Мой Telegram ID"),
    BotCommand(command="privacy", description="Как используются данные"),
    BotCommand(command="delete_me", description="Удалить профиль"),
    BotCommand(command="cancel", description="Прервать заполнение"),
]
router = Router()
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


class Registration(StatesGroup):
    consent = State()
    name = State()
    nickname = State()


class DoorForm(StatesGroup):
    code = State()


class EventForm(StatesGroup):
    value = State()
    confirm = State()


EVENT_FIELDS = (
    ("name", "Как называется вечеринка?"),
    ("starts_at", "Когда начало? Введи ДД.ММ.ГГГГ ЧЧ:ММ."),
    ("description", "Расскажи о вечеринке. До 700 символов."),
    ("lineup", "Кто играет? До 250 символов. Если лайнап пока неизвестен, введи «−»."),
    ("photo", "Пришли обложку как фото или нажми «Пропустить фото»."),
    ("price", "Сколько стоит вход в рублях? Введи 0 для бесплатного входа."),
    ("capacity", "Сколько QR-билетов можно выдать? Введи число от 1 до 100 000."),
)


def button(text, data):
    return InlineKeyboardButton(text=text[:60], callback_data=data)


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_row():
    return [button("← Главное меню", "home")]


def date_label(value, config):
    return value.astimezone(config.timezone).strftime("%d.%m.%Y · %H:%M")


def valid_id(value):
    return bool(re.fullmatch(r"[1-9][0-9]{0,18}", value)) and int(value) < 2**63


def price_label(price):
    return f"{price:,} ₽ на входе".replace(",", " ") if price else "Бесплатный вход"


def paging(prefix, page, more):
    buttons = []
    if page:
        buttons.append(button("← Назад", f"{prefix}:{page - 1}"))
    if more:
        buttons.append(button("Дальше →", f"{prefix}:{page + 1}"))
    return [buttons] if buttons else []


async def refresh_commands(message, uid, repo, config):
    commands = list(GUEST_COMMANDS)
    if await repo.clubs(uid):
        commands.append(BotCommand(command="door", description="Сканер на входе"))
    if await repo.clubs(uid, manager=True):
        commands.extend([
            BotCommand(command="staff", description="Назначить сотрудника клуба"),
            BotCommand(command="club_address", description="Изменить адрес клуба"),
        ])
    if uid in config.admin_ids:
        commands.extend([
            BotCommand(command="admin", description="Управление проектом"),
            BotCommand(command="club_add", description="Подключить клуб"),
        ])
    scope = BotCommandScopeChat(chat_id=uid)
    if commands == GUEST_COMMANDS:
        await message.bot.delete_my_commands(scope=scope)
    else:
        await message.bot.set_my_commands(commands, scope=scope)


async def show_home(message, uid, repo, config):
    rows = [
        [button("🪩 Афиша", "agenda:0:0"), button("🎟 Мои билеты", "tickets:0")],
        [button("👤 Профиль", "profile:0"), button("📊 Рейтинг клубов", "ranking:0")],
    ]
    clubs = await repo.clubs(uid)
    if clubs:
        rows.append([button("📷 Сканер на входе", "door")])
    if await repo.clubs(uid, manager=True):
        rows.append([button("Управление клубами", "clubs:0")])
    if uid in config.admin_ids:
        rows.append([button("Админ проекта", "project")])
    await message.answer("🟠 <b>КРУГ</b>\nАфиша вечеринок, QR-билеты и твои визиты.",
                         reply_markup=keyboard(rows))


async def show_consent(message, state, config):
    await state.set_state(Registration.consent)
    await message.answer(
        "Чтобы получить билет и сохранять визиты, создай профиль.\n\n"
        f"{escape(config.privacy_text)}",
        reply_markup=keyboard([
            [button("Согласен, создать профиль", "consent:yes")],
            [button("Смотреть афишу без профиля", "consent:no")],
        ]),
    )


async def require_guest(message, uid, state, repo, config):
    guest = await repo.guest(uid)
    if not guest or guest["consent_version"] != config.privacy_version:
        await show_consent(message, state, config)
        return None
    return guest


@router.message(Command("id"))
async def show_id(message):
    await message.answer(f"Твой Telegram ID: <code>{message.from_user.id}</code>")


@router.message(CommandStart())
async def start(message, state, repo, config):
    await state.clear()
    uid = message.from_user.id
    await refresh_commands(message, uid, repo, config)
    if not await repo.guest(uid):
        avatar = ROOT / "static" / "krug-peach.png"
        if avatar.is_file():
            await message.answer_photo(FSInputFile(avatar), caption="<b>КРУГ</b>")
    if await require_guest(message, uid, state, repo, config):
        await show_home(message, uid, repo, config)


@router.message(Command("menu", "cancel"))
async def command_menu(message, state, repo, config):
    await state.clear()
    await refresh_commands(message, message.from_user.id, repo, config)
    await show_home(message, message.from_user.id, repo, config)


@router.callback_query(F.data == "home")
async def home(call, state, repo, config):
    await call.answer()
    await state.clear()
    await show_home(call.message, call.from_user.id, repo, config)


@router.message(Command("privacy"))
async def privacy(message, config):
    await message.answer(escape(config.privacy_text))


@router.message(Command("delete_me"))
async def delete_prompt(message, state, repo):
    await state.clear()
    if not await repo.guest(message.from_user.id):
        await message.answer("Профиль ещё не создан.")
        return
    await message.answer(
        "Удалить профиль, билеты и историю визитов?",
        reply_markup=keyboard([[button("Удалить профиль и визиты", "delete:yes")], menu_row()]),
    )


@router.callback_query(F.data == "delete:yes")
async def delete_profile(call, state, repo):
    await call.answer()
    await state.clear()
    await repo.delete_guest(call.from_user.id)
    await call.message.edit_text("Профиль, билеты и история удалены.")


@router.callback_query(F.data == "consent:yes", StateFilter(Registration.consent))
async def accept(call, state):
    await call.answer()
    await state.set_state(Registration.name)
    await call.message.edit_reply_markup()
    await call.message.answer("Как тебя зовут? Это имя увидит сотрудник на входе.")


@router.callback_query(F.data == "consent:no")
async def decline(call, state, repo, config):
    await call.answer()
    await state.clear()
    await show_home(call.message, call.from_user.id, repo, config)


@router.message(StateFilter(Registration.name))
async def register_name(message, state):
    value = (message.text or "").strip()
    if not 1 <= len(value) <= 48 or not value.isprintable():
        await message.answer("Напиши имя текстом, до 48 символов.")
        return
    await state.update_data(name=value)
    await state.set_state(Registration.nickname)
    await message.answer("Введи ник для рейтинга. Напиши «−», чтобы использовать имя.")


@router.message(StateFilter(Registration.nickname))
async def register_nick(message, state, repo, config):
    value = (message.text or "").strip()
    if not 1 <= len(value) <= 32 or not value.isprintable():
        await message.answer("Напиши ник текстом, до 32 символов.")
        return
    data = await state.get_data()
    await repo.register(message.from_user.id, data["name"],
                        data["name"][:32] if value in ("-", "−", "—") else value, config.privacy_version)
    await state.clear()
    await message.answer("Профиль готов.")
    if data.get("book_event"):
        await issue_ticket(message, repo, config, message.from_user.id, data["book_event"])
    await show_home(message, message.from_user.id, repo, config)


@router.callback_query(F.data.regexp(r"^agenda:\d+:\d+$"))
async def agenda(call, state, repo, config):
    await call.answer()
    await state.clear()
    _, club, page = call.data.split(":")
    club, page = int(club), int(page)
    events = await repo.agenda(club or None, page * PAGE, PAGE + 1)
    rows = [[button("Фильтр по клубу", "filter:0")]]
    if club:
        rows.append([button("Все клубы", "agenda:0:0")])
    for event in events[:PAGE]:
        rows.append([button(f'{date_label(event["starts_at"], config)[:12]} · {event["name"]}', f'event:{event["id"]}')])
    rows.extend(paging(f"agenda:{club}", page, len(events) > PAGE))
    rows.append(menu_row())
    await call.message.answer("🪩 <b>Афиша</b>" if events else "В этой афише пока нет ближайших вечеринок.",
                              reply_markup=keyboard(rows))


@router.callback_query(F.data.regexp(r"^filter:\d+$"))
async def filters(call, repo):
    await call.answer()
    page = int(call.data.split(":")[1])
    clubs = await repo.clubs()
    rows = [[button(c["name"], f'agenda:{c["id"]}:0')] for c in clubs[page * PAGE:(page + 1) * PAGE]]
    rows.extend(paging("filter", page, len(clubs) > (page + 1) * PAGE))
    rows.append([button("Все клубы", "agenda:0:0")])
    await call.message.answer("Выбери клуб", reply_markup=keyboard(rows))


def event_summary(event, config):
    where = f'{event["club"]} · {event["address"]}' if event["address"] else event["club"]
    return (
        f'<b>{escape(event["name"])}</b>\n📍 {escape(where)}\n'
        f'🕒 {date_label(event["starts_at"], config)} ({config.timezone.key})\n'
        f'🎟 {price_label(event["price"])}\n\n{escape(event["description"])}\n\n'
        f'<b>Лайнап</b>\n{escape(event["lineup"])}'
    )


@router.callback_query(F.data.regexp(r"^event:\d+$"))
async def event_card(call, repo, config):
    await call.answer()
    event = await repo.event(int(call.data.split(":")[1]))
    if not event:
        await call.message.answer("Вечеринка не найдена.")
        return
    text = event_summary(event, config)
    rows = []
    if event["canceled"]:
        text += "\n\nВечеринка отменена."
    else:
        text += f'\n\nМест осталось: {max(event["capacity"] - event["issued"], 0)}.'
        rows.append([button("Иду · получить QR", f'book:{event["id"]}')])
    rows.append([button("← Афиша", f'agenda:{event["club_id"]}:0')])
    if event["photo"]:
        await call.message.answer_photo(event["photo"])
    await call.message.answer(text, reply_markup=keyboard(rows))


async def send_qr(message, ticket, config):
    status = ("Отменён" if ticket["canceled"] else "Использован" if ticket["used"]
              else "Истёк" if ticket["expired"] else "Действует")
    text = (f'<b>{escape(ticket["name"])}</b>\n{escape(ticket["club"])} · '
            f'{date_label(ticket["starts_at"], config)}\n{status}')
    if status != "Действует":
        await message.answer(text)
        return
    image = BytesIO()
    qrcode.make(ticket["code"], box_size=14, border=4).save(image, format="PNG")
    await message.answer_photo(
        BufferedInputFile(image.getvalue(), filename="krug-ticket.png"),
        caption=f'{text}\n\nПокажи QR на входе.\nКод: <code>{ticket["code"]}</code>',
        protect_content=True,
        reply_markup=keyboard([[button("Мои билеты", "tickets:0")]]),
    )


@router.callback_query(F.data.regexp(r"^book:\d+$"))
async def book(call, state, repo, config):
    await call.answer()
    uid = call.from_user.id
    if not await require_guest(call.message, uid, state, repo, config):
        await state.update_data(book_event=int(call.data.split(":")[1]))
        return
    await issue_ticket(call.message, repo, config, uid, int(call.data.split(":")[1]))


async def issue_ticket(message, repo, config, uid, event_id):
    result, _ = await repo.issue(uid, event_id, config.privacy_version)
    if result == "ok":
        ticket = await repo.ticket(uid, event_id)
        if ticket:
            await send_qr(message, ticket, config)
            return
    await message.answer({
        "closed": "Выдача билетов закрыта.", "full": "Все места уже заняты.",
        "guest": "Сначала создай профиль через /start.",
    }.get(result, "Билет не найден."))


@router.callback_query(F.data.regexp(r"^tickets:\d+$"))
async def tickets(call, state, repo, config):
    await call.answer()
    uid = call.from_user.id
    if not await require_guest(call.message, uid, state, repo, config):
        return
    page = int(call.data.split(":")[1])
    items = await repo.tickets(uid, page * PAGE, PAGE + 1)
    rows = [[button(f'{date_label(e["starts_at"], config)[:12]} · {e["name"]}', f'ticket:{e["id"]}')]
            for e in items[:PAGE]]
    rows.extend(paging("tickets", page, len(items) > PAGE))
    rows.append(menu_row())
    await call.message.answer("🎟 <b>Мои билеты</b>" if items else "У тебя пока нет билетов.",
                              reply_markup=keyboard(rows))


@router.callback_query(F.data.regexp(r"^ticket:\d+$"))
async def ticket(call, state, repo, config):
    await call.answer()
    uid = call.from_user.id
    if not await require_guest(call.message, uid, state, repo, config):
        return
    found = await repo.ticket(uid, int(call.data.split(":")[1]))
    if found:
        await send_qr(call.message, found, config)
    else:
        await call.message.answer("Билет не найден.")


@router.callback_query(F.data.regexp(r"^profile:\d+$"))
async def profile(call, state, repo, config):
    await call.answer()
    uid = call.from_user.id
    guest = await require_guest(call.message, uid, state, repo, config)
    if not guest:
        return
    ranks = await repo.guest_ranks(uid)
    total = sum(row["visits"] for row in ranks)
    status = "Завсегдатай" if total >= 5 else "В КРУГЕ" if total else "Новичок"
    text = [f'<b>{escape(guest["name"])}</b> · {escape(guest["nickname"])}',
            f"Статус: {status}\nПодтверждённых визитов: {total}"]
    page = int(call.data.split(":")[1])
    text.extend(f'{escape(r["name"])} · место {r["place"]} · визитов {r["visits"]}'
                for r in ranks[page * PAGE:(page + 1) * PAGE])
    nav = paging("profile", page, len(ranks) > (page + 1) * PAGE)
    await call.message.answer("\n\n".join(text), reply_markup=keyboard([*nav, menu_row()]))


@router.callback_query(F.data.regexp(r"^ranking:\d+$"))
async def club_ranking(call, repo):
    await call.answer()
    page = int(call.data.split(":")[1])
    rows = await repo.club_ranks()
    text = ["<b>Рейтинг клубов</b>\nДоля гостей, подтвердивших хотя бы два визита."]
    for place, club in enumerate(rows[page * PAGE:(page + 1) * PAGE], start=page * PAGE + 1):
        name = escape(club["name"])
        if club["guests"]:
            score = 100 * club["returned"] / club["guests"]
            text.append(f'{place}. {name} · {score:.1f}% ({club["returned"]} из {club["guests"]})')
        else:
            text.append(f"{name} · пока нет визитов")
    nav = paging("ranking", page, len(rows) > (page + 1) * PAGE)
    await call.message.answer("\n\n".join(text), reply_markup=keyboard([*nav, menu_row()]))


async def send_door(message, uid, repo, config):
    if not await repo.clubs(uid):
        await message.answer("Сканер доступен сотрудникам клуба.")
        return
    events = await repo.scan_events(uid)
    rows = []
    for e in events:
        label = f'{date_label(e["starts_at"], config)[:12]} · {e["name"]}'
        if e["ready"] and config.scanner_url:
            rows.append([InlineKeyboardButton(
                text=label[:60], web_app=WebAppInfo(url=f'{config.scanner_url}/scan/{e["id"]}'),
            )])
        elif e["ready"]:
            rows.append([button(label, f'door:manual:{e["id"]}')])
        else:
            rows.append([button(label, "door:early")])
    text = ("📷 <b>Сканер на входе</b>\nВыбери вечеринку. Вход открывается за 2 часа до начала. "
            "Если камера не включилась, открой сканер в Telegram на телефоне или введи код вручную.")
    if not events:
        text = "У твоих клубов пока нет ближайших вечеринок."
    elif not config.scanner_url:
        text = ("<b>Проверка на входе</b>\nВыбери вечеринку и введи код под QR-билетом. "
                "Камера появится после подключения HTTPS-адреса.")
    rows.append(menu_row())
    await message.answer(text, reply_markup=keyboard(rows))


@router.message(Command("door"))
async def door_command(message, repo, config):
    await send_door(message, message.from_user.id, repo, config)


@router.callback_query(F.data == "door")
async def door(call, repo, config):
    await call.answer()
    await send_door(call.message, call.from_user.id, repo, config)


@router.callback_query(F.data.regexp(r"^door:manual:\d+$"))
async def manual_event(call, state, repo):
    event_id = int(call.data.rsplit(":", 1)[-1])
    event = await repo.event(event_id)
    if not event or not await repo.can_access(repo.pool, call.from_user.id, event["club_id"]):
        await call.answer("Событие недоступно.", show_alert=True)
        return
    await call.answer()
    await state.set_data({"scan_event": event_id})
    await state.set_state(DoorForm.code)
    await call.message.answer(f'<b>{escape(event["name"])}</b>\nПришли код под QR-билетом. Для выхода отправь /menu.')


@router.message(StateFilter(DoorForm.code))
async def manual_scan(message, state, repo):
    data = await state.get_data()
    code = (message.text or "").strip()
    result = await repo.scan(message.from_user.id, data["scan_event"], code)
    responses = {
        "ok": "✅ Проходи",
        "used": "Билет уже использован",
        "wrong_event": "Билет на другую вечеринку",
        "invalid": "Билет не найден",
        "closed": "Проверка для этой вечеринки закрыта",
        "forbidden": "У тебя нет доступа к этой вечеринке",
    }
    text = responses[result["status"]]
    if "name" in result:
        text += f'\n{escape(result["name"])} · визитов в клуб: {result["visits"]}'
    if result["status"] in {"closed", "forbidden"}:
        await state.clear()
    await message.answer(text)


@router.callback_query(F.data == "door:early")
async def early(call):
    await call.answer("Сканер откроется за 2 часа до начала.", show_alert=True)


async def project_menu(message, uid, repo, config):
    if uid not in config.admin_ids:
        await message.answer("Этот раздел доступен администраторам проекта.")
        return
    overview = await repo.overview()
    await message.answer(
        "<b>Админ проекта</b>\n"
        f'Клубов: {overview["clubs"]} · гостей: {overview["guests"]}\n'
        f'Событий: {overview["events"]} · билетов: {overview["tickets"]} · визитов: {overview["visits"]}\n\n'
        "Подключить клуб: <code>/club_add Название | Адрес</code>\n"
        "В управлении клубами можно менять адрес, публиковать события и назначать админов.",
        reply_markup=keyboard([[button("Управление клубами", "clubs:0")], menu_row()]),
    )


@router.message(Command("admin"))
async def admin_command(message, state, repo, config):
    await state.clear()
    await project_menu(message, message.from_user.id, repo, config)


@router.callback_query(F.data == "project")
async def project(call, state, repo, config):
    await call.answer()
    await state.clear()
    await project_menu(call.message, call.from_user.id, repo, config)


@router.message(Command("club_add"))
async def add_club(message, command, repo, config):
    if message.from_user.id not in config.admin_ids:
        await message.answer("Команда доступна администраторам проекта.")
        return
    values = [value.strip() for value in (command.args or "").split("|", 1)]
    if len(values) != 2 or not (1 <= len(values[0]) <= 70 and 1 <= len(values[1]) <= 160):
        await message.answer("Формат: <code>/club_add Название | Адрес</code>.")
        return
    club_id = await repo.add_club(*values)
    if club_id:
        await message.answer(
            f'Клуб «{escape(values[0])}» добавлен.',
            reply_markup=keyboard([[button("Открыть клуб", f"manage:{club_id}")]]),
        )
    else:
        await message.answer("Клуб с таким названием уже есть.")


@router.message(Command("club_address"))
async def change_address(message, command, repo):
    args = (command.args or "").split(maxsplit=1)
    if len(args) != 2 or not valid_id(args[0]) or len(args[1]) > 160:
        await message.answer("Формат: <code>/club_address ID_клуба Новый адрес</code>.")
        return
    result = await repo.update_address(message.from_user.id, int(args[0]), args[1].strip())
    await message.answer("Адрес сохранён." if result else "Клуб недоступен.")


@router.callback_query(F.data.regexp(r"^clubs:\d+$"))
async def manage_clubs(call, repo, state):
    await call.answer()
    await state.clear()
    page = int(call.data.split(":")[1])
    clubs = await repo.clubs(call.from_user.id, manager=True)
    if not clubs:
        await call.message.answer("У тебя нет клубов для управления.")
        return
    rows = [[button(c["name"], f'manage:{c["id"]}')]
            for c in clubs[page * PAGE:(page + 1) * PAGE]]
    rows.extend(paging("clubs", page, len(clubs) > (page + 1) * PAGE))
    await call.message.answer("Выбери клуб", reply_markup=keyboard([*rows, menu_row()]))


@router.callback_query(F.data.regexp(r"^manage:\d+$"))
async def manage(call, repo, state):
    await call.answer()
    await state.clear()
    club_id = int(call.data.split(":")[1])
    club = next((club for club in await repo.clubs(call.from_user.id, manager=True) if club["id"] == club_id), None)
    if not club:
        await call.message.answer("Клуб недоступен.")
        return
    await call.message.answer(
        f'<b>{escape(club["name"])}</b> · клуб №{club_id}\n'
        f'Адрес: {escape(club["address"]) or "пока не указан"}\n'
        f'<code>/club_address {club_id} Новый адрес</code>',
        reply_markup=keyboard([
            [button("Добавить вечеринку", f"new:{club_id}")],
            [button("События и статистика", f"stats:{club_id}:0")],
            [button("Топ гостей", f"top:{club_id}"), button("Команда", f"team:{club_id}:0")],
            [button("← Клубы", "clubs:0")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^team:\d+:\d+$"))
async def team(call, repo, config):
    await call.answer()
    _, club, page = call.data.split(":")
    club, page = int(club), int(page)
    if not await repo.can_access(repo.pool, call.from_user.id, club, manager=True):
        await call.message.answer("Клуб недоступен.")
        return
    roles = {"door": "На входе", "manager": "Админ клуба"}
    people = await repo.staff_for(club)
    text = ["<b>Команда клуба</b>"]
    text.extend(f'{roles[p["role"]]} · {escape(p["name"] or "Без профиля")} · <code>{p["user_id"]}</code>'
                for p in people[page * PAGE:(page + 1) * PAGE])
    text.append(
        f"Попроси сотрудника прислать свой Telegram ID командой /id.\n"
        f"Назначить на вход: <code>/staff {club} ID door</code>\n"
        f"Снять роль: <code>/staff {club} ID remove</code>",
    )
    if call.from_user.id in config.admin_ids:
        text.append(f"Назначить админа клуба: <code>/staff {club} ID manager</code>")
    rows = paging(f"team:{club}", page, len(people) > (page + 1) * PAGE)
    rows.append([button("← Клуб", f"manage:{club}")])
    await call.message.answer("\n\n".join(text), reply_markup=keyboard(rows))


@router.message(Command("staff"))
async def assign_staff(message, command, repo):
    args = (command.args or "").split()
    if (len(args) != 3 or not all(valid_id(x) for x in args[:2])
            or args[-1] not in {"door", "manager", "remove"}):
        await message.answer("Формат: <code>/staff ID_клуба ID_сотрудника door|manager|remove</code>.")
        return
    result = await repo.set_staff(message.from_user.id, int(args[0]), int(args[1]), args[2])
    await message.answer("Роль обновлена." if result else "Нет прав для этого изменения или роль уже снята.")


@router.callback_query(F.data.regexp(r"^new:\d+$"))
async def new_event(call, state, repo):
    await call.answer()
    club = int(call.data.split(":")[1])
    if not await repo.can_access(repo.pool, call.from_user.id, club, manager=True):
        await call.message.answer("Клуб недоступен.")
        return
    await state.set_data({"club": club, "step": 0, "fields": {}, "nonce": secrets.token_hex(8)})
    await state.set_state(EventForm.value)
    await call.message.answer(EVENT_FIELDS[0][1] + "\n\nОтменить заполнение: /cancel.")


async def next_event_step(message, state, data, value, config):
    step = data["step"]
    data["fields"][EVENT_FIELDS[step][0]] = value
    step += 1
    data["step"] = step
    await state.set_data(data)
    if step < len(EVENT_FIELDS):
        opts = keyboard([[button("Пропустить фото", "eventform:skip")]]) if EVENT_FIELDS[step][0] == "photo" else None
        await message.answer(EVENT_FIELDS[step][1], reply_markup=opts)
        return
    await state.set_state(EventForm.confirm)
    fields = data["fields"]
    when = date_label(datetime.fromisoformat(fields["starts_at"]), config)
    text = (f'<b>Проверка перед публикацией</b>\n{escape(fields["name"])}\n'
            f'{when} ({config.timezone.key})\n{price_label(fields["price"])} · мест: {fields["capacity"]}\n\n'
            f'{escape(fields["description"])}\n\nЛайнап: {escape(fields["lineup"])}')
    if fields["photo"]:
        await message.answer_photo(fields["photo"])
    await message.answer(text, reply_markup=keyboard([
        [button("Опубликовать", f'eventform:save:{data["nonce"]}')], [button("Отмена", f'manage:{data["club"]}')],
    ]))


@router.callback_query(F.data == "eventform:skip", StateFilter(EventForm.value))
async def skip_photo(call, state, config):
    await call.answer()
    data = await state.get_data()
    if EVENT_FIELDS[data["step"]][0] == "photo":
        await call.message.edit_reply_markup()
        await next_event_step(call.message, state, data, None, config)


@router.message(StateFilter(EventForm.value))
async def event_value(message, state, config):
    data = await state.get_data()
    field, prompt = EVENT_FIELDS[data["step"]]
    value = (message.text or "").strip()
    try:
        if field in {"name", "description", "lineup"}:
            limit = {"name": 80, "description": 700, "lineup": 250}[field]
            if not 1 <= len(value) <= limit or (field == "name" and not value.isprintable()):
                raise ValueError
            if field == "lineup" and value in ("−", "-", "—"):
                value = "Будет объявлен"
        elif field == "photo":
            if not message.photo:
                raise ValueError
            value = message.photo[-1].file_id
        elif field == "starts_at":
            value = datetime.strptime(value, "%d.%m.%Y %H:%M").replace(tzinfo=config.timezone)
            if value <= datetime.now(config.timezone):
                raise ValueError("Укажи будущую дату.")
            value = value.isoformat()
        elif field in {"price", "capacity"}:
            if not re.fullmatch(r"[0-9]{1,6}", value):
                raise ValueError
            value = int(value)
            if not (0 <= value <= 999999 if field == "price" else 1 <= value <= 100000):
                raise ValueError
    except ValueError:
        await message.answer(prompt + (" Подойдёт только будущая дата." if field == "starts_at" else ""))
        return
    await next_event_step(message, state, data, value, config)


@router.callback_query(F.data.startswith("eventform:save:"), StateFilter(EventForm.confirm))
async def save_event(call, state, repo):
    data = await state.get_data()
    if call.data.rsplit(":", 1)[-1] != data["nonce"]:
        await call.answer("Это подтверждение устарело.", show_alert=True)
        return
    await call.answer()
    fields = dict(data["fields"])
    fields["starts_at"] = datetime.fromisoformat(fields["starts_at"])
    if fields["starts_at"] <= datetime.now(fields["starts_at"].tzinfo):
        await state.clear()
        await call.message.answer("Время начала уже прошло. Создай событие с новой датой.")
        return
    event_id = await repo.add_event(call.from_user.id, data["club"], fields)
    await state.clear()
    await call.message.edit_reply_markup()
    if event_id:
        await call.message.answer("Вечеринка опубликована.",
                                  reply_markup=keyboard([[button("Открыть карточку", f"event:{event_id}")]]))
    else:
        await call.message.answer("Клуб недоступен.")


@router.callback_query(F.data.regexp(r"^stats:\d+:\d+$"))
async def event_stats(call, repo, config):
    await call.answer()
    _, club, page = call.data.split(":")
    club, page = int(club), int(page)
    if not await repo.can_access(repo.pool, call.from_user.id, club, manager=True):
        await call.message.answer("Клуб недоступен.")
        return
    events = await repo.club_events(club, page * PAGE, PAGE + 1)
    text = ["<b>События клуба</b>"]
    rows = []
    for e in events[:PAGE]:
        canceled = " · отменено" if e["canceled"] else ""
        text.append(f'<b>{escape(e["name"])}</b> · {date_label(e["starts_at"], config)}{canceled}\n'
                    f'Билетов {e["tickets"]}/{e["capacity"]} · визитов {e["visits"]}')
        if not e["canceled"] and e["starts_at"] >= datetime.now(config.timezone):
            rows.append([button(f'Отменить · {e["name"]}', f'cancel-event:{e["id"]}')])
    if not events:
        text.append("Пока нет событий.")
    rows.extend(paging(f"stats:{club}", page, len(events) > PAGE))
    rows.append([button("← Клуб", f"manage:{club}")])
    await call.message.answer("\n\n".join(text), reply_markup=keyboard(rows))


@router.callback_query(F.data.regexp(r"^cancel-event:\d+$"))
async def cancel_event_confirm(call, repo):
    await call.answer()
    event_id = int(call.data.split(":")[1])
    event = await repo.event(event_id)
    if not event or not await repo.can_access(repo.pool, call.from_user.id, event["club_id"], manager=True):
        await call.message.answer("Событие недоступно.")
        return
    await call.message.answer(
        f'Отменить «{escape(event["name"])}»? QR-билеты перестанут действовать.',
        reply_markup=keyboard([
            [button("Да, отменить", f"cancel-yes:{event_id}")],
            [button("← Назад", f'stats:{event["club_id"]}:0')],
        ]),
    )


@router.callback_query(F.data.regexp(r"^cancel-yes:\d+$"))
async def cancel_event(call, repo):
    await call.answer()
    result = await repo.cancel_event(call.from_user.id, int(call.data.split(":")[1]))
    await call.message.edit_text("Вечеринка отменена." if result else "Вечеринка уже отменена или недоступна.")


@router.callback_query(F.data.regexp(r"^top:\d+$"))
async def top(call, repo):
    await call.answer()
    club = int(call.data.split(":")[1])
    if not await repo.can_access(repo.pool, call.from_user.id, club, manager=True):
        await call.message.answer("Клуб недоступен.")
        return
    guests = await repo.top_guests(club)
    lines = ["<b>Топ гостей клуба</b>"]
    lines.extend(f'{r["place"]}. {escape(r["nickname"])} · визитов {r["visits"]} · баллов {r["points"]}'
                 for r in guests)
    if not guests:
        lines.append("Пока нет подтверждённых визитов.")
    await call.message.answer("\n\n".join(lines),
                              reply_markup=keyboard([[button("← Клуб", f"manage:{club}")]]))


@router.callback_query()
async def stale_button(call):
    await call.answer("Кнопка устарела. Открой меню командой /menu.", show_alert=True)
