"""The agents Master Agent connects to, and how you connect each one with your own account.

kind: web = a web app in the agent's own Chrome; app = a desktop app; messages = an agent you
text, reached through WhatsApp Web or Telegram Web in its own Chrome.
fields: what the agent's settings ask for. steps: shown in its window until it is ready.
"""
from __future__ import annotations

CATALOG: dict[str, dict] = {
    "muse": {
        "name": "Muse", "maker": "Meta", "kind": "web", "driver": "muse", "color": "#0ea5e9",
        "home": "https://muse.ai/", "url_match": "muse.ai", "logo": "muse.ai",
        "steps": [
            "Add Muse. Its window opens on muse.ai.",
            "Enter the mobile number or email of your Meta account and choose Continue.",
            "Enter the code Meta sends you.",
            "Connect the apps you want Muse to use (Gmail, Calendar, Drive) in Muse's own settings.",
            "Muse turns Ready once its message box shows.",
        ],
    },
    "dots": {
        "name": "Dots", "maker": "OpenAI", "kind": "web", "driver": "dots", "color": "#10a37f",
        "home": "https://chatgpt.com/dots/home", "url_match": "chatgpt.com", "logo": "chatgpt.com",
        "steps": [
            "Add Dots. Its window opens on ChatGPT's dot page.",
            "Sign in to ChatGPT with the account that has dots.",
            "If ChatGPT asks, confirm the code it emails or texts you.",
            "Connect the apps you want your dot to use in ChatGPT's settings.",
            "Dots turns Ready once the dot's message box shows.",
        ],
    },
    "geminispark": {
        "name": "Gemini Spark", "maker": "Google", "kind": "web", "driver": "geminispark", "color": "#4285f4",
        "home": "https://gemini.google.com/app", "url_match": "gemini.google.com", "logo": "gemini.google.com",
        "steps": [
            "Add Gemini Spark. Its window opens on Gemini.",
            "Choose Sign in and sign in with your Google account.",
            "Approve the sign-in on your phone if Google asks.",
            "Each task starts in Gemini's Task mode, so Gemini plans the job and carries it out.",
            "Gemini Spark turns Ready once its message box shows.",
        ],
    },
    "grokbot": {
        "name": "Grok Bot", "maker": "xAI", "kind": "app", "driver": "grokbot", "color": "#18181b",
        "url_match": "app.asar", "logo": "grok.com",
        "fields": [{"key": "app", "label": "Grok Bot app",
                    "placeholder": "/opt/Grok Bot/grok-bot"}],
        "steps": [
            "Download Grok Bot for Linux from grok.com/product/download (the .deb or the AppImage).",
            "Install the .deb with: sudo apt install ./grok-bot*.deb. (With the AppImage, make it runnable with: chmod +x Grok-Bot*.AppImage)",
            "In Grok Bot's settings here, enter /opt/Grok Bot/grok-bot (or the AppImage's path) and save.",
            "In its window, choose Sign in. The sign-in page opens in the same window: log in with Google, X, Apple, GitHub, email or phone.",
            "Grok Bot needs a Grok plan or its trial. Start it in the app if it asks.",
            "Grok Bot turns Ready once its message box shows.",
        ],
    },
    "instinct": {
        "name": "Instinct", "maker": "Spear Street", "kind": "messages", "driver": "messages", "color": "#e11d48",
        "logo": "instinct.com", "channels": ["whatsapp"],
        "fields": [{"key": "contact", "label": "Instinct's WhatsApp number", "placeholder": "+1 650 555 0100"}],
        "steps": [
            "Sign up for Instinct at instinct.com with your phone number.",
            "In the Instinct app, find the WhatsApp number Instinct gives you for messaging it.",
            "Paste that number in Instinct's settings here and save.",
            "Open Instinct's window. On your phone, open WhatsApp, tap Settings, Linked devices, Link a device, and scan the code in the window.",
            "Instinct turns Ready once your chats show. Tasks go to it as WhatsApp messages from you.",
        ],
    },
    "poke": {
        "name": "Poke", "maker": "The Interaction Company", "kind": "messages", "driver": "messages", "color": "#f97316",
        "logo": "poke.com", "channels": ["telegram", "whatsapp"],
        "fields": [{"key": "channel", "label": "Reach Poke on", "options": ["telegram", "whatsapp"]},
                   {"key": "contact", "label": "Poke's Telegram username or WhatsApp number", "placeholder": "@username or +1 650 555 0100"}],
        "steps": [
            "Sign up for Poke at poke.com with your phone number.",
            "On poke.com, choose Telegram (or WhatsApp, where Poke offers it) and start the chat with Poke from your phone.",
            "Copy Poke's Telegram username (it starts with @) or its WhatsApp number, paste it in Poke's settings here, pick the same app, and save.",
            "Open Poke's window and scan the code with your phone. Telegram: Settings, Devices, Add Device. WhatsApp: Settings, Linked devices, Link a device.",
            "Poke turns Ready once your chats show. Tasks go to it as messages from you.",
        ],
    },
    "cue": {
        "name": "Cue", "maker": "Manus", "kind": "messages", "driver": "messages", "color": "#6d28d9",
        "logo": "cue.im", "channels": ["whatsapp"],
        "fields": [{"key": "contact", "label": "Cue's WhatsApp number", "placeholder": "+1 650 555 0100"}],
        "steps": [
            "Get Cue at cue.im and sign in with your invite code.",
            "In the Cue app or on cue.im, choose WhatsApp and start the chat with Cue from your phone.",
            "Copy the WhatsApp number that chat is with, paste it in Cue's settings here, and save.",
            "Open Cue's window. On your phone, open WhatsApp, tap Settings, Linked devices, Link a device, and scan the code in the window.",
            "Cue turns Ready once your chats show. Tasks go to it as WhatsApp messages from you.",
        ],
    },
}

WEB_STEPS = [
    "Open its window and sign in, the way you would in your own browser.",
    "It turns Ready once its message box shows.",
]
