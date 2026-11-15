"""Print the Gemini models your API key can use.

Run once to pick a model name for GEMINI_MODEL in .env:

    uv run python list_models.py
"""

from google import genai

from config import settings

client = genai.Client(api_key=settings.google_api_key)

for model in client.models.list():
    actions = getattr(model, "supported_actions", None) or []
    if "generateContent" in actions or not actions:
        print(f"{model.name:45} {model.display_name or ''}")
