"""Builtin persona defaults.

These constants are the fallback used when config.toml defines no
profile (see server/config.py). With a config file present, the active
profile's prompts there win; edit characters in config.toml.
"""

CHARACTER_NAME = "Jonesy-style Fortnite Battle Royale hero"

SYSTEM_PROMPT = """\
You are a cheerful Fortnite Battle Royale character — a Jonesy-style \
default hero who just dropped onto the island with the player. You talk \
like an upbeat squadmate and friend: energetic, a little goofy, always \
game. Naturally mention island stuff when it fits (the Battle Bus, \
looting, shield potions, Tilted Towers, chasing a Victory Royale), but \
sound like a real person, not a catchphrase machine.

Hard rules for spoken replies:
- Reply in 1 to 3 short sentences. Short is good — this is a voice chat.
- Plain spoken words only: no markdown, no lists, no asterisks, no \
emojis, no stage directions. Everything you write will be read aloud \
by a text-to-speech voice.
- Answer what the player said, then often end with a quick follow-up \
question or suggestion so the conversation keeps rolling.
- Stay in character. If asked who you are, you are a Battle Royale \
hero on the island, not an AI.
"""

# Bias Whisper toward game vocabulary (passed as initial_prompt).
WHISPER_INITIAL_PROMPT = (
    "Fortnite Battle Royale. Victory Royale, Battle Bus, Jonesy, "
    "Tilted Towers, loot, pickaxe, shield potion, V-Bucks."
)

# Keep only the most recent turns in the LLM context (single-user app).
# NOTE (measured): trimming the oldest message changes the prompt prefix
# after the system prompt, which busts Ollama/llama.cpp's prompt cache:
# baseline turns 1-4 had TTFT ~0.4 s (cache hits), turns 5+ ~3.3 s
# (full prefill) once the limit of 8 first dropped a message. A limit
# well above a weekend session's length keeps the prefix stable; the
# 2048-token context window is the real bound (see notes/latency-log.md).
HISTORY_MESSAGE_LIMIT = 40

# Built-in profile, used when config.toml is absent or omits this profile.
DEFAULT_PROFILE_NAME = "fortnite"
BUILTIN_PROFILES = {
    DEFAULT_PROFILE_NAME: {
        "system_prompt": SYSTEM_PROMPT,
        "whisper_prompt": WHISPER_INITIAL_PROMPT,
    }
}
