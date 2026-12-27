import os
import re
import json
import logging
import requests
from flask import Flask, request

# ======================
# CONFIG
# ======================

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").rstrip("/")

if not TOKEN or not ADMIN_ID:
    raise RuntimeError("BOT_TOKEN and ADMIN_ID are required")

API = f"https://api.telegram.org/bot{TOKEN}"
app = Flask(__name__)
USERS_FILE = "users.json"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ======================
# DATABASE
# ======================

if not os.path.exists(USERS_FILE):
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump({}, f)


def load_users():
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        logger.exception("Could not read users database")
        return {}


def save_users(data):
    temp = USERS_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    os.replace(temp, USERS_FILE)


# ======================
# TELEGRAM API
# ======================

def telegram_request(method, payload):
    try:
        response = requests.post(
            f"{API}/{method}",
            json=payload,
            timeout=30
        )
        response.raise_for_status()
        result = response.json()

        if not result.get("ok"):
            logger.error("Telegram API error for %s: %s", method, result)
            return False

        return result.get("result", True)

    except requests.RequestException:
        logger.exception("Telegram request failed: %s", method)
        return False


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return telegram_request("sendMessage", payload)


def copy_message(to_chat_id, from_chat_id, message_id):
    """Copy almost any Telegram message type without downloading its file."""
    return telegram_request(
        "copyMessage",
        {
            "chat_id": to_chat_id,
            "from_chat_id": from_chat_id,
            "message_id": message_id
        }
    )


# ======================
# CUSTOMER DATABASE
# ======================

def normalize_phone(phone):
    phone = re.sub(r"\D", "", str(phone))
    if phone.startswith("0"):
        phone = "855" + phone[1:]
    return phone


def find_customer(target, users):
    target = target.strip()

    if target.startswith("@"):
        username = target[1:].lower()
        for uid, info in users.items():
            if uid == "_meta" or not isinstance(info, dict):
                continue
            saved_username = (info.get("username") or "").lower()
            if saved_username == username:
                return uid
    else:
        phone = normalize_phone(target)
        if not phone:
            return None

        for uid, info in users.items():
            if uid == "_meta" or not isinstance(info, dict):
                continue
            saved_phone = normalize_phone(info.get("phone", ""))
            if saved_phone and saved_phone == phone:
                return uid

    return None


def save_customer(msg, users):
    user = msg.get("from", {})

    if not user.get("id") or user["id"] == ADMIN_ID:
        return

    if msg.get("chat", {}).get("type") != "private":
        return

    uid = str(user["id"])
    users.setdefault(uid, {})
    users[uid]["chat_id"] = msg["chat"]["id"]

    if user.get("username"):
        users[uid]["username"] = user["username"].lower()

    contact = msg.get("contact")
    if contact and contact.get("user_id") == user["id"]:
        users[uid]["phone"] = contact.get("phone_number", "")

    save_users(users)


# ======================
# ADMIN WORKFLOW
# ======================

def admin_start(admin_chat):
    send_message(
        admin_chat,
        "🇰🇭 សួស្តី Admin!\n\n"
        "សូមជ្រើសរើសអតិថិជនដោយប្រើ៖\n"
        "/send @username\n"
        "ឬ\n"
        "/send 0123456789\n\n"
        "បន្ទាប់ពីជ្រើសរើសរួច អ្នកអាចផ្ញើ Text, Photo, Video, "
        "Document, Audio និងមាតិកាផ្សេងៗបាន។\n\n"
        "ប្រើ /done ដើម្បីបញ្ចប់ និង /cancel ដើម្បីបោះបង់។"
    )


def admin_select_customer(admin_chat, command, users):
    parts = command.split(maxsplit=1)

    if len(parts) != 2 or not parts[1].strip():
        send_message(
            admin_chat,
            "សូមបញ្ចូលលេខទូរស័ព្ទ ឬ Username របស់អតិថិជន។\n\n"
            "ឧទាហរណ៍៖\n"
            "/send @username\n"
            "/send 0123456789"
        )
        return

    target = parts[1].strip()
    customer_id = find_customer(target, users)

    if not customer_id:
        send_message(
            admin_chat,
            "❌ រកមិនឃើញអតិថិជនទេ។\n"
            "សូមពិនិត្យ Username ឬលេខទូរស័ព្ទម្ដងទៀត។\n"
            "ចំណាំ៖ អតិថិជនត្រូវចាប់ផ្ដើមប្រើ Bot និងចែករំលែកលេខទូរស័ព្ទ "
            "ប្រសិនបើអ្នកជ្រើសរើសតាមលេខ។"
        )
        return

    customer_chat = users.get(customer_id, {}).get("chat_id")
    if not customer_chat:
        send_message(admin_chat, "❌ រកមិនឃើញ Chat ID របស់អតិថិជនទេ។")
        return

    users.setdefault("_meta", {})
    users["_meta"].setdefault("pending_send", {})
    users["_meta"]["pending_send"][str(ADMIN_ID)] = {
        "customer_id": customer_id,
        "customer_chat": customer_chat
    }
    save_users(users)

    info = users.get(customer_id, {})
    display_name = (
        "@" + info["username"] if info.get("username")
        else str(info.get("phone") or customer_id)
    )

    send_message(
        admin_chat,
        f"✅ បានជ្រើសរើសអតិថិជន {display_name} រួចហើយ!\n\n"
        "ឥឡូវនេះ សូមផ្ញើមាតិកាដែលអ្នកចង់បញ្ជូន។\n"
        "អ្នកអាចផ្ញើសារច្រើនប្រភេទជាប់ៗគ្នាបាន។\n\n"
        "/done — បញ្ចប់\n"
        "/cancel — បោះបង់"
    )


def admin_cancel(admin_chat, users, message="ការផ្ញើត្រូវបានបោះបង់។"):
    pending = users.get("_meta", {}).get("pending_send", {})
    pending.pop(str(ADMIN_ID), None)
    save_users(users)
    send_message(admin_chat, "✅ " + message)


def admin_process_content(admin_chat, msg, users):
    pending = users.get("_meta", {}).get("pending_send", {})
    task = pending.get(str(ADMIN_ID))

    if not task:
        return False

    # Commands are handled before this function. Do not copy service messages.
    if "message_id" not in msg:
        send_message(admin_chat, "⚠️ មាតិកាប្រភេទនេះមិនអាចបញ្ជូនបានទេ។")
        return True

    customer_chat = task.get("customer_chat")
    if not customer_chat:
        admin_cancel(admin_chat, users, "រកមិនឃើញ Chat ID អតិថិជនទេ។")
        return True

    result = copy_message(
        to_chat_id=customer_chat,
        from_chat_id=admin_chat,
        message_id=msg["message_id"]
    )

    if result:
        send_message(
            admin_chat,
            "✅ បានបញ្ជូនទៅអតិថិជនរួចហើយ!\n"
            "អ្នកអាចផ្ញើមាតិកាបន្ទាប់ ឬប្រើ /done ដើម្បីបញ្ចប់។"
        )
    else:
        send_message(
            admin_chat,
            "❌ មិនអាចបញ្ជូនមាតិកានេះបានទេ។\n"
            "សូមពិនិត្យមើលថាអតិថិជនមិនបាន Block Bot។"
        )

    return True


# ======================
# HOME
# ======================

@app.route("/", methods=["GET"])
def home():
    return "PRIVATE BOT RUNNING"


# ======================
# WEBHOOK
# ======================

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True)
    if not data:
        return "OK", 200

    users = load_users()
    update_id = data.get("update_id")

    # Avoid processing the same Telegram update twice.
    if update_id is not None:
        users.setdefault("_meta", {})
        seen = users["_meta"].setdefault("seen_updates", [])
        if update_id in seen:
            return "OK", 200
        seen.append(update_id)
        users["_meta"]["seen_updates"] = seen[-200:]
        save_users(users)

    if "message" not in data:
        return "OK", 200

    msg = data["message"]
    sender = msg.get("from", {})
    chat = msg.get("chat", {})

    if not sender or not chat:
        return "OK", 200

    user_id = sender.get("id")
    chat_id = chat.get("id")
    chat_type = chat.get("type")
    text = msg.get("text", "")

    if "new_chat_members" in msg or "left_chat_member" in msg:
        return "OK", 200

    # Save customers who contact the bot in a private chat.
    save_customer(msg, users)

    # ======================
    # ADMIN COMMANDS
    # ======================

    if user_id == ADMIN_ID and chat_type == "private":

        is_start_command = bool(text.strip()) and text.strip().split()[0].split("@")[0] == "/start"
        if is_start_command:
            # A fresh start clears any previously selected customer.
            pending = users.get("_meta", {}).get("pending_send", {})
            pending.pop(str(ADMIN_ID), None)
            save_users(users)
            admin_start(chat_id)
            return "OK", 200

        command = text.split()[0].split("@")[0] if text.strip() else ""

        if command == "/send":
            admin_select_customer(chat_id, text, users)
            return "OK", 200

        if command == "/cancel":
            admin_cancel(chat_id, users, "ការផ្ញើត្រូវបានបោះបង់។")
            return "OK", 200

        if command == "/done":
            pending = users.get("_meta", {}).get("pending_send", {})
            if str(ADMIN_ID) in pending:
                admin_cancel(chat_id, users, "បានបញ្ចប់ការផ្ញើទៅអតិថិជន។")
            else:
                send_message(chat_id, "មិនមានការផ្ញើដែលកំពុងដំណើរការទេ។")
            return "OK", 200

        if admin_process_content(chat_id, msg, users):
            return "OK", 200

        if text == "/help":
            admin_start(chat_id)
            return "OK", 200

    # ======================
    # CUSTOMER COMMANDS
    # ======================

    if text and text.split()[0].split("@")[0] == "/start":
        send_message(
            chat_id,
            "🇰🇭 សួស្តី! សូមស្វាគមន៍មកកាន់ Bot របស់យើង។\n"
            "សូមចែករំលែកលេខទូរស័ព្ទរបស់អ្នក ប្រសិនបើអ្នកចង់ឱ្យ Admin "
            "អាចស្វែងរកអ្នកតាមលេខទូរស័ព្ទបាន។"
        )
        return "OK", 200

    if "contact" in msg:
        contact = msg["contact"]
        if contact.get("user_id") == user_id:
            send_message(chat_id, "✅ បានរក្សាទុកលេខទូរស័ព្ទរបស់អ្នកហើយ!")
        else:
            send_message(chat_id, "❌ សូមចែករំលែកលេខទូរស័ព្ទផ្ទាល់ខ្លួនរបស់អ្នក។")
        return "OK", 200

    return "OK", 200


# ======================
# LOCAL RUN
# ======================

if __name__ == "__main__":
    if WEBHOOK_URL:
        webhook_result = telegram_request(
            "setWebhook",
            {"url": f"{WEBHOOK_URL}/webhook"}
        )
        logger.info("Webhook setup result: %s", webhook_result)

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 10000))
    )
