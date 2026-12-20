#!/usr/bin/env python3
"""Print the id of every chat/channel your bot has seen.

For a channel: add the bot as an administrator of the channel, then run
    python get_chat_id.py <BOT_TOKEN>
"""
import sys

import requests

token = sys.argv[1] if len(sys.argv) > 1 else input("Bot token: ").strip()
resp = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                    params={"allowed_updates": '["message","channel_post","my_chat_member"]'}, timeout=20).json()
if not resp.get("ok"):
    sys.exit(f"Telegram error: {resp}")

chats = {}
for upd in resp.get("result", []):
    for key in ("message", "channel_post", "my_chat_member"):
        chat = (upd.get(key) or {}).get("chat") or {}
        if chat.get("id"):
            chats[chat["id"]] = (chat.get("type"), chat.get("title") or chat.get("username") or chat.get("first_name"))

if not chats:
    print("Nothing yet — add the bot to the channel as admin (or message it), then run again.")
for cid, (kind, name) in chats.items():
    print(f"{kind:10} id: {cid}    ({name})")
