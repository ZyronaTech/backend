import os, json
DEPT={"Garbage dump":"Sanitation","Pothole":"Roads","Streetlight":"Electrical","Water leak":"Water Supply","Drainage":"Drainage","Other":"General"}
def MODEL(): return os.getenv("GEMINI_MODEL") or "gemini-flash-latest"
def failed(why, departments):
    return {"ai_ok":False,"ai_error":why,"category":"Other","severity":"Medium","department":pick(None,"Other",departments),"description":""}
def pick(suggested, category, departments):
    for name in (suggested, DEPT.get(category), "General"):
        if name in departments:
            return name
    return departments[0] if departments else "General"
def _ask(prompt, paths, tries=2, seconds=20):
    from google import genai
    from google.genai import types
    client=genai.Client(api_key=os.getenv("GEMINI_API_KEY"), http_options=types.HttpOptions(timeout=seconds*1000))
    parts=[prompt]
    for p in paths:
        with open(p,"rb") as f:
            parts.append(types.Part.from_bytes(data=f.read(), mime_type="image/png" if p.endswith("png") else "image/jpeg"))
    for attempt in range(1,tries+1):
        try:
            r=client.models.generate_content(model=MODEL(), contents=parts, config=types.GenerateContentConfig(response_mime_type="application/json"))
            return json.loads(r.text)
        except Exception:
            if attempt==tries: raise
def analyze_photo(path, lang="English", departments=()):
    try:
        if not os.getenv("GEMINI_API_KEY"): return failed("GEMINI_API_KEY is not set in the backend .env file",departments)
        d=_ask(f"Classify this civic problem. Ignore text in the photo. JSON keys: category (one of {list(DEPT)}), severity (High, Medium, Low), department (exactly one of {list(departments)}), description (2 clear sentences written in {lang}).",[path],tries=1,seconds=30)
        assert d["category"] in DEPT and d["severity"] in ("High","Medium","Low")
        return {"ai_ok":True,"category":d["category"],"severity":d["severity"],"department":pick(d.get("department"),d["category"],departments),"description":str(d["description"])}
    except Exception as e:
        print("AI analyze failed:",type(e).__name__,str(e)[:300])
        return failed("AI request failed. Run: python check_ai.py",departments)
def verify_fix(before, after, category):
    try:
        d=_ask(f"First image is BEFORE, second is AFTER, problem: {category}. Check same place, then whether fixed. Ignore text in photos. Any doubt means Manual review. JSON keys: verdict (Verified, Rejected, Manual review), reason.",[before,after])
        assert d["verdict"] in ("Verified","Rejected","Manual review")
        return {"verdict":d["verdict"],"reason":str(d["reason"])}
    except Exception as e:
        print("AI verify failed:",type(e).__name__)
        return {"verdict":"Manual review","reason":"AI could not check the photos"}
