
import os
import re
import json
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

# ======================
# DATABASE
# ======================

if not os.path.exists(USERS_FILE):
    with open(USERS_FILE, "w") as f:
        json.dump({}, f)

def load_users():
    try:
        with open(USERS_FILE, "r") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}

def save_users(data):
    temp = USERS_FILE + ".tmp"

    with open(temp, "w") as f:
        json.dump(data, f, indent=4)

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
            print("Telegram error:", result)
            return False

        return result.get("result", True)

    except requests.RequestException as e:
        print("Request error:", e)
        return False

def send_message(chat_id, text, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "text": text
    }

    if reply_markup:
        payload["reply_markup"] = reply_markup

    return telegram_request("sendMessage", payload)

def send_photo(chat_id, file_id, caption=None):
    payload = {
        "chat_id": chat_id,
        "photo": file_id
    }

    if caption:
        payload["caption"] = caption

    return telegram_request("sendPhoto", payload)

def send_video(chat_id, file_id, caption=None):
    payload = {
        "chat_id": chat_id,
        "video": file_id
    }

    if caption:
        payload["caption"] = caption

    return telegram_request("sendVideo", payload)

def send_document(chat_id, file_id, caption=None):
    payload = {
        "chat_id": chat_id,
        "document": file_id
    }

    if caption:
        payload["caption"] = caption

    return telegram_request("sendDocument", payload)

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
            if not isinstance(info, dict):
                continue

            saved_username = (
                info.get("username") or ""
            ).lower()

            if saved_username == username:
                return uid

    else:
        phone = normalize_phone(target)

        if not phone:
            return None

        for uid, info in users.items():
            if not isinstance(info, dict):
                continue

            saved_phone = normalize_phone(
                info.get("phone", "")
            )

            if saved_phone and saved_phone == phone:
                return uid

    return None

def save_customer(msg, users):
    user = msg.get("from", {})

    if not user.get("id"):
        return

    if user["id"] == ADMIN_ID:
        return

    if msg.get("chat", {}).get("type") != "private":
        return

    uid = str(user["id"])

    if uid not in users:
        users[uid] = {}

    users[uid]["chat_id"] = msg["chat"]["id"]

    if user.get("username"):
        users[uid]["username"] = user["username"].lower()

    contact = msg.get("contact")

    if contact and contact.get("user_id") == user["id"]:
        users[uid]["phone"] = contact.get("phone_number", "")

    save_users(users)

# ======================
# ADMIN TEXT MESSAGE
# ======================

def admin_send_text(admin_chat, command, users):
    parts = command.split(maxsplit=2)

    if len(parts) < 3:
        send_message(
            admin_chat,
            "Usage:\n/send @username Your message\n"
            "/send 0123456789 Your message"
        )
        return

    target = parts[1]
    message = parts[2]

    customer_id = find_customer(target, users)

    if not customer_id:
        send_message(admin_chat, "❌ Customer not found.")
        return

    customer_chat = users[customer_id].get("chat_id")

    if not customer_chat:
        send_message(admin_chat, "❌ Chat ID not found.")
        return

    if send_message(customer_chat, message):
        send_message(admin_chat, "✅ Message sent!")
    else:
        send_message(admin_chat, "❌ Failed to send message.")

# ======================
# ADMIN MEDIA
# ======================

def admin_prepare_media(admin_chat, command, users):
    parts = command.split(maxsplit=2)

    if len(parts) < 2:
        send_message(
            admin_chat,
            "Usage:\n"
            "/sendphoto @username\n"
            "/sendvideo @username\n"
            "/senddocument @username"
        )
        return

    media_type = parts[0][1:].lower()
    target = parts[1]
    caption = parts[2] if len(parts) > 2 else ""

    customer_id = find_customer(target, users)

    if not customer_id:
        send_message(admin_chat, "❌ Customer not found.")
        return

    users.setdefault("_meta", {})
    users["_meta"].setdefault("pending_media", {})

    users["_meta"]["pending_media"][str(ADMIN_ID)] = {
        "customer_id": customer_id,
        "media_type": media_type,
        "caption": caption
    }

    save_users(users)

    send_message(
        admin_chat,
        f"✅ Customer selected.\n"
        f"Now send your {media_type.replace('send', '')}.\n"
        f"Use /cancel to cancel."
    )

def admin_process_media(admin_chat, msg, users):
    pending = users.get("_meta", {}).get(
        "pending_media", {}
    )

    task = pending.get(str(ADMIN_ID))

    if not task:
        return False

    media_type = task["media_type"]
    customer_id = task["customer_id"]

    customer_chat = users.get(
        customer_id, {}
    ).get("chat_id")

    if not customer_chat:
        pending.pop(str(ADMIN_ID), None)
        save_users(users)
        send_message(admin_chat, "❌ Customer not found.")
        return True

    file_id = None

    if media_type == "sendphoto" and msg.get("photo"):
        file_id = msg["photo"][-1]["file_id"]

    elif media_type == "sendvideo" and msg.get("video"):
        file_id = msg["video"]["file_id"]

    elif media_type == "senddocument" and msg.get("document"):
        file_id = msg["document"]["file_id"]

    if not file_id:
        send_message(
            admin_chat,
            "⚠️ Please send the correct file type."
        )
        return True

    caption = msg.get("caption") or task.get("caption") or ""

    if media_type == "sendphoto":
        result = send_photo(customer_chat, file_id, caption)

    elif media_type == "sendvideo":
        result = send_video(customer_chat, file_id, caption)

    else:
        result = send_document(customer_chat, file_id, caption)

    pending.pop(str(ADMIN_ID), None)
    save_users(users)

    if result:
        send_message(admin_chat, "✅ Media sent successfully!")
    else:
        send_message(admin_chat, "❌ Media delivery failed.")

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
        return "OK"

    users = load_users()

    # Duplicate protection
    update_id = data.get("update_id")

    if update_id is not None:
        users.setdefault("_meta", {})
        seen = users["_meta"].setdefault("seen_updates", [])

        if update_id in seen:
            return "OK"

        seen.append(update_id)
        users["_meta"]["seen_updates"] = seen[-200:]

        save_users(users)

    # Register customers
    if "message" not in data:
        return "OK"

    msg = data["message"]

    user_id = msg["from"]["id"]
    chat_id = msg["chat"]["id"]
    chat_type = msg["chat"]["type"]

    text = msg.get("text", "")
    caption = msg.get("caption", "")

    if "new_chat_members" in msg or "left_chat_member" in msg:
        return "OK"

    save_customer(msg, users)

    # ======================
    # ADMIN COMMANDS
    # ======================

    if user_id == ADMIN_ID and chat_type == "private":

        command = text or caption

        if command.startswith("/send "):
            admin_send_text(chat_id, command, users)
            return "OK"

        if command.startswith((
            "/sendphoto",
            "/sendvideo",
            "/senddocument"
        )):
            admin_prepare_media(chat_id, command, users)
            return "OK"

        if command == "/cancel":
            pending = users.get("_meta", {}).get(
                "pending_media", {}
            )

            pending.pop(str(ADMIN_ID), None)
            save_users(users)

            send_message(chat_id, "✅ Cancelled.")
            return "OK"

        if admin_process_media(chat_id, msg, users):
            return "OK"

    # ======================
    # START
    # ======================

    if text == "/start":
        send_message(
            chat_id,
            "🇰🇭 Welcome!\n\n"
            "This is a private messaging bot.\n"
            "You can share your contact using /share_contact."
        )
        return "OK"

    # ======================
    # SHARE CONTACT
    # ======================

    if text == "/share_contact":
        keyboard = {
            "keyboard": [
                [
                    {
                        "text": "📱 Share My Phone Number",
                        "request_contact": True
                    }
                ]
            ],
            "resize_keyboard": True,
            "one_time_keyboard": True
        }

        send_message(
            chat_id,
            "Please share your own phone number:",
            reply_markup=keyboard
        )

        return "OK"

    # ======================
    # CONTACT RECEIVED
    # ======================

    if "contact" in msg:
        contact = msg["contact"]

        if contact.get("user_id") == user_id:
            send_message(chat_id, "✅ Contact saved!")
        else:
            send_message(chat_id, "❌ Share your own contact.")

        return "OK"

    return "OK"

# ======================
# RUN
# ======================

if __name__ == "__main__":

    if WEBHOOK_URL:
        telegram_request(
            "setWebhook",
            {"url": f"{WEBHOOK_URL}/webhook"}
        )

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 10000))
    )