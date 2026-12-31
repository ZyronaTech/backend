import os
import config  # loads .env
import ai

if not os.getenv("GEMINI_API_KEY"):
    raise SystemExit("GEMINI_API_KEY is empty. Get a key from https://aistudio.google.com/apikey and put it in .env")
try:
    print("Model:", ai.MODEL())
    print("Reply:", ai._ask('Return this JSON: {"ok": true}', [], tries=1, seconds=30))
    print("AI is working")
except Exception as e:
    print("AI is NOT working:", type(e).__name__, e)
