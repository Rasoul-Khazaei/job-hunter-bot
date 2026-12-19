#!/usr/bin/env python3
"""Print the chat id(s) of everyone who has messaged your bot.

1. Open your bot in Telegram and send it any message (e.g. /start).
2. Run:  python get_chat_id.py <BOT_TOKEN>
"""
import sys

import requests

token = sys.argv[1] if len(sys.argv) > 1 else input("Bot token: ").strip()
resp = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20).json()
if not resp.get("ok"):
    sys.exit(f"Telegram error: {resp}")

chats = {}
for upd in resp.get("result", []):
    msg = upd.get("message") or upd.get("channel_post") or upd.get("my_chat_member") or {}
    chat = msg.get("chat") or {}
    if chat.get("id"):
        chats[chat["id"]] = chat.get("title") or chat.get("username") or chat.get("first_name") or ""

if not chats:
    print("No messages yet — send /start to your bot first, then run this again.")
for cid, name in chats.items():
    print(f"chat id: {cid}    ({name})")
