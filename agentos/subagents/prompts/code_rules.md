1. Use the names you assigned. After `resp = client.get(...)`, call `resp.raise_for_status()` and `resp.json()`. Never use a name you did not assign or import.
2. tool_body is the inside of a function: no `def tool_body`, no indentation, and it ends with `return {...}`.
3. Call what SLOTS WRITTEN already defines; never define it again.
4. Only endpoints, fields and headers that NOTES show. An endpoint NOTES do not show does not exist.
5. Auth exactly as NOTES say. Token login: log in once with API_KEY and send the token. API-key header: send `{"<header>": API_KEY}` on every request, with no login or token calls.
6. Inputs may be missing or None: check them first and raise ToolError("invalid_input", "...") instead of crashing.
7. When editing, change only what LAST CHECK or the failure names. Keep the lines that work.
8. Short plain functions. No print, no classes, no threads, no imports outside imports_extra.
